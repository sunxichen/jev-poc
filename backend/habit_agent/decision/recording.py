"""录制回放：包在决策后端外面的一层，按"状态 + 问题"的内容哈希缓存答案（PRD 51）。

键是后端名、模型版本、状态和问题（含选项文本）的规范 JSON 的 SHA-256。命中时直接
从磁盘返回，不经过后端；未命中时调用后端并把结果写盘。`replay_only=True` 时未命中
直接报错，用于离线回放账本和阈值扫描。录制文件应放在被 git 忽略的 `runtime/` 下。
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from habit_agent.decision.types import (
    BackendReply,
    DecisionBackend,
    DecisionError,
    Question,
    content_hash,
)


def recording_key(
    backend: str, model_version: str, state: Mapping[str, Any], questions: Sequence[Question]
) -> str:
    return content_hash(
        {
            "backend": backend,
            "model": model_version,
            "state": dict(state),
            "questions": [question.to_dict() for question in questions],
        }
    )


class RecordReplayBackend:
    def __init__(self, inner: DecisionBackend, directory: Path, *, replay_only: bool = False):
        self._inner = inner
        self._directory = directory
        self._replay_only = replay_only
        directory.mkdir(parents=True, exist_ok=True)

    @property
    def name(self) -> str:
        return self._inner.name

    @property
    def model_version(self) -> str:
        return self._inner.model_version

    def answer(self, state: Mapping[str, Any], questions: Sequence[Question]) -> BackendReply:
        key = recording_key(self.name, self.model_version, state, questions)
        path = self._directory / f"{key}.json"
        if path.is_file():
            recorded = json.loads(path.read_text(encoding="utf-8"))
            return BackendReply.from_dict(recorded["reply"], replayed=True)
        if self._replay_only:
            raise DecisionError(f"录制里没有这次决策调用（{key[:12]}…），回放模式不访问后端")
        reply = self._inner.answer(state, questions)
        recorded = {
            "key": key,
            "backend": self.name,
            "model": self.model_version,
            "state": dict(state),
            "questions": [question.to_dict() for question in questions],
            "reply": reply.to_dict(),
        }
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(recorded, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)
        return reply
