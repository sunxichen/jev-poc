"""反问（CONTEXT：反问）：发现必填信息缺失时向用户提问，并拿到回答。

回答方是一个注入的接口（输入问题，返回回答），快通道和慢通道共用同一个回答方
（ADR-0010）。两个适配器：

- `PrefilledResponder`：演示回答方。按剧本预填的回答依次作答（CLI 用）。
- `InteractiveResponder`：演示回答方。等演示者在界面上提交回答（演示服务用，剧本预填的
  回答由界面带上来）。
- `SimulatedUser`：评测时的模拟用户。按评测集里的真实参数用自然语言作答。

`WaitMeteredResponder` 包在任意回答方外面，把每次等回答的时长记进计量：这段时间属于用户
（演示者打字、模拟用户作答），不算 agent 的耗时。

多余反问（DESIGN 16）：对不缺参数的请求发起的反问。这里按"回答的内容是否已经出现在
请求原文里"判断——回答里的信息请求本来就有，说明这次反问是多余的。
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from habit_agent.llm import ToolSpec
from habit_agent.metering import Clock, Meter, elapsed_ms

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


class InteractiveResponder:
    """演示回答方（界面输入）：在处理请求的工作线程里等演示者从界面提交回答。

    `answer` 会阻塞，直到 `provide` 给出回答、`cancel` 取消，或等满 `timeout_seconds`；
    后两种情况抛 `ClarificationError`，快通道按 param_missing 回退，慢通道把失败作为工具
    结果交还模型。剧本里的预填回答由界面带上来，所以服务端只需要这一个回答方。
    """

    def __init__(self, timeout_seconds: float):
        self._timeout = timeout_seconds
        self._cond = threading.Condition()
        self._question: str | None = None
        self._reply: str | None = None
        self._cancelled = False

    @property
    def pending(self) -> str | None:
        """正在等待回答的问题；没有在等时为 None。"""
        with self._cond:
            return self._question

    def answer(self, question: str) -> str:
        with self._cond:
            self._question, self._reply, self._cancelled = question, None, False
            try:
                self._cond.notify_all()
                self._cond.wait_for(
                    lambda: self._reply is not None or self._cancelled, self._timeout
                )
                if self._reply is not None:
                    return self._reply
                if self._cancelled:
                    raise ClarificationError(f"演示者取消了这次反问：{question}")
                raise ClarificationError(
                    f"等了 {self._timeout:g} 秒没有拿到回答，放弃这次反问：{question}"
                )
            finally:
                self._question, self._reply, self._cancelled = None, None, False

    def provide(self, text: str, *, wait_seconds: float = 0.0) -> bool:
        """交上回答。`wait_seconds`：问题刚发出、工作线程还没开始等时，最多等这么久。"""
        return self._settle(lambda: setattr(self, "_reply", text), wait_seconds)

    def cancel(self, *, wait_seconds: float = 0.0) -> bool:
        """取消正在等待的反问；没有在等时返回 False。"""
        return self._settle(lambda: setattr(self, "_cancelled", True), wait_seconds)

    def _settle(self, apply: Callable[[], None], wait_seconds: float) -> bool:
        with self._cond:
            ready = self._cond.wait_for(
                lambda: self._question is not None and self._reply is None and not self._cancelled,
                wait_seconds,
            )
            if not ready:
                return False
            apply()
            self._cond.notify_all()
            return True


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


@dataclass(frozen=True)
class WaitMeteredResponder:
    """把每次等回答的时长记为等待用户（`Meter.record_wait`），拿不到回答时也记。"""

    inner: ClarificationResponder
    meter: Meter
    clock: Clock

    def answer(self, question: str) -> str:
        started = self.clock()
        try:
            return self.inner.answer(question)
        finally:
            self.meter.record_wait(elapsed_ms(self.clock, started))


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
        if not enum and spec.get("type") == "array":
            items = spec.get("items")
            enum = items.get("enum") if isinstance(items, Mapping) else None
        if enum:
            text += "，可选：" + "、".join(str(value) for value in enum)
        parts.append(text)
    return "请补充以下信息：" + "；".join(parts) + "。"


def append_clarification(request_text: str, answer: str) -> str:
    """把反问的回答拼接到原请求后，用来重新填参数和做结果确认（DESIGN 7.2）；技能不重选。"""
    return f"{request_text}{CLARIFICATION_SEPARATOR}{answer}"
