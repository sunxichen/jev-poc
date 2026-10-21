"""慢通道：自写的薄 ReAct 循环（ADR-0009）。

大模型思考 → 调用工具 → 观察 → … → 最终回答。每次模型调用和工具调用都写入轨迹、
计入单次计量，并发出 llm_step / tool_step 事件。工具报错会作为工具结果交还模型。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from habit_agent.events import EventType
from habit_agent.llm import ChatMessage, LLMClient, ModelConfig, ToolCall, ToolSpec
from habit_agent.metering import Meter
from habit_agent.tools_sdk import ToolHost, ToolResult
from habit_agent.trace import TraceRecorder

Emit = Callable[[EventType, dict[str, Any]], None]

PREVIEW_CHARS = 500

_SYSTEM_PROMPT = """你是一名业务助理，通过调用工具完成用户的请求。
- 今天是 {today}。
- 数据与指标口径一律以工具返回为准，不要猜测或编造；不确定字段含义时，先查看表结构和口径说明。
- 用户要表格或图表时，调用对应的导出工具交付，不要只在回答里描述。
- 完成后用一两句中文告诉用户结果。"""


def slow_path_system_prompt(today: date) -> str:
    return _SYSTEM_PROMPT.format(today=today.isoformat())


@dataclass(frozen=True)
class SlowPathResult:
    answer: str | None
    llm_calls: int
    stopped: Literal["answered", "max_steps"]


class SlowPath:
    def __init__(self, llm: LLMClient, *, model: ModelConfig, max_steps: int):
        self._llm = llm
        self._model = model
        self._max_steps = max_steps

    def run(
        self,
        request_text: str,
        *,
        system_prompt: str,
        host: ToolHost,
        recorder: TraceRecorder,
        meter: Meter,
        emit: Emit,
    ) -> SlowPathResult:
        specs = [ToolSpec(tool.name, tool.description, tool.parameters) for tool in host.tools]
        messages = [
            ChatMessage(role="system", content=system_prompt),
            ChatMessage(role="user", content=request_text),
        ]
        recorder.request(request_text)

        for step in range(1, self._max_steps + 1):
            response = self._llm.complete(messages, model=self._model, tools=specs)
            meter.record_llm(response.usage, response.latency_ms)
            recorder.llm_call(response.model, response.usage, response.latency_ms)
            emit(
                "llm_step",
                {
                    "step": step,
                    "model": response.model,
                    "content": response.content,
                    "tool_calls": [
                        {"name": call.name, "args": _args_for_record(call)}
                        for call in response.tool_calls
                    ],
                    "input_tokens": response.usage.input_tokens,
                    "output_tokens": response.usage.output_tokens,
                    "cached_tokens": response.usage.cached_tokens,
                    "latency_ms": response.latency_ms,
                },
            )
            messages.append(response.as_message())
            if not response.tool_calls:
                return SlowPathResult(answer=response.content, llm_calls=step, stopped="answered")

            for call in response.tool_calls:
                args = _args_for_record(call)
                recorder.tool_call(call.name, args)
                result = self._call_tool(host, call)
                content = result.content()
                recorder.tool_result(call.name, result.ok, content)
                emit(
                    "tool_step",
                    {
                        "step": step,
                        "tool": call.name,
                        "args": args,
                        "ok": result.ok,
                        "error": result.error,
                        "output_preview": content[:PREVIEW_CHARS],
                        "output_chars": len(content),
                        "latency_ms": result.latency_ms,
                    },
                )
                messages.append(ChatMessage(role="tool", content=content, tool_call_id=call.id))

        return SlowPathResult(answer=None, llm_calls=self._max_steps, stopped="max_steps")

    @staticmethod
    def _call_tool(host: ToolHost, call: ToolCall) -> ToolResult:
        if call.arguments is None:
            return ToolResult(
                tool=call.name,
                ok=False,
                output=None,
                error=f"参数不是合法的 JSON 对象：{call.raw_arguments[:200]}",
                latency_ms=0,
            )
        return host.call(call.name, call.arguments)


def _args_for_record(call: ToolCall) -> dict[str, Any]:
    return call.arguments if call.arguments is not None else {"_raw": call.raw_arguments}
