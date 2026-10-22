"""技能工坊入口的两个决策：D5 是否值得归纳、D6 新建 / 合并 / 丢弃（DESIGN 6、9.2）。

状态按 D5、D6 的帧组装：请求原文和轨迹的工具调用序列（只保留工具名和参数名）；D6 另外
看到每个启用技能的摘要（用途、不适用描述、参数与取值范围、脚本调用的工具），用来判断这次
运行是不是同一类任务、只差一个参数取值或一个参数——这种情况优先合并（升级流程见
upgrade.py），而不是再新建一个窄技能。问题与选项用英文（ADR-0003）。
问题与选项的措辞按 jev-1.14.0 的对照实验调过：要点名"换一个导出工具、技能描述
里只写了部分取值"仍算同一类任务，否则 Jev 会因为窄技能的 not_for 写着"其他指标"而判新建；
"丢弃"只表示已有技能原样就能处理（"不值得"由 D5 负责）。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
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
    "The state also lists the existing skills: what each one is for and not for, its "
    "parameters with their allowed values, and the tools its script calls. How should the "
    "skill library handle this run? A skill stands for a type of task, not for one request. "
    "Merge the run into an existing skill when that skill does the same type of task and the "
    "run differs only in a value the skill could take as a parameter: another metric (also one "
    "the skill does not list yet), another delivery format, another department, month, folder "
    "or field. Such a run still counts as the same type of task when it exports through "
    "another tool for another delivery format (for example make_chart instead of write_excel "
    "for a chart instead of a table), and when the skill's description or not-for text names "
    "only some of those values today (for example only the order count, or only tables): "
    "merging is how a skill grows to cover a new value, so prefer it over creating a new "
    "skill. Create a new skill only when the run needs differently shaped steps, such as "
    "comparing or combining several departments or months, rankings, trends or forecasts, or "
    "when it is a different kind of task altogether."
)
NEW_OPTION = (
    "Create a new skill: no existing skill does this type of task; the run needs differently "
    "shaped steps (several objects at once, rankings, trends, forecasts) or is a different "
    "kind of task."
)
DISCARD_OPTION = (
    "Discard: a plain duplicate. An existing skill's parameters and allowed values already "
    "cover this exact request, so nothing about the skill needs to change."
)
_SKILL_SUMMARY_CHARS = 1200
_TOOL_CALL = re.compile(r"""sdk\.call\(\s*["']([A-Za-z_][A-Za-z0-9_]*)["']""")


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


def script_tools(script: str) -> list[str]:
    """技能脚本调用的工具名（按首次出现的顺序），用来和新轨迹的工具序列比对步骤形状。"""
    names = list(dict.fromkeys(_TOOL_CALL.findall(script)))
    if "sdk.llm(" in script:
        names.append("llm")
    return names


def describe_param(name: str, spec: Mapping[str, Any]) -> str:
    """一个参数的取值范围，如 `metric (one of: 销售额, 订单数)`。"""
    items = spec.get("items")
    if isinstance(items, Mapping) and isinstance(items.get("enum"), list):
        shown = f"any of: {', '.join(map(str, items['enum']))}"
    elif isinstance(spec.get("enum"), list):
        shown = f"one of: {', '.join(map(str, spec['enum']))}"
    elif isinstance(spec.get("pattern"), str):
        shown = f"format {spec['pattern']}"
    else:
        shown = str(spec.get("type") or "text")
    description = spec.get("description")
    if isinstance(description, str) and description.strip():
        shown += f"; {description.strip()}"
    return f"{name} ({shown})"


def skill_summary(skill: SkillVersion) -> str:
    """D6 状态里的一个已有技能：用途、不适用描述、参数及取值范围、脚本调用的工具。"""
    properties = skill.params_schema.get("properties") or {}
    params = "; ".join(describe_param(name, spec) for name, spec in properties.items())
    tools = ", ".join(script_tools(skill.script)) or "none"
    return (
        f"{skill.name}. For: {skill.when_to_use} Not for: {skill.not_for} "
        f"Parameters: {params or 'none'}. Tools its script calls: {tools}."
    )[:_SKILL_SUMMARY_CHARS]


def dedup_question(skills: Sequence[SkillVersion]) -> Question:
    options: dict[str, str | None] = {NEW: NEW_OPTION}
    for skill in skills:
        description = (
            f"Merge into the existing skill {skill.name}: it does the same type of task; this "
            "run needs another value of one of its parameters, a value it hard-codes today "
            "(such as the metric or the delivery format), or one more parameter. "
            f"{skill.name} is for: {skill.when_to_use}"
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

    没有启用技能时不问 D6：去重没有比对对象，直接新建。D6 把握不足时默认新建并标记待复核，
    除非 new 的概率不超过 1-阈值（这时按胜出的合并或丢弃处理）。
    """
    points = decisions.points
    context = {
        "request": request_text,
        "tool_sequence": tool_sequence(trace),
        "skills": [skill_summary(skill) for skill in skills],
    }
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
    p_new = (dedup.answer.probs or {}).get(NEW, 0.0)
    # 胜出项不过阈值、但 Jev 很确定这不是新的一类任务（new 低于 1-阈值）时，照胜出项走：
    # 已被覆盖的请求常在合并和丢弃之间分票，默认新建只会造出重复技能；合并仍有回归棘轮。
    sure_not_new = picked != NEW and p_new <= 1 - dedup.point.threshold
    if not dedup.passed and not sure_not_new:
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
