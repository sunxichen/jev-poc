"""决策客户端的数据结构：问题、答案、后端接口（DESIGN 10）。

Jev 只回答 Choice / Score / Noul 三种形式的问题（ADR-0001）。问题的 instructions 和
选项描述用英文（ADR-0003）。所有后端都返回统一的 `BackendReply`，上层不感知后端差异。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

Primitive = Literal["choice", "score", "noul"]
PRIMITIVES: tuple[Primitive, ...] = ("choice", "score", "noul")

State = dict[str, Any]
"""一次决策调用交给后端的全部上下文（按帧组装，见 `assemble_state`）。"""


class DecisionError(Exception):
    """决策后端不可用或返回了无法解析的结果。消息里不含密钥。"""


@dataclass(frozen=True)
class Question:
    id: str
    """在一次调用内唯一，答案按它对应，如 "D5"、"D2.monthly_report.0"。"""
    point: str
    """所属决策点编号（D1–D7），决定模式、阈值和账本里的 decision_id。"""
    primitive: Primitive
    text: str
    """英文 instructions。"""
    options: Mapping[str, str | None] | None = None
    """Choice：选项标签 → 英文描述（None 表示只看标签）。"""
    levels: tuple[str, ...] | None = None
    """Score：从 0 开始的各级描述，2–10 级。"""

    def __post_init__(self) -> None:
        if self.primitive not in PRIMITIVES:
            raise ValueError(f"未知的决策原语：{self.primitive}")
        if self.primitive == "choice" and not self.options:
            raise ValueError(f"Choice 问题 {self.id} 至少要有一个选项")
        if self.primitive == "score" and not (self.levels and 2 <= len(self.levels) <= 10):
            raise ValueError(f"Score 问题 {self.id} 需要 2–10 个等级")
        if self.primitive == "noul" and (self.options or self.levels):
            raise ValueError(f"Noul 问题 {self.id} 不带选项或等级")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "point": self.point,
            "primitive": self.primitive,
            "text": self.text,
            "options": dict(self.options) if self.options is not None else None,
            "levels": list(self.levels) if self.levels is not None else None,
        }


@dataclass(frozen=True)
class RawAnswer:
    """后端给出的一个答案，还没有附上调用耗时。"""

    probs: dict[str, float]
    """choice：各选项概率；noul：{"yes": p}；score：{"0": p0, "1": p1, ...}。"""
    picked: str | None
    """choice：选中标签；noul："yes" / "no"（以 0.5 为界）；score：None。"""
    score: float | None
    raw: dict[str, Any]
    """后端对这个问题的原始返回，写入账本。"""

    def to_dict(self) -> dict[str, Any]:
        return {"probs": self.probs, "picked": self.picked, "score": self.score, "raw": self.raw}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> RawAnswer:
        return cls(
            probs={str(k): float(v) for k, v in data["probs"].items()},
            picked=data.get("picked"),
            score=data.get("score"),
            raw=dict(data.get("raw") or {}),
        )


@dataclass(frozen=True)
class Answer:
    id: str
    primitive: Primitive
    probs: dict[str, float]
    picked: str | None
    score: float | None
    raw: dict[str, Any]
    latency_ms: int
    """整次调用的耗时（同一次调用里的问题共享）。"""

    @property
    def winner_prob(self) -> float:
        """和阈值比较的值：Choice 为胜出项概率，Noul 为 yes 概率，Score 为期望分数。"""
        if self.primitive == "noul":
            return self.probs["yes"]
        if self.primitive == "score":
            assert self.score is not None
            return self.score
        return max(self.probs.values())


@dataclass(frozen=True)
class BackendReply:
    model: str
    """实际作答的模型版本（后端返回值，不是请求里写的名字）。"""
    answers: dict[str, RawAnswer]
    """按问题 id 对应。"""
    input_tokens: int | None
    raw: dict[str, Any]
    replayed: bool = False
    """由录制回放层从磁盘返回，没有经过后端。"""

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "answers": {qid: answer.to_dict() for qid, answer in self.answers.items()},
            "input_tokens": self.input_tokens,
            "raw": self.raw,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], *, replayed: bool = False) -> BackendReply:
        return cls(
            model=str(data["model"]),
            answers={qid: RawAnswer.from_dict(a) for qid, a in data["answers"].items()},
            input_tokens=data.get("input_tokens"),
            raw=dict(data.get("raw") or {}),
            replayed=replayed,
        )


class DecisionBackend(Protocol):
    """实际回答决策问题的服务（CONTEXT：决策后端）。"""

    @property
    def name(self) -> str: ...

    @property
    def model_version(self) -> str:
        """请求时使用的固定模型版本，如 jev-1.14.0。"""
        ...

    def answer(self, state: Mapping[str, Any], questions: Sequence[Question]) -> BackendReply: ...


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def content_hash(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()
