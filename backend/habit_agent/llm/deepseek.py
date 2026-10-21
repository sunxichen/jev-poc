"""DeepSeek 适配器：OpenAI 兼容的 Chat Completions 接口（POST {base_url}/chat/completions）。

- 思考模式用 `thinking: {"type": "enabled" | "disabled"}` 切换，思考强度用 `reasoning_effort`。
- 思考模式下带 tools 的请求，之前每一轮的 `reasoning_content` 都必须原样回传，否则返回 400。
- 计量：`prompt_tokens` 是全部输入（含缓存命中），`prompt_cache_hit_tokens` 是缓存命中部分，
  `completion_tokens` 是输出（含思考 token）。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import httpx

from habit_agent.llm.base import (
    ChatMessage,
    LLMError,
    LLMResponse,
    ModelConfig,
    ToolCall,
    ToolSpec,
)
from habit_agent.metering import Clock, TokenUsage, default_clock, elapsed_ms
from habit_agent.settings import Settings


class DeepSeekClient:
    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://api.deepseek.com",
        timeout_seconds: float = 120.0,
        http_client: httpx.Client | None = None,
        clock: Clock = default_clock,
    ):
        if not api_key:
            raise LLMError("未配置 DEEPSEEK_API_KEY")
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self._http = http_client or httpx.Client(timeout=timeout_seconds)
        self._clock = clock

    @classmethod
    def from_settings(cls, settings: Settings) -> DeepSeekClient:
        return cls(
            api_key=settings.deepseek_api_key,
            base_url=settings.deepseek_base_url,
            timeout_seconds=settings.deepseek_timeout_seconds,
        )

    def close(self) -> None:
        self._http.close()

    def complete(
        self,
        messages: Sequence[ChatMessage],
        *,
        model: ModelConfig,
        tools: Sequence[ToolSpec] = (),
    ) -> LLMResponse:
        body = build_request_body(messages, model=model, tools=tools)
        started = self._clock()
        try:
            response = self._http.post(self._url, json=body, headers=self._headers)
        except httpx.HTTPError as exc:
            raise LLMError(f"DeepSeek 请求失败：{type(exc).__name__}: {exc}") from exc
        latency = elapsed_ms(self._clock, started)
        if response.status_code >= 400:
            raise LLMError(f"DeepSeek 返回 {response.status_code}：{response.text[:500]}")
        return parse_response(response.json(), latency_ms=latency)


def build_request_body(
    messages: Sequence[ChatMessage], *, model: ModelConfig, tools: Sequence[ToolSpec] = ()
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": model.name,
        "messages": [_message_to_wire(message) for message in messages],
        "thinking": {"type": "enabled" if model.thinking else "disabled"},
        "stream": False,
    }
    if model.thinking and model.reasoning_effort:
        body["reasoning_effort"] = model.reasoning_effort
    if model.max_tokens is not None:
        body["max_tokens"] = model.max_tokens
    if tools:
        body["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters,
                },
            }
            for tool in tools
        ]
    return body


def parse_response(payload: dict[str, Any], *, latency_ms: int) -> LLMResponse:
    try:
        choice = payload["choices"][0]
        message = choice["message"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMError(f"DeepSeek 响应缺少 choices：{str(payload)[:500]}") from exc
    usage = payload.get("usage") or {}
    cached = usage.get("prompt_cache_hit_tokens")
    if cached is None:
        cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
    return LLMResponse(
        model=payload.get("model", ""),
        content=message.get("content"),
        tool_calls=tuple(_tool_call_from_wire(item) for item in message.get("tool_calls") or []),
        reasoning_content=message.get("reasoning_content"),
        usage=TokenUsage(
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
            cached_tokens=cached or 0,
        ),
        latency_ms=latency_ms,
        finish_reason=choice.get("finish_reason"),
    )


def _message_to_wire(message: ChatMessage) -> dict[str, Any]:
    if message.role == "tool":
        return {"role": "tool", "tool_call_id": message.tool_call_id, "content": message.content}
    wire: dict[str, Any] = {"role": message.role, "content": message.content or ""}
    if message.role == "assistant":
        if message.tool_calls:
            wire["tool_calls"] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.name, "arguments": call.raw_arguments},
                }
                for call in message.tool_calls
            ]
        if message.reasoning_content is not None:
            wire["reasoning_content"] = message.reasoning_content
    return wire


def _tool_call_from_wire(item: dict[str, Any]) -> ToolCall:
    function = item.get("function") or {}
    raw = function.get("arguments") or "{}"
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        parsed = None
    return ToolCall(
        id=item.get("id", ""),
        name=function.get("name", ""),
        arguments=parsed if isinstance(parsed, dict) else None,
        raw_arguments=raw,
    )
