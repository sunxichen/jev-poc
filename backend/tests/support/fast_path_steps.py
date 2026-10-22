"""快通道的 Fake 决策步骤：按问题所属的决策点回答 D1 + D2、D3、D4。

`ScriptedDecisions` 每次后端调用消耗一步。快通道一条请求最多三次调用：D1 + 全部 D2、
D3（有枚举参数时）、D4（脚本执行成功后）。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from habit_agent.decision import Question
from habit_agent.fast_path import NO_MATCH, NOT_STATED
from tests.support.fake_decisions import AnswerSpec, DecisionStep, choice, noul

StepFn = Callable[[Mapping[str, Any], Sequence[Question]], dict[str, AnswerSpec]]


def match(
    label: str,
    p: float = 0.95,
    *,
    preconditions: float = 0.95,
    failing: Mapping[int, float] | None = None,
) -> StepFn:
    """D1 选 `label`（把握 `p`）；D2 一律 `preconditions`，`failing` 按前置条件序号覆盖。"""

    def step(state: Mapping[str, Any], questions: Sequence[Question]) -> dict[str, AnswerSpec]:
        answers: dict[str, AnswerSpec] = {}
        for question in questions:
            if question.point == "D1":
                answers[question.id] = choice(label, p)
            elif question.point == "D2":
                index = int(question.id.rsplit(".", 1)[1])
                answers[question.id] = noul((failing or {}).get(index, preconditions))
        return answers

    return step


def no_match(p: float = 0.9) -> StepFn:
    return match(NO_MATCH, p)


def enums(
    values: Mapping[str, Any],
    p: float = 0.95,
    *,
    not_stated: Sequence[str] = (),
    **probs: float,
) -> StepFn:
    """D3：每个被问到的枚举参数选 `values` 里的取值；`probs` 按参数名覆盖把握；
    `not_stated` 里的参数选"请求没有说明"。"""

    def step(state: Mapping[str, Any], questions: Sequence[Question]) -> dict[str, AnswerSpec]:
        answers: dict[str, AnswerSpec] = {}
        for question in questions:
            name = question.id.removeprefix("D3.")
            label = NOT_STATED if name in not_stated else str(values[name])
            answers[question.id] = choice(label, probs.get(name, p))
        return answers

    return step


def verified(p: float = 0.9) -> DecisionStep:
    return {"D4": noul(p)}
