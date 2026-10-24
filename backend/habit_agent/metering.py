"""单次计量：一条请求自身消耗的 token 与耗时（CONTEXT：单次成本）。

耗时只计 agent 自己的处理时间：反问时等用户回答的时间单列为 `wait_ms`，不计入 `total_ms`。

大模型 token 分输入、输出、缓存命中三项记录。`input_tokens` 是模型收到的全部输入
token（含缓存命中部分），`cached_tokens` 是其中命中缓存的部分，单列以便按不同单价计费。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any

Clock = Callable[[], float]
"""返回单调递增秒数的时钟。时间是测试边界，所有计时都通过注入的时钟取值。"""

default_clock: Clock = time.monotonic


def elapsed_ms(clock: Clock, started: float) -> int:
    return round((clock() - started) * 1000)


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0

    def __add__(self, other: TokenUsage) -> TokenUsage:
        return TokenUsage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cached_tokens=self.cached_tokens + other.cached_tokens,
        )


@dataclass(frozen=True)
class PerRequestCost:
    """单次成本。决策后端（Jev）单列：按输入 token 计费，耗时只计调用本身。"""

    llm_calls: int
    llm_tokens: TokenUsage
    llm_ms: int
    tool_calls: int
    tool_ms: int
    total_ms: int
    """端到端耗时，已扣除 `wait_ms`。"""
    jev_calls: int = 0
    jev_input_tokens: int = 0
    jev_ms: int = 0
    clarifications: int = 0
    """反问次数（DESIGN 16）。"""
    superfluous_clarifications: int = 0
    """其中对不缺参数的请求发起的多余反问数。"""
    wait_ms: int = 0
    """反问时等用户回答的时长（拿到回答、被取消或等超时都算）。旧数据没有这一项，读回为 0。"""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PerRequestCost:
        return cls(**{**data, "llm_tokens": TokenUsage(**data["llm_tokens"])})

    @classmethod
    def zero(cls) -> PerRequestCost:
        return cls(
            llm_calls=0, llm_tokens=TokenUsage(), llm_ms=0, tool_calls=0, tool_ms=0, total_ms=0
        )


class Meter:
    """一条请求内的计量累加器。"""

    def __init__(self) -> None:
        self._llm_calls = 0
        self._llm_tokens = TokenUsage()
        self._llm_ms = 0
        self._tool_calls = 0
        self._tool_ms = 0
        self._jev_calls = 0
        self._jev_input_tokens = 0
        self._jev_ms = 0
        self._clarifications = 0
        self._superfluous_clarifications = 0
        self._wait_ms = 0

    def record_llm(self, usage: TokenUsage, latency_ms: int) -> None:
        self._llm_calls += 1
        self._llm_tokens = self._llm_tokens + usage
        self._llm_ms += latency_ms

    def record_tool(self, latency_ms: int) -> None:
        self._tool_calls += 1
        self._tool_ms += latency_ms

    def record_decision(self, input_tokens: int, latency_ms: int) -> None:
        self._jev_calls += 1
        self._jev_input_tokens += input_tokens
        self._jev_ms += latency_ms

    def record_clarification(self, *, superfluous: bool) -> None:
        """一次反问拿到了回答。`superfluous` 表示这次反问对不缺参数的请求发起。"""
        self._clarifications += 1
        if superfluous:
            self._superfluous_clarifications += 1

    def record_wait(self, latency_ms: int) -> None:
        """一次等用户回答反问的时长。"""
        self._wait_ms += latency_ms

    def snapshot(self, wall_ms: int) -> PerRequestCost:
        """`wall_ms`：请求开始到现在的墙钟耗时；`total_ms` 从中扣除等待用户的时长。"""
        return PerRequestCost(
            llm_calls=self._llm_calls,
            llm_tokens=self._llm_tokens,
            llm_ms=self._llm_ms,
            tool_calls=self._tool_calls,
            tool_ms=self._tool_ms,
            total_ms=max(0, wall_ms - self._wait_ms),
            jev_calls=self._jev_calls,
            jev_input_tokens=self._jev_input_tokens,
            jev_ms=self._jev_ms,
            clarifications=self._clarifications,
            superfluous_clarifications=self._superfluous_clarifications,
            wait_ms=self._wait_ms,
        )
