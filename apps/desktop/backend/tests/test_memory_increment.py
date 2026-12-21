"""関連する詳細だけを取得し、局所的な変更を検証する。"""

import asyncio
from uuid import UUID

import pytest
from pydantic_ai.messages import ModelResponse, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import FunctionModel

from quri_desktop_backend.memory import MemoryLimits
from quri_desktop_backend.memory_increment import PatchMemory, generate_increment


def _patch(info, path, text, *, overview_only=False):
    output = PatchMemory(
        overview=text + "\n[Git](details/git.md)" if overview_only else None,
        details={} if overview_only else {path: text},
    )
    tool = next(t for t in info.output_tools if t.name.endswith(type(output).__name__))
    return ModelResponse(parts=[ToolCallPart(tool.name, output.model_dump(mode="json"))])


def test_無関係な詳細を送らずに既存グループへ追記する() -> None:
    source = str(UUID(int=3))
    previous = {
        "memory.md": "# 学習メモ\n[Git](details/git.md)\n[SQL](details/sql.md)",
        "details/git.md": f"# Git\n未共有のときの説明 [元スレッド](/chat/{source})",
        "details/sql.md": "# SQL\nモデルへ送る必要のない別の学習記録",
    }
    seen = []

    def respond(messages, info):
        seen.append(str(messages))
        if not any(isinstance(p, ToolReturnPart) for m in messages for p in m.parts):
            return ModelResponse(parts=[ToolCallPart("read_detail", {"path": "details/git.md"})])
        return _patch(info, "details/git.md", f"# Git\n現在は共有済み [元スレッド](/chat/{source})")

    result = asyncio.run(
        generate_increment(
            [{"external_id": source, "messages": [{"role": "user", "content": "共有済みです"}]}],
            previous=previous,
            model=FunctionModel(respond),
            limits=MemoryLimits(),
        )
    )
    assert "未共有のときの説明" not in seen[0]
    assert "未共有のときの説明" in seen[-1]
    assert all("モデルへ送る必要のない別の学習記録" not in request for request in seen)
    assert result.files["details/sql.md"] == previous["details/sql.md"]
    assert result.files["memory.md"] == previous["memory.md"]
    assert "現在は共有済み" in result.files["details/git.md"]


@pytest.mark.parametrize(
    "failure",
    [
        "unread",
        "unknown-source",
        "malformed-source",
        "unindexed",
        "missing-source",
        "lost-old-source",
        "overview-unknown-source",
        "overview-missing-source",
    ],
)
def test_未読の上書きや不整合な変更は保存候補にしない(failure: str) -> None:
    overview_only = failure.startswith("overview-")
    failure = failure.removeprefix("overview-")
    source = str(UUID(int=1))
    previous = {
        "memory.md": "[Git](details/git.md)",
        "details/git.md": f"# Git [元](/chat/{source})",
    }

    if failure == "lost-old-source":
        previous["details/git.md"] += f"\n別の会話 [元](/chat/{UUID(int=2)})"

    def respond(messages, info):
        loaded = any(isinstance(p, ToolReturnPart) for m in messages for p in m.parts)
        if not overview_only and failure != "unread" and not loaded:
            return ModelResponse(parts=[ToolCallPart("read_detail", {"path": "details/git.md"})])
        extra = ""
        if failure in ("unknown-source", "malformed-source"):
            invalid = str(UUID(int=999)) if failure == "unknown-source" else "invalid-reference"
            extra = f" [不正な根拠](/chat/{invalid})"
        path = "details/new.md" if failure == "unindexed" else "details/git.md"
        return _patch(
            info, path, f"# 合成の更新 [元](/chat/{source}){extra}", overview_only=overview_only
        )

    message = (
        ("入力にない根拠" if failure == "unknown-source" else "変更スレッド")
        if overview_only
        else None
    )
    with pytest.raises(ValueError, match=message):
        asyncio.run(
            generate_increment(
                [
                    {"external_id": source},
                    *([{"external_id": str(UUID(int=2))}] if failure == "missing-source" else []),
                ],
                previous=previous,
                model=FunctionModel(respond),
                limits=MemoryLimits(),
            )
        )


def test_概要が入力上限を超えたらモデルを呼ばず切り捨てない():
    def fail(messages, info):
        pytest.fail("上限超過の入力でモデルを実行した")

    with pytest.raises(ValueError, match="入力.*上限"):
        asyncio.run(
            generate_increment(
                [{"external_id": str(UUID(int=1))}],
                previous={"memory.md": "長い概要" * 100},
                model=FunctionModel(fail),
                limits=MemoryLimits(input_tokens=20),
            )
        )
