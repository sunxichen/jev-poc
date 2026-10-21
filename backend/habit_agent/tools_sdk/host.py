"""Tool SDK 宿主：持有工具注册表，执行工具调用并计量。

慢通道的大模型和技能脚本调用同一套工具，都经过这里。宿主有两种模式（ADR-0004）：

- 直接执行（默认）：慢通道和重放验证使用，工具调用立即生效。
- 暂存（staging=True）：快通道使用。有副作用的工具（`side_effect=True`）不真正执行，
  而是用工具的 `preview` 验证参数并记入暂存清单，向调用方返回成功回执；只读工具照常
  执行。结果确认（D4）通过后由 `commit` 按清单真正执行，否则 `discard` 丢弃。
  因此暂存模式下"写后读"看不到写入的效果，技能脚本不能依赖先写后读。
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
class EffectPreview:
    """有副作用的工具在暂存模式下的预览：验证参数（不改动任何状态）后返回。

    summary 是一句话中文简述（"打算做什么"），进入暂存清单，交给结果确认（D4）和
    事件；output 是返回给调用方的成功回执，应尽量接近真正执行时的返回。
    """

    summary: str
    output: Any


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    """JSON Schema（object），原样提供给大模型。"""
    func: Callable[..., Any]
    side_effect: bool = False
    """True 表示这个工具会改变外部状态；快通道（暂存模式）里它只进暂存清单。"""
    preview: Callable[..., EffectPreview] | None = None
    """暂存模式下代替 func 做参数验证并给出预览；side_effect=True 时必须提供。"""

    def __post_init__(self) -> None:
        if self.side_effect and self.preview is None:
            raise ValueError(f"工具 {self.name} 声明了副作用，必须提供暂存预览 preview")


@dataclass(frozen=True)
class StagedEffect:
    """暂存清单里的一项：一次被推迟的有副作用的工具调用。"""

    tool: str
    args: dict[str, Any]
    summary: str
    """一句话中文简述（来自工具的 preview），交给 D4 和事件。"""
    receipt: Any
    """暂存时返回给调用方的回执。"""

    def to_dict(self) -> dict[str, Any]:
        return {"tool": self.tool, "args": self.args, "summary": self.summary}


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
    """Tool SDK 宿主。每条请求使用一个新实例；快通道用 `staging=True` 的实例。"""

    def __init__(
        self,
        tools: Iterable[Tool],
        *,
        meter: Meter,
        clock: Clock = default_clock,
        staging: bool = False,
    ):
        self._tools: dict[str, Tool] = {}
        for tool in tools:
            if tool.name in self._tools:
                raise ValueError(f"工具重名：{tool.name}")
            self._tools[tool.name] = tool
        self._meter = meter
        self._clock = clock
        self._staging = staging
        self._staged: list[StagedEffect] = []
        self._artifacts: list[dict[str, Any]] = []

    @property
    def tools(self) -> list[Tool]:
        return list(self._tools.values())

    @property
    def staging(self) -> bool:
        return self._staging

    @property
    def artifacts(self) -> list[dict[str, Any]]:
        """本次请求中工具交出的全部产物，按产生顺序。"""
        return list(self._artifacts)

    @property
    def staged_effects(self) -> list[StagedEffect]:
        """暂存清单：已记录但尚未真正执行的副作用，按产生顺序。"""
        return list(self._staged)

    def call(self, name: str, args: Mapping[str, Any]) -> ToolResult:
        started = self._clock()
        tool = self._tools.get(name)
        if tool is None:
            known = "、".join(self._tools)
            return self._finish(name, started, error=f"未知工具：{name}。可用工具：{known}")
        if self._staging and tool.side_effect:
            return self._stage(tool, dict(args), started)
        return self._execute(tool, args, started)

    def commit(self) -> list[ToolResult]:
        """提交暂存清单：按记录顺序真正执行每一条副作用，并清空清单。

        只在结果确认（D4）通过后调用。提交时工具交出的产物照常计入 `artifacts`。
        """
        staged, self._staged = self._staged, []
        return [
            self._execute(self._tools[effect.tool], effect.args, self._clock()) for effect in staged
        ]

    def discard(self) -> list[StagedEffect]:
        """丢弃暂存清单（不通过或执行异常时），返回被丢弃的条目。外部状态不受影响。"""
        staged, self._staged = self._staged, []
        return staged

    def _stage(self, tool: Tool, args: dict[str, Any], started: float) -> ToolResult:
        """暂存一条副作用：用 preview 验证参数（失败的调用不进清单），记录后返回回执。"""
        assert tool.preview is not None  # Tool.__post_init__ 保证
        try:
            previewed = tool.preview(**args)
        except ToolError as exc:
            return self._finish(tool.name, started, error=str(exc))
        except TypeError as exc:
            return self._finish(tool.name, started, error=f"参数错误：{exc}")
        except Exception as exc:  # noqa: BLE001 - 工具内部异常要交还给调用方，而不是中断请求
            return self._finish(tool.name, started, error=f"{type(exc).__name__}: {exc}")
        self._staged.append(
            StagedEffect(
                tool=tool.name,
                args=args,
                summary=previewed.summary,
                receipt=previewed.output,
            )
        )
        return self._finish(tool.name, started, output=previewed.output)

    def _execute(self, tool: Tool, args: Mapping[str, Any], started: float) -> ToolResult:
        try:
            returned = tool.func(**args)
        except ToolError as exc:
            return self._finish(tool.name, started, error=str(exc))
        except TypeError as exc:
            return self._finish(tool.name, started, error=f"参数错误：{exc}")
        except Exception as exc:  # noqa: BLE001 - 工具内部异常要交还给调用方，而不是中断请求
            return self._finish(tool.name, started, error=f"{type(exc).__name__}: {exc}")
        if isinstance(returned, ToolReturn):
            if returned.artifact is not None:
                self._artifacts.append(returned.artifact)
            returned = returned.output
        return self._finish(tool.name, started, output=returned)

    def _finish(
        self, name: str, started: float, *, output: Any = None, error: str | None = None
    ) -> ToolResult:
        latency = elapsed_ms(self._clock, started)
        self._meter.record_tool(latency)
        return ToolResult(
            tool=name, ok=error is None, output=output, error=error, latency_ms=latency
        )
