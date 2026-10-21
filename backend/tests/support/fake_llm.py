"""按脚本返回的 Fake 大模型，以及编写脚本用的小工具。

脚本是一串步骤，每一步是一个 `LLMResponse`，或一个接收当前对话、返回 `LLMResponse`
的函数（用来模拟"模型读了工具结果再决定下一步"）。Fake 只是 DeepSeek 边界的替身：
它记录每次收到的请求，并按脚本里声明的耗时推进注入的假时钟。
"""

from __future__ import annotations

import itertools
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from habit_agent.llm import ChatMessage, LLMResponse, ModelConfig, ToolCall, ToolSpec
from habit_agent.metering import TokenUsage

Step = LLMResponse | Callable[[Sequence[ChatMessage]], LLMResponse]

DEFAULT_USAGE = TokenUsage(input_tokens=1000, output_tokens=50, cached_tokens=0)
DEFAULT_LATENCY_MS = 100

_call_ids = itertools.count(1)


class FakeClock:
    """手动推进的单调时钟（秒）。"""

    def __init__(self, start: float = 1000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance_ms(self, ms: int) -> None:
        self.now += ms / 1000


@dataclass(frozen=True)
class LLMRequest:
    messages: list[ChatMessage]
    model: ModelConfig
    tools: list[ToolSpec]


@dataclass
class ScriptedLLM:
    steps: list[Step]
    clock: FakeClock | None = None
    requests: list[LLMRequest] = field(default_factory=list)

    def complete(
        self,
        messages: Sequence[ChatMessage],
        *,
        model: ModelConfig,
        tools: Sequence[ToolSpec] = (),
    ) -> LLMResponse:
        self.requests.append(LLMRequest(list(messages), model, list(tools)))
        index = len(self.requests) - 1
        if index >= len(self.steps):
            raise AssertionError(f"Fake 大模型的脚本已用完（共 {len(self.steps)} 步）")
        step = self.steps[index]
        response = step if isinstance(step, LLMResponse) else step(messages)
        if response.model != model.name:
            response = _replace_model(response, model.name)
        if self.clock is not None:
            self.clock.advance_ms(response.latency_ms)
        return response

    @property
    def remaining(self) -> int:
        return len(self.steps) - len(self.requests)


def call_tool(
    name: str,
    args: dict[str, Any] | None = None,
    *,
    content: str | None = None,
    usage: TokenUsage = DEFAULT_USAGE,
    latency_ms: int = DEFAULT_LATENCY_MS,
) -> LLMResponse:
    """一步：模型调用一个工具。"""
    raw = json.dumps(args or {}, ensure_ascii=False)
    call = ToolCall(
        id=f"call_{next(_call_ids)}", name=name, arguments=args or {}, raw_arguments=raw
    )
    return LLMResponse(
        model="",
        content=content,
        tool_calls=(call,),
        reasoning_content=None,
        usage=usage,
        latency_ms=latency_ms,
        finish_reason="tool_calls",
    )


def call_tools(
    calls: Sequence[tuple[str, dict[str, Any]]],
    *,
    content: str | None = None,
    usage: TokenUsage = DEFAULT_USAGE,
    latency_ms: int = DEFAULT_LATENCY_MS,
) -> LLMResponse:
    """一步：模型在同一轮里调用多个工具。"""
    tool_calls = tuple(
        ToolCall(
            id=f"call_{next(_call_ids)}",
            name=name,
            arguments=args,
            raw_arguments=json.dumps(args, ensure_ascii=False),
        )
        for name, args in calls
    )
    return LLMResponse(
        model="",
        content=content,
        tool_calls=tool_calls,
        reasoning_content=None,
        usage=usage,
        latency_ms=latency_ms,
        finish_reason="tool_calls",
    )


def answer(
    text: str, *, usage: TokenUsage = DEFAULT_USAGE, latency_ms: int = DEFAULT_LATENCY_MS
) -> LLMResponse:
    """一步：模型给出最终回答。"""
    return LLMResponse(
        model="",
        content=text,
        tool_calls=(),
        reasoning_content=None,
        usage=usage,
        latency_ms=latency_ms,
        finish_reason="stop",
    )


def last_tool_output(messages: Sequence[ChatMessage]) -> Any:
    """对话中最近一次工具结果（JSON 解析后）。"""
    for message in reversed(messages):
        if message.role == "tool":
            return json.loads(message.content or "null")
    raise AssertionError("对话里还没有工具结果")


def _replace_model(response: LLMResponse, model: str) -> LLMResponse:
    return LLMResponse(
        model=model,
        content=response.content,
        tool_calls=response.tool_calls,
        reasoning_content=response.reasoning_content,
        usage=response.usage,
        latency_ms=response.latency_ms,
        finish_reason=response.finish_reason,
    )
