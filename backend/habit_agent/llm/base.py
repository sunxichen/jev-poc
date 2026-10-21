"""大模型客户端接口。慢通道只依赖这里的类型，运行时用 DeepSeek，测试用 Fake。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict

from habit_agent.metering import TokenUsage

Role = Literal["system", "user", "assistant", "tool"]


class ModelConfig(BaseModel):
    """一个模型用途（agent / forge / param_filler）的调用配置。"""

    model_config = ConfigDict(frozen=True)

    name: str
    thinking: bool = False
    reasoning_effort: Literal["low", "high", "max"] | None = None
    max_tokens: int | None = None


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any] | None
    """解析后的参数；模型给出的不是合法 JSON 对象时为 None。"""
    raw_arguments: str
    """模型原样给出的参数文本，回传给模型时原样使用。"""


@dataclass(frozen=True)
class ChatMessage:
    role: Role
    content: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None
    reasoning_content: str | None = None


@dataclass(frozen=True)
class LLMResponse:
    model: str
    content: str | None
    tool_calls: tuple[ToolCall, ...]
    reasoning_content: str | None
    usage: TokenUsage
    latency_ms: int
    finish_reason: str | None

    def as_message(self) -> ChatMessage:
        return ChatMessage(
            role="assistant",
            content=self.content,
            tool_calls=self.tool_calls,
            reasoning_content=self.reasoning_content,
        )


class LLMError(RuntimeError):
    """大模型服务调用失败。"""


class LLMClient(Protocol):
    def complete(
        self,
        messages: Sequence[ChatMessage],
        *,
        model: ModelConfig,
        tools: Sequence[ToolSpec] = (),
    ) -> LLMResponse: ...
