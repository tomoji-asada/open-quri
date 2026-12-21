"""学習メモリの読込・初回保存・更新時の差し替えを行う。"""

import os
import re
import shutil
import tempfile
import warnings
from pathlib import Path
from uuid import uuid4

from quri_desktop_backend.confined_path import resolve_within

_MEMORY_PATH = re.compile(r"\.processing\.json|memory\.md|details/[a-z0-9]+(?:-[a-z0-9]+)*\.md")


def save_memory(
    destination: Path,
    files: dict[str, str],
    *,
    base: Path,
    reuse: dict[str, Path] | None = None,
) -> None:
    """全ファイルの書き込み完了後に、同じファイルシステム内でまとめて公開する。

    destinationは利用者のCLI指定または既定の~/.quri/で、base配下に限定する。
    モデルから来るのはfilesの相対名と本文だけで、相対名は下記の許可形式に限定する。
    """
    destination = resolve_within(destination, base)
    if destination.exists():
        raise FileExistsError(
            "保存先が存在します。初回生成は新しいディレクトリを指定してください。"
        )
    if any(not _MEMORY_PATH.fullmatch(name) for name in files):
        raise ValueError("メモリの保存パスが不正です。")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".memory-") as temporary:
        staged = Path(temporary) / "memory"
        staged.mkdir(mode=0o700)
        for name, text in files.items():
            path = staged / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if reuse is not None and name in reuse:
                os.link(reuse[name], path)
            else:
                path.write_text(text, encoding="utf-8")
                path.chmod(0o600)
        os.rename(staged, destination)


def read_memory(destination: Path, *, base: Path) -> dict[str, str]:
    """保存済みメモリを読む。管理対象外のファイルを更新で消さないよう拒否する。"""
    destination = resolve_within(destination, base)
    if not destination.is_dir():
        raise FileNotFoundError("保存済みメモリがありません。先に初回生成してください。")
    files = {}
    for path in sorted(destination.rglob("*")):
        name = path.relative_to(destination).as_posix()
        if path.is_symlink():
            raise ValueError("メモリ内のシンボリックリンクは読み込めません。")
        if path.is_dir() and name == "details":
            continue
        if not path.is_file() or not _MEMORY_PATH.fullmatch(name):
            raise ValueError("メモリ以外のファイルがあるため更新できません。")
        files[name] = path.read_text(encoding="utf-8")
    if "memory.md" not in files:
        raise ValueError("概要のmemory.mdがありません。")
    return files


def replace_memory(
    destination: Path, files: dict[str, str], *, previous: dict[str, str], base: Path
) -> bool:
    """更新候補を書き終えてから差し替える。反映失敗時は元のディレクトリへ戻す。"""
    destination = resolve_within(destination, base)
    if read_memory(destination, base=base) != previous:
        raise ValueError("処理中にメモリが変更されたため更新を中止しました。")
    if files == previous:
        return False
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".memory-update-") as temporary:
        staged = Path(temporary) / "memory"
        save_memory(
            staged,
            files,
            base=base,
            reuse={
                name: destination / name
                for name, text in files.items()
                if previous.get(name) == text
            },
        )
        if read_memory(destination, base=base) != previous:
            raise ValueError("処理中にメモリが変更されたため更新を中止しました。")
        # 復元自体に失敗しても、元データを一時領域の自動削除に巻き込まない。
        backup = destination.with_name(f".{destination.name}.previous-{uuid4().hex}")
        try:
            os.rename(destination, backup)
            if read_memory(backup, base=base) != previous:
                raise ValueError("反映直前にメモリが変更されたため更新を中止しました。")
            os.rename(staged, destination)
        except BaseException:
            if backup.exists() or backup.is_symlink():
                os.rename(backup, destination)
            raise
        try:
            shutil.rmtree(backup)
        except OSError:
            warnings.warn(
                f"更新は完了しましたが、退避データを削除できませんでした: {backup}",
                UserWarning,
                stacklevel=2,
            )
    return True
