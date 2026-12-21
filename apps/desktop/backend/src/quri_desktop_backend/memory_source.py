"""メモリ生成に渡す、表示中の会話の本文と既存の日時。"""

import json
from datetime import datetime
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, field_validator
from quri_chat_core.domain.thread_repository import ThreadRepository
from quri_chat_core.domain.value_objects.thread_id import ThreadId
from quri_chat_core.domain.value_objects.user_id import UserId

from quri_desktop_backend.confined_path import resolve_within


class MemoryMessage(BaseModel, frozen=True):
    role: Literal["user", "assistant"]
    content: str
    sent_at: datetime

    @field_validator("sent_at", mode="before")
    @classmethod
    def parse_timestamp(cls, value: str | datetime) -> datetime:
        return datetime.fromisoformat(value) if isinstance(value, str) else value


class MemoryConversation(BaseModel, frozen=True):
    external_id: UUID
    title: str
    messages: tuple[MemoryMessage, ...]


def read_export(path: Path, *, base: Path) -> tuple[MemoryConversation, ...]:
    """利用者がCLIの--from-exportで指定した、1ユーザーの会話を読み込む。

    読んだ本文はモデルへ送るため、base配下の.jsonだけを開き、それ以外のファイルを送らない。
    この関数をLLMのツールとして公開せず、モデルからファイルパスを受け取らない。
    """
    source = resolve_within(path, base)
    if source.suffix != ".json":
        raise ValueError(f"会話ファイルには.json以外を指定できません: {path}")
    rows = json.loads(source.read_text())
    for key in ("user_sample", "user_id"):
        owners = {row.get(key) for row in rows}
        if len(owners) > 1:
            raise ValueError("複数ユーザーまたは所有者不明の会話が混在しています。")
    return tuple(MemoryConversation.model_validate(row) for row in rows)


async def read_repository(
    repo: ThreadRepository, user: UserId, *, thread_ids: tuple[UUID, ...] | None = None
) -> tuple[MemoryConversation, ...]:
    """既存リポジトリの所有者確認とアクティブパスの復元を利用する。"""
    conversations = []
    ids = (
        thread_ids
        if thread_ids is not None
        else tuple(s.external_id for s in await repo.list_threads_by_user(user))
    )
    for external_id in ids:
        thread = await repo.get_thread_by_external_id(ThreadId(external_id), user)
        if thread is None:
            raise ValueError("取得中にスレッドが参照できなくなりました。")
        messages = tuple(
            MemoryMessage(role=m.role.value, content=m.content, sent_at=m.sent_at)
            for sequence in thread.sequences
            for m in sequence.messages
            if m.role.value in ("user", "assistant")
        )
        if messages:
            conversations.append(
                MemoryConversation(
                    external_id=thread.id.value,
                    title=thread.title,
                    messages=messages,
                )
            )
    return tuple(sorted(conversations, key=lambda c: (c.messages[0].sent_at, str(c.external_id))))
