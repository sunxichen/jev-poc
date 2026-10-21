"""Tool SDK 宿主：持有工具注册表，执行工具调用并计量。

慢通道的大模型和技能脚本调用同一套工具，都经过这里。当前只有直接执行模式；
快通道的暂存模式（ADR-0004）会在 `call` 这个唯一入口拦截 `side_effect=True` 的工具。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from habit_agent.metering import Clock, Meter, default_clock, elapsed_ms


class ToolError(Exception):
    """工具报告给调用方的错误，消息会原样交给模型或技能脚本。"""


@dataclass(frozen=True)
class ToolReturn:
    """工具函数可以返回它来同时交出产物（导出的表格、图表等）。"""

    output: Any
    artifact: dict[str, Any] | None = None


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    """JSON Schema（object），原样提供给大模型。"""
    func: Callable[..., Any]
    side_effect: bool = False


@dataclass(frozen=True)
class ToolResult:
    tool: str
    ok: bool
    output: Any
    error: str | None
    latency_ms: int

    def content(self) -> str:
        """交给大模型的文本形式。"""
        if not self.ok:
            return json.dumps({"error": self.error}, ensure_ascii=False)
        if isinstance(self.output, str):
            return self.output
        return json.dumps(self.output, ensure_ascii=False, default=str)


class ToolHost:
    """直接执行模式的 Tool SDK 宿主。每条请求使用一个新实例。"""

    def __init__(self, tools: Iterable[Tool], *, meter: Meter, clock: Clock = default_clock):
        self._tools: dict[str, Tool] = {}
        for tool in tools:
            if tool.name in self._tools:
                raise ValueError(f"工具重名：{tool.name}")
            self._tools[tool.name] = tool
        self._meter = meter
        self._clock = clock
        self._artifacts: list[dict[str, Any]] = []

    @property
    def tools(self) -> list[Tool]:
        return list(self._tools.values())

    @property
    def artifacts(self) -> list[dict[str, Any]]:
        """本次请求中工具交出的全部产物，按产生顺序。"""
        return list(self._artifacts)

    def call(self, name: str, args: Mapping[str, Any]) -> ToolResult:
        started = self._clock()
        tool = self._tools.get(name)
        if tool is None:
            known = "、".join(self._tools)
            return self._finish(name, started, error=f"未知工具：{name}。可用工具：{known}")
        try:
            returned = tool.func(**args)
        except ToolError as exc:
            return self._finish(name, started, error=str(exc))
        except TypeError as exc:
            return self._finish(name, started, error=f"参数错误：{exc}")
        except Exception as exc:  # noqa: BLE001 - 工具内部异常要交还给调用方，而不是中断请求
            return self._finish(name, started, error=f"{type(exc).__name__}: {exc}")
        if isinstance(returned, ToolReturn):
            if returned.artifact is not None:
                self._artifacts.append(returned.artifact)
            returned = returned.output
        return self._finish(name, started, output=returned)

    def _finish(
        self, name: str, started: float, *, output: Any = None, error: str | None = None
    ) -> ToolResult:
        latency = elapsed_ms(self._clock, started)
        self._meter.record_tool(latency)
        return ToolResult(
            tool=name, ok=error is None, output=output, error=error, latency_ms=latency
        )
