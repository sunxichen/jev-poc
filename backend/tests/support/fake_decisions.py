"""按脚本返回的 Fake 决策后端（Jev 边界的替身），与 `ScriptedLLM` 用法一致。

脚本是一串步骤，每次 `answer` 调用消耗一步。一步是"问题 id → 答案"的映射，或一个
接收 (state, questions)、返回这种映射的函数。答案用 `noul(p)`、`choice(label, p)`、
`choice_probs({...})`、`score({...})` 写。脚本用完后，若给了 `default` 就用它回答，
否则报错。Fake 记录每次收到的状态和问题，并按 `latency_ms` 推进注入的假时钟。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from habit_agent.decision import BackendReply, Question, RawAnswer
from tests.support.fake_llm import FakeClock

FAKE_MODEL = "fake-jev"
DEFAULT_DECISION_LATENCY_MS = 250
DEFAULT_INPUT_TOKENS = 300


@dataclass(frozen=True)
class AnswerSpec:
    """脚本里写的一个答案。Choice 只写了部分选项时，其余概率在剩下的选项间平分。"""

    probs: Mapping[str, float]
    score: float | None = None


def noul(p_yes: float) -> AnswerSpec:
    return AnswerSpec({"yes": p_yes})


def choice(label: str, p: float) -> AnswerSpec:
    return AnswerSpec({label: p})


def choice_probs(probs: Mapping[str, float]) -> AnswerSpec:
    return AnswerSpec(dict(probs))


def score(probs: Mapping[int, float]) -> AnswerSpec:
    expected = sum(level * p for level, p in probs.items())
    return AnswerSpec({str(level): p for level, p in probs.items()}, score=expected)


DecisionStep = (
    Mapping[str, AnswerSpec]
    | Callable[[Mapping[str, Any], Sequence[Question]], Mapping[str, AnswerSpec]]
)


@dataclass(frozen=True)
class DecisionCall:
    state: dict[str, Any]
    questions: list[Question]


def permissive(state: Mapping[str, Any], questions: Sequence[Question]) -> dict[str, AnswerSpec]:
    """宽松的默认回答：Noul 给 0.9；Choice 选 "new"（没有就选第一个）给 0.9。"""
    answers: dict[str, AnswerSpec] = {}
    for question in questions:
        if question.primitive == "noul":
            answers[question.id] = noul(0.9)
        elif question.primitive == "choice":
            labels = list(question.options or {})
            answers[question.id] = choice("new" if "new" in labels else labels[0], 0.9)
        else:
            top = len(question.levels or ()) - 1
            answers[question.id] = score({top: 1.0})
    return answers


@dataclass
class ScriptedDecisions:
    steps: list[DecisionStep] = field(default_factory=list)
    default: DecisionStep | None = None
    clock: FakeClock | None = None
    latency_ms: int = DEFAULT_DECISION_LATENCY_MS
    input_tokens: int = DEFAULT_INPUT_TOKENS
    calls: list[DecisionCall] = field(default_factory=list)
    name: str = "fake"
    model_version: str = FAKE_MODEL

    @classmethod
    def permissive(cls, steps: Sequence[DecisionStep] = (), **kwargs: Any) -> ScriptedDecisions:
        return cls(list(steps), default=permissive, **kwargs)

    def answer(self, state: Mapping[str, Any], questions: Sequence[Question]) -> BackendReply:
        self.calls.append(DecisionCall(dict(state), list(questions)))
        index = len(self.calls) - 1
        if index < len(self.steps):
            step = self.steps[index]
        elif self.default is not None:
            step = self.default
        else:
            raise AssertionError(f"Fake 决策后端的脚本已用完（共 {len(self.steps)} 步）")
        specs = step(state, questions) if callable(step) else step
        answers = {question.id: _answer(question, specs) for question in questions}
        if self.clock is not None:
            self.clock.advance_ms(self.latency_ms)
        raw = {
            "model": self.model_version,
            "answers": {qid: answer.raw for qid, answer in answers.items()},
            "usage": {"input_tokens": self.input_tokens, "output_tokens": 0},
        }
        return BackendReply(
            model=self.model_version, answers=answers, input_tokens=self.input_tokens, raw=raw
        )

    @property
    def remaining(self) -> int:
        return len(self.steps) - len(self.calls)

    def questions_asked(self) -> list[str]:
        return [question.id for call in self.calls for question in call.questions]


def _answer(question: Question, specs: Mapping[str, AnswerSpec]) -> RawAnswer:
    spec = specs.get(question.id)
    if spec is None:
        raise AssertionError(f"Fake 决策脚本没有回答问题 {question.id}")
    if question.primitive == "noul":
        p = spec.probs["yes"]
        return RawAnswer(
            probs={"yes": p},
            picked="yes" if p >= 0.5 else "no",
            score=None,
            raw={"type": "noul", "noul": p},
        )
    if question.primitive == "choice":
        labels = list(question.options or {})
        unknown = set(spec.probs) - set(labels)
        if unknown:
            raise AssertionError(f"问题 {question.id} 没有选项 {sorted(unknown)}，可选 {labels}")
        rest = [label for label in labels if label not in spec.probs]
        leftover = max(0.0, 1.0 - sum(spec.probs.values()))
        share = round(leftover / len(rest), 6) if rest else 0.0
        probs = {label: spec.probs.get(label, share) for label in labels}
        picked = max(probs, key=lambda label: probs[label])
        return RawAnswer(
            probs=probs,
            picked=picked,
            score=None,
            raw={
                "type": "choice",
                "choice": picked,
                "confidence": probs[picked],
                "probabilities": probs,
            },
        )
    assert spec.score is not None
    return RawAnswer(
        probs=dict(spec.probs),
        picked=None,
        score=spec.score,
        raw={"type": "score", "score": spec.score, "probabilities": dict(spec.probs)},
    )
