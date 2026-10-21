"""技能工坊入口的两个决策：D5 是否值得归纳、D6 新建 / 合并 / 丢弃（DESIGN 6、9.2）。

状态按 D5、D6 的帧组装：请求原文和轨迹的工具调用序列（只保留工具名和参数名）。
问题与选项用英文（ADR-0003）。D6 判为合并时只记录意图，实际合并由 08 实现。
选项措辞按 jev-1.14.0 的实测调过："丢弃"只表示与已有技能重复（"不值得"由 D5 负责）。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from habit_agent.decision import (
    Decision,
    DecisionClient,
    DecisionError,
    Question,
    assemble_state,
)
from habit_agent.events import EventType
from habit_agent.library import SkillVersion
from habit_agent.metering import Meter
from habit_agent.trace import Trace

Emit = Callable[[EventType, dict[str, Any]], None]
GateAction = Literal["distill", "not_worth", "discard", "merge"]

NEW = "new"
DISCARD = "discard"
MERGE_PREFIX = "merge:"
_OPTION_CHARS = 600

WORTH_DISTILL_TEXT = (
    "Does this task belong to a type that will come up again and again, where the steps "
    "stay the same and only the parameters change from one request to the next?"
)
DEDUP_TEXT = (
    "The request in the state was just completed successfully with the listed tool calls. "
    "How should the skill library handle this run?"
)
NEW_OPTION = (
    "Create a new skill: none of the existing skills covers this kind of request with these steps."
)
DISCARD_OPTION = (
    "Discard: an existing skill already handles exactly this kind of request, or this run "
    "should not become a skill."
)


@dataclass(frozen=True)
class GatePlan:
    action: GateAction
    decisions: tuple[Decision, ...] = ()
    merge_target: str | None = None
    review_reason: str | None = None
    """不为空时，新建的技能标记为待人工复核。"""
    errors: tuple[str, ...] = ()
    """决策后端失败的原因；失败时按"值得归纳、新建并待复核"处理。"""


def tool_sequence(trace: Trace) -> list[str]:
    """轨迹的工具调用序列，只保留工具名和参数名，如 `query_sql(sql)`。"""
    return [
        f"{event['tool']}({', '.join(event.get('args') or {})})"
        for event in trace.events
        if event["type"] == "tool_call"
    ]


def worth_distill_question() -> Question:
    return Question(id="D5", point="D5", primitive="noul", text=WORTH_DISTILL_TEXT)


def dedup_question(skills: Sequence[SkillVersion]) -> Question:
    options: dict[str, str | None] = {NEW: NEW_OPTION}
    for skill in skills:
        description = (
            f"Merge into the existing skill {skill.name}, which is for: {skill.when_to_use}"
        )
        options[MERGE_PREFIX + skill.name] = description[:_OPTION_CHARS]
    options[DISCARD] = DISCARD_OPTION
    return Question(id="D6", point="D6", primitive="choice", text=DEDUP_TEXT, options=options)


def plan_distill(
    decisions: DecisionClient,
    *,
    request_text: str,
    trace: Trace,
    skills: Sequence[SkillVersion],
    request_id: str | None,
    meter: Meter,
    emit: Emit,
) -> GatePlan:
    """依次问 D5、D6，决定这条成功轨迹怎么处理。shadow / off 的决策点不改变流程。

    没有启用技能时不问 D6：去重没有比对对象，直接新建。
    """
    points = decisions.points
    context = {"request": request_text, "tool_sequence": tool_sequence(trace)}
    asked: list[Decision] = []

    def ask(question: Question) -> Decision | None:
        point = points[question.point]
        result = decisions.ask(
            assemble_state(point, context),
            [question],
            request_id=request_id,
            trace_id=trace.trace_id,
            meter=meter,
            emit=emit,
        )
        asked.extend(result)
        return result[0] if result else None

    try:
        worth = ask(worth_distill_question())
        if worth is not None and worth.governs and not worth.passed:
            return GatePlan("not_worth", tuple(asked))
        if not skills:
            return GatePlan("distill", tuple(asked))
        dedup = ask(dedup_question(skills))
    except DecisionError as exc:
        reason = f"决策后端不可用（{exc}），默认新建"
        return GatePlan("distill", tuple(asked), review_reason=reason, errors=(str(exc),))

    if dedup is None or not dedup.governs:
        return GatePlan("distill", tuple(asked))
    picked = dedup.answer.picked or NEW
    if not dedup.passed:
        reason = (
            f"D6 把握不足（{picked} {dedup.answer.winner_prob:.2f} < "
            f"{dedup.point.threshold:.2f}），默认新建"
        )
        return GatePlan("distill", tuple(asked), review_reason=reason)
    if picked == DISCARD:
        return GatePlan("discard", tuple(asked))
    if picked.startswith(MERGE_PREFIX):
        return GatePlan("merge", tuple(asked), merge_target=picked[len(MERGE_PREFIX) :])
    return GatePlan("distill", tuple(asked))
