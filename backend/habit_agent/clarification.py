"""反问（CONTEXT：反问）：发现必填信息缺失时向用户提问，并拿到回答。

回答方是一个注入的接口（输入问题，返回回答），快通道和慢通道共用同一个回答方
（ADR-0010）。两个适配器：

- `PrefilledResponder`：演示回答方。按剧本预填的回答依次作答，界面输入由 14 接入。
- `SimulatedUser`：评测时的模拟用户。按评测集里的真实参数用自然语言作答。

多余反问（DESIGN 16）：对不缺参数的请求发起的反问。这里按"回答的内容是否已经出现在
请求原文里"判断——回答里的信息请求本来就有，说明这次反问是多余的。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from habit_agent.llm import ToolSpec

ASK_USER_TOOL = "ask_user"
"""慢通道的反问工具名（DESIGN 7.2）。它不属于任何场景，由慢通道自己提供。"""

ASK_USER_SPEC = ToolSpec(
    name=ASK_USER_TOOL,
    description=(
        "向用户提出一个具体的问题，用户会给出回答。只在用户请求确实缺少完成任务所需的"
        "关键信息时使用，一次只问一个问题，不要用它确认已经知道的信息。"
    ),
    parameters={
        "type": "object",
        "required": ["question"],
        "properties": {
            "question": {"type": "string", "description": "要向用户提出的问题"},
        },
    },
)

CLARIFICATION_SEPARATOR = "\n补充说明："
"""反问回答拼接到原请求时用的分隔符（DESIGN 7.2）。"""

_PUNCTUATION = re.compile(r"[\s，,。.；;、：:！!？?（）()「」【】\"'“”]+")


def _normalize(text: str) -> str:
    """去掉空白和标点，只留下内容，便于比较"这句话里有没有这条信息"。"""
    return _PUNCTUATION.sub("", text)


class ClarificationError(RuntimeError):
    """拿不到回答：剧本没有预填，或界面还没有输入。"""


class ClarificationResponder(Protocol):
    """反问回答方：输入问题，返回回答。"""

    def answer(self, question: str) -> str: ...


@dataclass
class PrefilledResponder:
    """演示回答方：按剧本预填的回答依次作答，并记下问过的问题。"""

    answers: list[str] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)

    def answer(self, question: str) -> str:
        self.questions.append(question)
        if not self.answers:
            raise ClarificationError(f"剧本没有为这次反问预填回答：{question}")
        return self.answers.pop(0)


@dataclass(frozen=True)
class SimulatedUser:
    """模拟用户：按评测集里的真实参数作答（ADR-0010）。

    问题里出现某个参数名时只回答那个参数（快通道生成的问题一定带参数名）；否则把全部
    真实参数作为回答给出，交给提问方自己取用。
    """

    truth: Mapping[str, Any]

    def answer(self, question: str) -> str:
        asked = [key for key in self.truth if key in question]
        keys = asked or list(self.truth)
        return "、".join(str(self.truth[key]) for key in keys)


def is_superfluous(answer: str, request_text: str) -> bool:
    """回答的内容是否已经出现在请求原文里（多余反问，DESIGN 16）。"""
    normalized = _normalize(answer)
    return bool(normalized) and normalized in _normalize(request_text)


def clarification_question(missing: Sequence[str], properties: Mapping[str, Any]) -> str:
    """由代码拼出反问问题：缺哪个参数、它是什么、有哪些可选值。

    问题里保留参数名（回答方按参数名作答），有 `description` 时一并给出人话说明。
    """
    parts: list[str] = []
    for name in missing:
        spec = properties.get(name) or {}
        description = spec.get("description")
        text = f"{name}（{description}）" if isinstance(description, str) and description else name
        enum = spec.get("enum")
        if enum:
            text += "，可选：" + "、".join(str(value) for value in enum)
        parts.append(text)
    return "请补充以下信息：" + "；".join(parts) + "。"


def append_clarification(request_text: str, answer: str) -> str:
    """把反问的回答拼接到原请求后，只用来重新填参数（DESIGN 7.2）。"""
    return f"{request_text}{CLARIFICATION_SEPARATOR}{answer}"
