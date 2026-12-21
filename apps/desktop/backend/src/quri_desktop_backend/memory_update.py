"""未処理の会話差分だけを取り込み、メモリと処理済み範囲を一緒に保存する。"""

import fcntl
import hashlib
import os
from pathlib import Path

from pydantic import BaseModel, TypeAdapter
from pydantic_ai.models import Model
from pydantic_ai.usage import RunUsage

from quri_desktop_backend.confined_path import resolve_within
from quri_desktop_backend.memory import GeneratedMemory, MemoryLimits
from quri_desktop_backend.memory_increment import generate_increment
from quri_desktop_backend.memory_source import MemoryConversation
from quri_desktop_backend.memory_store import read_memory, replace_memory

_STATE = ".processing.json"
_DEFAULT_LIMITS = MemoryLimits()


class ProcessedThread(BaseModel, frozen=True):
    title: str
    messages: tuple[str, ...]


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


async def update_memory(
    conversations: tuple[MemoryConversation, ...],
    *,
    destination: Path,
    base: Path,
    model: Model,
    limits: MemoryLimits = _DEFAULT_LIMITS,
) -> tuple[GeneratedMemory, bool]:
    """呼出側が指定したスレッドだけを処理する。未指定の過去会話は削除扱いにしない。"""
    destination = resolve_within(destination, base)
    lock = destination.with_name(f".{destination.name}.update-lock")
    descriptor = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise FileExistsError("別のメモリ更新が実行中です。") from None
        previous = read_memory(destination, base=base)
        adapter = TypeAdapter(dict[str, ProcessedThread])
        processed = adapter.validate_json(previous.get(_STATE, "{}"))
        if len({c.external_id for c in conversations}) != len(conversations):
            raise ValueError("スレッドIDが重複しています。")
        changes = []
        for conversation in conversations:
            key = str(conversation.external_id)
            current = ProcessedThread(
                title=_hash(conversation.title),
                messages=tuple(_hash(m.model_dump_json()) for m in conversation.messages),
            )
            old = processed.get(key)
            if old == current:
                continue
            start = 0
            if old is not None:
                for a, b in zip(old.messages, current.messages):
                    if a != b:
                        break
                    start += 1
            changes.append(
                {
                    "external_id": key,
                    "title": conversation.title,
                    "start": start,
                    "revised": old is not None and start < len(old.messages),
                    "context": [
                        m.model_dump(mode="json")
                        for m in conversation.messages[max(0, start - 2) : start]
                    ],
                    "messages": [m.model_dump(mode="json") for m in conversation.messages[start:]],
                }
            )
            processed[key] = current
        markdown = {p: t for p, t in previous.items() if p.endswith(".md")}
        if not changes:
            return GeneratedMemory(markdown, RunUsage()), False
        generated = await generate_increment(changes, previous=markdown, model=model, limits=limits)
        state = adapter.dump_json(processed, indent=2).decode() + "\n"
        replace_memory(destination, generated.files | {_STATE: state}, previous=previous, base=base)
        return generated, generated.files != markdown
    finally:
        os.close(descriptor)
