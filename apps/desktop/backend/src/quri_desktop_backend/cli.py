"""コマンド

quri-desktop-backend serve    デスクトップアプリのメインプロセスと標準入出力でやり取りする（メインプロセスが起動する）
quri-desktop-backend login    ChatGPT にサインインし、プランの利用を許可してもらう（アプリを起動せずに試すとき）
"""

import argparse
import asyncio
import dataclasses
import json
import sqlite3
import webbrowser
from pathlib import Path
from uuid import UUID

from pydantic_ai.models.openai import OpenAIResponsesModel
from pydantic_ai.providers.openai_chatgpt import OpenAIChatGPTProvider

from quri_desktop_backend.confined_path import resolve_within
from quri_desktop_backend.credentials import default_data_dir
from quri_desktop_backend.engine import create_login_flow, credential_store, model_name
from quri_desktop_backend.memory import generate_memory
from quri_desktop_backend.memory_source import read_export, read_repository
from quri_desktop_backend.memory_store import read_memory, save_memory
from quri_desktop_backend.memory_update import update_memory
from quri_desktop_backend.server import serve, web_data_dir


async def _generate_memory(args: argparse.Namespace, *, update: bool = False) -> None:
    # 入出力のパスはホーム配下に限る。モデルを呼ぶ前に保存先を確かめ、生成を無駄にしない。
    home = Path.home()
    output = resolve_within(args.output, home)
    if update:
        read_memory(output, base=home)
    elif output.exists():
        raise FileExistsError("保存先が存在します。新しいディレクトリを指定してください。")
    if update and not args.from_export and not args.thread_id:
        raise ValueError(
            "更新する--thread-idまたは--from-exportを指定してください。全会話は自動取得しません。"
        )
    if args.from_export:
        conversations = read_export(args.from_export, base=home)
    else:
        from src.infrastructure.repositories.thread_repository import SqliteThreadRepository
        from src.presentation.rest.dependencies import SINGLE_USER

        database = web_data_dir() / "chat.sqlite"
        conn = sqlite3.connect(
            f"{database.resolve().as_uri()}?mode=ro", uri=True, check_same_thread=False
        )
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("BEGIN")
            conversations = await read_repository(
                SqliteThreadRepository(conn),
                SINGLE_USER,
                thread_ids=tuple(args.thread_id) if update else None,
            )
        finally:
            conn.close()
    store = credential_store()
    if not store.exists():
        raise RuntimeError("先に quri-desktop-backend login でChatGPTへサインインしてください。")
    model = OpenAIResponsesModel(
        model_name(), provider=OpenAIChatGPTProvider(credential_source=store)
    )
    status = {}
    if update:
        result, changed = await update_memory(
            conversations, destination=output, base=home, model=model
        )
        status["changed"] = changed
    else:
        result = await generate_memory(conversations, model=model)
        save_memory(output, result.files, base=home)
    print(
        json.dumps(
            {
                "output": str(output),
                "threads": len(conversations),
                "files": list(result.files),
                "usage": dataclasses.asdict(result.usage),
                **status,
            },
            ensure_ascii=False,
        )
    )


async def _login() -> None:
    store = credential_store()
    flow = create_login_flow(store)
    url = flow.authorization_url()
    print(
        "ブラウザで ChatGPT のサインイン画面を開きます。開かない場合は次の URL を開いてください。"
    )
    print(url)
    webbrowser.open(url)
    credentials = await flow.exchange_code_from_callback()
    await asyncio.to_thread(store.write, credentials)
    granted = "許可" if credentials.plan_usage_granted else "未許可"
    print(f"サインインしました。プランの利用: {granted}")
    print(f"保存先: {default_data_dir()}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="quri-desktop-backend")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve")
    sub.add_parser("login")
    for command, help_text in [
        ("generate-memory", "会話から学習メモリを初回生成する"),
        ("update-memory", "指定したスレッドの未処理分で学習メモリを更新する"),
    ]:
        memory = sub.add_parser(command, help=help_text)
        memory.add_argument(
            "--from-export", type=Path, help="1ユーザーの会話JSON（更新時は処理対象のスレッドだけ）"
        )
        if command == "update-memory":
            memory.add_argument(
                "--thread-id", type=UUID, action="append", help="更新するローカルスレッドのID"
            )
        memory.add_argument("--output", type=Path, default=Path.home() / ".quri")
    args = parser.parse_args()
    match args.command:
        case "serve":
            asyncio.run(serve())
        case "login":
            asyncio.run(_login())
        case "generate-memory":
            asyncio.run(_generate_memory(args))
        case "update-memory":
            asyncio.run(_generate_memory(args, update=True))


if __name__ == "__main__":
    main()
