"""慢通道：自写的薄 ReAct 循环（ADR-0009）。

大模型思考 → 调用工具 → 观察 → … → 最终回答。每次模型调用和工具调用都写入轨迹、
计入单次计量，并发出 llm_step / tool_step 事件。工具报错会作为工具结果交还模型。

注入反问回答方时，工具列表里会多一个不属于任何场景的 `ask_user` 工具（ADR-0010），
与快通道共用同一个回答方。

注入入口裁剪器时（DESIGN 11），工具输出先经它裁剪再进入上下文，工具列表里多一个
`expand` 取回工具；轨迹里仍记录工具输出原文。没有裁剪器时行为与之前完全一致。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from habit_agent.clarification import (
    ASK_USER_SPEC,
    ASK_USER_TOOL,
    ClarificationError,
    ClarificationResponder,
    is_superfluous,
)
from habit_agent.events import EventType
from habit_agent.llm import ChatMessage, LLMClient, ModelConfig, ToolCall, ToolSpec
from habit_agent.metering import Meter
from habit_agent.pruning import EXPAND_HINT, EXPAND_SPEC, EXPAND_TOOL, ContextPruner
from habit_agent.tools_sdk import ToolHost, ToolResult
from habit_agent.trace import TraceRecorder

Emit = Callable[[EventType, dict[str, Any]], None]

PREVIEW_CHARS = 500

_SYSTEM_PROMPT = """你是一名业务助理，通过调用工具完成用户的请求。
- 今天是 {today}。
- 数据与指标口径一律以工具返回为准，不要猜测或编造；不确定字段含义时，先查看表结构和口径说明。
- 用户要表格或图表时，调用对应的导出工具交付，不要只在回答里描述。
- 完成后用一两句中文告诉用户结果。"""

_ASK_USER_HINT = (
    "\n- 请求缺少完成任务所需的关键信息（比如没说是哪个部门、哪个月）时，"
    "先用 ask_user 工具向用户提问，不要自己猜测或假设一个取值。"
)


def slow_path_system_prompt(
    today: date, *, can_ask_user: bool = False, can_expand: bool = False
) -> str:
    prompt = _SYSTEM_PROMPT.format(today=today.isoformat())
    if can_ask_user:
        prompt += _ASK_USER_HINT
    if can_expand:
        prompt += EXPAND_HINT
    return prompt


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
        clarify: ClarificationResponder | None = None,
        pruner: ContextPruner | None = None,
    ) -> SlowPathResult:
        specs = [ToolSpec(tool.name, tool.description, tool.parameters) for tool in host.tools]
        if clarify is not None:
            specs.append(ASK_USER_SPEC)
        if pruner is not None:
            specs.append(EXPAND_SPEC)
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
                if pruner is not None and call.name == EXPAND_TOOL:
                    # 取回存档只是把移出的内容还给上下文，不是任务的一步，不进轨迹
                    result = pruner.expand(call.arguments)
                    content = result.content()
                else:
                    recorder.tool_call(call.name, args)
                    if call.name == ASK_USER_TOOL and clarify is not None:
                        result = self._ask_user(call, clarify, request_text, meter, emit)
                    else:
                        result = self._call_tool(host, call)
                    content = result.content()
                    recorder.tool_result(call.name, result.ok, content)
                    if pruner is not None and call.name != ASK_USER_TOOL:
                        content = pruner.admit(
                            step=step, tool=call.name, args=args, content=content
                        )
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

    @staticmethod
    def _ask_user(
        call: ToolCall,
        clarify: ClarificationResponder,
        request_text: str,
        meter: Meter,
        emit: Emit,
    ) -> ToolResult:
        """慢通道自己的反问工具：问同一个回答方，回答作为工具结果交还模型。"""
        question = (call.arguments or {}).get("question")
        if not isinstance(question, str) or not question.strip():
            return ToolResult(
                tool=ASK_USER_TOOL,
                ok=False,
                output=None,
                error="ask_user 需要一个非空的 question 参数",
                latency_ms=0,
            )
        emit("clarification_asked", {"source": "slow_path", "question": question})
        try:
            answer = clarify.answer(question)
        except ClarificationError as exc:
            return ToolResult(
                tool=ASK_USER_TOOL, ok=False, output=None, error=str(exc), latency_ms=0
            )
        superfluous = is_superfluous(answer, request_text)
        meter.record_clarification(superfluous=superfluous)
        emit(
            "clarification_answered",
            {
                "source": "slow_path",
                "question": question,
                "answer": answer,
                "superfluous": superfluous,
            },
        )
        return ToolResult(tool=ASK_USER_TOOL, ok=True, output=answer, error=None, latency_ms=0)


def _args_for_record(call: ToolCall) -> dict[str, Any]:
    return call.arguments if call.arguments is not None else {"_raw": call.raw_arguments}
