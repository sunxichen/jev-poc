"""决策客户端：所有 Jev 调用的统一入口（DESIGN 10；PRD：决策客户端）。

一个"提问"操作：输入状态和一组问题，返回每个问题的判定。客户端按决策点配置查出
模式和阈值，算出是否通过，把每个问题写进账本，并计入调用方的计量。模式为 off 的
决策点不提问，也不记账。

主后端不可用（抛 `DecisionError`）时切到降级后端（`LLMJudgeBackend`），账本与事件里
把这次调用标成 `degraded`（PRD 50）。请求结束后用检查器结论回填账本（`record_outcome`）。
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from habit_agent.decision.ledger import Ledger, LedgerEntry, WallClock, utc_now
from habit_agent.decision.points import DecisionPoint, DecisionPoints
from habit_agent.decision.types import (
    Answer,
    BackendReply,
    DecisionBackend,
    DecisionError,
    Question,
    canonical_json,
    content_hash,
)
from habit_agent.events import EventType
from habit_agent.metering import Clock, Meter, default_clock, elapsed_ms

Emit = Callable[[EventType, dict[str, Any]], None]

STATE_PREVIEW_CHARS = 500


@dataclass(frozen=True)
class Decision:
    question: Question
    point: DecisionPoint
    answer: Answer
    passed: bool
    """胜出项概率（Noul 为 yes 概率）是否达到阈值。"""
    backend: str
    model_version: str
    replayed: bool
    degraded: bool = False
    """主后端不可用、由降级后端作答。"""

    @property
    def mode(self) -> str:
        return self.point.mode

    @property
    def governs(self) -> bool:
        """判定是否影响流程：只有 active 生效，shadow 只记录。"""
        return self.point.mode == "active"

    def to_event(self) -> dict[str, Any]:
        return {
            "decision_id": self.point.decision_id,
            "question_id": self.question.id,
            "mode": self.point.mode,
            "primitive": self.question.primitive,
            "question": self.question.text,
            "probs": self.answer.probs,
            "picked": self.answer.picked,
            "score": self.answer.score,
            "threshold": self.point.threshold,
            "passed": self.passed,
            "backend": self.backend,
            "model_version": self.model_version,
            "replayed": self.replayed,
            "degraded": self.degraded,
            "latency_ms": self.answer.latency_ms,
        }


class DecisionClient:
    def __init__(
        self,
        backend: DecisionBackend,
        *,
        points: DecisionPoints,
        ledger: Ledger,
        fallback: DecisionBackend | None = None,
        clock: Clock = default_clock,
        now: WallClock = utc_now,
    ):
        self._backend = backend
        self._fallback = fallback
        self._points = points
        self._ledger = ledger
        self._clock = clock
        self._now = now
        self._calls = itertools.count(1)

    @property
    def points(self) -> DecisionPoints:
        return self._points

    @property
    def ledger(self) -> Ledger:
        return self._ledger

    def ask(
        self,
        state: Mapping[str, Any],
        questions: Sequence[Question],
        *,
        request_id: str | None,
        trace_id: str | None = None,
        meter: Meter | None = None,
        emit: Emit | None = None,
    ) -> list[Decision]:
        """一次后端调用里批量提问。返回模式不为 off 的问题的判定，顺序与输入一致。

        主后端抛 `DecisionError` 且配了降级后端时，改由降级后端作答，结果标成 degraded；
        两个后端都失败时抛出 `DecisionError`。
        """
        asked = [q for q in questions if self._points[q.point].mode != "off"]
        if not asked:
            return []
        ids = [q.id for q in asked]
        if len(set(ids)) != len(ids):
            raise ValueError(f"同一次调用里问题 id 重复：{ids}")
        for question in asked:
            point = self._points[question.point]
            if question.primitive not in point.allowed_primitives:
                allowed = "/".join(point.allowed_primitives)
                raise ValueError(
                    f"问题 {question.id} 是 {question.primitive}，"
                    f"决策点 {point.id} 配置为 {allowed}"
                )

        started = self._clock()
        backend, reply, degraded = self._answer(state, asked)
        latency_ms = elapsed_ms(self._clock, started)
        missing = [q.id for q in asked if q.id not in reply.answers]
        if missing:
            raise DecisionError(f"决策后端没有回答问题：{', '.join(missing)}")
        if meter is not None:
            meter.record_decision(reply.input_tokens or 0, latency_ms)

        call_id = f"call_{next(self._calls):05d}"
        state_json = canonical_json(dict(state))
        state_hash = content_hash(dict(state))
        ts = self._now().isoformat()
        decisions: list[Decision] = []
        entries: list[LedgerEntry] = []
        for question in asked:
            point = self._points[question.point]
            raw = reply.answers[question.id]
            answer = Answer(
                id=question.id,
                primitive=question.primitive,
                probs=raw.probs,
                picked=raw.picked,
                score=raw.score,
                raw=raw.raw,
                latency_ms=latency_ms,
            )
            passed = answer.winner_prob >= point.threshold
            decision = Decision(
                question=question,
                point=point,
                answer=answer,
                passed=passed,
                backend=backend.name,
                model_version=reply.model,
                replayed=reply.replayed,
                degraded=degraded,
            )
            decisions.append(decision)
            entries.append(
                LedgerEntry(
                    ts=ts,
                    request_id=request_id,
                    trace_id=trace_id,
                    call_id=call_id,
                    decision_id=point.decision_id,
                    question_id=question.id,
                    mode=point.mode,
                    backend=backend.name,
                    model_version=reply.model,
                    degraded=degraded,
                    replayed=reply.replayed,
                    state_hash=state_hash,
                    state_preview=state_json[:STATE_PREVIEW_CHARS],
                    primitive=question.primitive,
                    question=question.text,
                    options=_options(question),
                    probs=answer.probs,
                    picked=answer.picked,
                    score=answer.score,
                    threshold=point.threshold,
                    passed=passed,
                    latency_ms=latency_ms,
                    input_tokens=reply.input_tokens,
                    raw=answer.raw,
                )
            )
        self._ledger.record(entries)
        if emit is not None:
            for decision in decisions:
                emit("decision_made", decision.to_event())
        return decisions

    def record_outcome(self, request_id: str, *, outcome: str, reason: str | None = None) -> int:
        """请求结束后用检查器结论回填账本的真实结果（PRD 54；DESIGN 12）。

        同一条请求的所有决策行（跨多次后端调用）一起更新；返回更新的行数。
        """
        return self._ledger.backfill(
            request_id, outcome=outcome, reason=reason, ts=self._now().isoformat()
        )

    def _answer(
        self, state: Mapping[str, Any], asked: Sequence[Question]
    ) -> tuple[DecisionBackend, BackendReply, bool]:
        """调用主后端；失败且配了降级后端时改用它，返回 (实际后端, 答复, 是否降级)。"""
        try:
            return self._backend, self._backend.answer(state, asked), False
        except DecisionError as primary:
            if self._fallback is None:
                raise
            try:
                return self._fallback, self._fallback.answer(state, asked), True
            except DecisionError as secondary:
                raise DecisionError(
                    f"主决策后端不可用（{primary}），降级后端也不可用（{secondary}）"
                ) from None


def _options(question: Question) -> Any:
    if question.options is not None:
        return dict(question.options)
    if question.levels is not None:
        return list(question.levels)
    return None
