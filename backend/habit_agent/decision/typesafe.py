"""TypeSafe 决策后端：官方 API `POST /v1/systemone`，经 `typesafe-sdk` 调用（ADR-0002）。

模型固定为 `jev-1.14.0`，不用 `jev-latest` 这类会移动的别名，因为阈值是按具体版本校准的。
问题按位置命名为 q0、q1……发给 API，再按位置映射回调用方的问题 id，这样问题 id 可以
含任意字符。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import httpx2
from typesafe_sdk import (
    Choice,
    ChoiceAnswer,
    Noul,
    NoulAnswer,
    RetryPolicy,
    Score,
    ScoreAnswer,
    TypeSafeClient,
    TypeSafeError,
)
from typesafe_sdk import Question as WireQuestion

from habit_agent.decision.types import BackendReply, DecisionError, Question, RawAnswer

JEV_MODEL = "jev-1.14.0"
DEFAULT_BASE_URL = "https://api.typesafe.ai"


class TypeSafeBackend:
    name = "typesafe"

    def __init__(
        self,
        *,
        api_key: str,
        model: str = JEV_MODEL,
        base_url: str = DEFAULT_BASE_URL,
        timeout_seconds: float = 10.0,
        max_retries: int = 2,
        transport: httpx2.BaseTransport | None = None,
    ):
        if not api_key:
            raise DecisionError("缺少 TYPESAFE_API_KEY，无法调用 TypeSafe 决策后端")
        self._model = model
        try:
            self._client = TypeSafeClient(
                api_key=api_key,
                model=model,
                base_url=base_url,
                timeout=timeout_seconds,
                retry=RetryPolicy(max_retries=max_retries),
                compression=False,
                transport=transport,
            )
        except TypeSafeError as exc:
            raise DecisionError(f"无法创建 TypeSafe 客户端：{exc}") from None

    @classmethod
    def from_settings(cls, settings: Any) -> TypeSafeBackend:
        return cls(
            api_key=settings.typesafe_api_key,
            model=settings.typesafe_model,
            base_url=settings.typesafe_base_url,
            timeout_seconds=settings.typesafe_timeout_seconds,
        )

    @property
    def model_version(self) -> str:
        return self._model

    def answer(self, state: Mapping[str, Any], questions: Sequence[Question]) -> BackendReply:
        wire_names = {f"q{i}": question for i, question in enumerate(questions)}
        try:
            response = self._client.system_one(
                state=dict(state),
                questions={name: to_wire(question) for name, question in wire_names.items()},
                model=self._model,
            )
        except TypeSafeError as exc:
            raise DecisionError(f"TypeSafe 调用失败：{exc}") from None
        raw: dict[str, Any] = response.raw_http_response.json()
        answers: dict[str, RawAnswer] = {}
        for name, question in wire_names.items():
            if name not in response.answers:
                raise DecisionError(f"TypeSafe 没有回答问题 {question.id}")
            answers[question.id] = from_wire(question, response.answers[name], raw["answers"][name])
        return BackendReply(
            model=response.model,
            answers=answers,
            input_tokens=response.usage.input_tokens,
            raw=raw,
        )

    def close(self) -> None:
        self._client.close()


def to_wire(question: Question) -> WireQuestion:
    if question.primitive == "noul":
        return Noul(instructions=question.text)
    if question.primitive == "choice":
        assert question.options is not None
        return Choice(instructions=question.text, criteria=dict(question.options))
    assert question.levels is not None
    return Score(instructions=question.text, criteria=list(question.levels))


def from_wire(question: Question, answer: Any, raw: dict[str, Any]) -> RawAnswer:
    if question.primitive == "noul" and isinstance(answer, NoulAnswer):
        return RawAnswer(
            probs={"yes": answer.noul},
            picked="yes" if answer.noul >= 0.5 else "no",
            score=None,
            raw=raw,
        )
    if question.primitive == "choice" and isinstance(answer, ChoiceAnswer):
        return RawAnswer(
            probs=dict(answer.probabilities), picked=answer.choice, score=None, raw=raw
        )
    if question.primitive == "score" and isinstance(answer, ScoreAnswer):
        return RawAnswer(
            probs={str(level): p for level, p in answer.probabilities.items()},
            picked=None,
            score=answer.score,
            raw=raw,
        )
    raise DecisionError(f"TypeSafe 对问题 {question.id} 返回的答案类型与问题不符：{raw}")
