"""快通道向 Jev 提的问题：D1 技能匹配、D2 前置条件、D3 枚举参数、D4 结果确认。

问题文本与选项描述用英文（ADR-0003）；枚举取值保持中文原文。问题 id 在一次调用内唯一：
`D1`、`D2.<技能名>.<序号>`、`D3.<参数名>`（单选）、`D3.<参数名>.<序号>`（多选）、`D4`。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from habit_agent.decision import Question
from habit_agent.library import SkillVersion

NO_MATCH = "none-of-the-above"
"""D1 的"以上都不匹配"。带连字符，不可能与技能名（小写字母、数字、下划线）冲突。"""

_OPTION_CHARS = 1000

MATCH_TEXT = (
    "Which skill should handle the user's request in the state? Each option describes what "
    "a skill is for and what it is not for. Choose none-of-the-above when no skill fits the "
    "request, or when the request is one of a skill's 'not for' cases. A request that is the "
    "kind of task a skill handles still fits that skill when it leaves out some of the values "
    "the skill needs (for example which department or which month): the system will ask the "
    "user for them. Do not choose none-of-the-above only because a value is missing."
)
NO_MATCH_OPTION = "None of the skills above fits this request."
NOT_STATED = "not-stated"
"""D3 单选的"请求没有说明"。没有这个选项时，Jev 对没提到的参数会以高把握猜一个取值。"""
NOT_STATED_OPTION = "The request does not say which value it means; the user has to be asked."
VERIFY_TEXT = (
    "A skill was run to handle the user's request. The state gives the request, the skill's "
    "name, the summary of what the skill did and found, and the side effects it staged for "
    "commitment (if any). Do this result and the staged side effects together completely "
    "satisfy what the user asked for?"
)


def match_question(skills: Sequence[SkillVersion]) -> Question:
    options: dict[str, str | None] = {
        skill.name: f"{skill.when_to_use} Not for: {skill.not_for}"[:_OPTION_CHARS]
        for skill in skills
    }
    options[NO_MATCH] = NO_MATCH_OPTION
    return Question(id="D1", point="D1", primitive="choice", text=MATCH_TEXT, options=options)


def precondition_id(skill: str, index: int) -> str:
    return f"D2.{skill}.{index}"


def precondition_questions(skills: Sequence[SkillVersion]) -> list[Question]:
    return [
        Question(id=precondition_id(skill.name, i), point="D2", primitive="noul", text=text)
        for skill in skills
        for i, text in enumerate(skill.preconditions)
    ]


def enum_question(name: str, spec: Mapping[str, Any]) -> Question:
    text = f'Which value of the skill parameter "{name}" does the user\'s request ask for?'
    description = spec.get("description")
    if isinstance(description, str) and description.strip():
        text += f" Parameter description: {description.strip()}"
    options: dict[str, str | None] = {
        str(value): f"The request means {value} for {name}." for value in spec["enum"]
    }
    options[NOT_STATED] = NOT_STATED_OPTION
    return Question(id=f"D3.{name}", point="D3", primitive="choice", text=text, options=options)


def multi_enum_question(name: str, value: Any, index: int, spec: Mapping[str, Any]) -> Question:
    """多选枚举参数的一个候选值：按设计文档拆成独立的 Noul（DESIGN 13.1 的 S2 字段列表）。

    问题 id 用 `D3.<参数名>.<序号>`，序号对应 enum 里的位置，取值本身不用放进 id。
    """
    text = f'Does the user\'s request ask for the value "{value}" of the skill parameter "{name}"?'
    description = spec.get("description")
    if isinstance(description, str) and description.strip():
        text += f" Parameter description: {description.strip()}"
    return Question(id=f"D3.{name}.{index}", point="D3", primitive="noul", text=text)


def verify_question() -> Question:
    return Question(id="D4", point="D4", primitive="noul", text=VERIFY_TEXT)
