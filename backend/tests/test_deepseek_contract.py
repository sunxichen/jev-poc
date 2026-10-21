"""DeepSeek 适配器契约测试：用录制的真实响应回放，不联网。

录制文件由 `python -m tests.support.record_deepseek` 生成。回放时同时检查两件事：
我们发出的请求体与当时 DeepSeek 接受的请求体完全一致；响应被解析成预期的消息与计量。
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest

from habit_agent.llm import ChatMessage, LLMError
from habit_agent.llm.deepseek import DeepSeekClient, build_request_body
from habit_agent.metering import TokenUsage
from habit_agent.settings import AgentConfig
from habit_agent.slow_path import slow_path_system_prompt
from tests.support.fake_llm import FakeClock
from tests.support.record_deepseek import QUERY_SQL, REQUEST_TEXT, THINKING_TEXT, TOOL_OUTPUT

FIXTURE = Path(__file__).parent / "fixtures" / "deepseek" / "tool_round_trip.json"
MODELS = AgentConfig().models


class ReplayTransport(httpx.BaseTransport):
    def __init__(self, exchanges: list[dict[str, Any]]):
        self._exchanges = exchanges
        self.requests: list[httpx.Request] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        recorded = self._exchanges[len(self.requests)]
        self.requests.append(request)
        return httpx.Response(200, json=recorded["response"])


def _client(transport: httpx.BaseTransport) -> DeepSeekClient:
    return DeepSeekClient(
        api_key="test-key",
        base_url="https://api.deepseek.com",
        http_client=httpx.Client(transport=transport),
        clock=FakeClock(),
    )


def test_tool_round_trip_matches_recorded_contract() -> None:
    exchanges = json.loads(FIXTURE.read_text(encoding="utf-8"))
    transport = ReplayTransport(exchanges)
    client = _client(transport)
    messages = [
        ChatMessage(role="system", content=slow_path_system_prompt(date(2026, 10, 21))),
        ChatMessage(role="user", content=REQUEST_TEXT),
    ]

    first = client.complete(messages, model=MODELS.agent, tools=[QUERY_SQL])

    sent = transport.requests[0]
    assert str(sent.url) == "https://api.deepseek.com/chat/completions"
    assert sent.headers["Authorization"] == "Bearer test-key"
    assert json.loads(sent.content) == exchanges[0]["request"]
    assert first.model == "deepseek-flash"
    assert first.finish_reason == "tool_calls"
    assert [call.name for call in first.tool_calls] == ["query_sql"]
    arguments = first.tool_calls[0].arguments
    assert arguments is not None
    assert arguments["sql"].startswith("SELECT SUM(amount)")
    assert first.usage == TokenUsage(input_tokens=429, output_tokens=84, cached_tokens=128)

    messages.append(first.as_message())
    messages.append(
        ChatMessage(role="tool", content=TOOL_OUTPUT, tool_call_id=first.tool_calls[0].id)
    )
    second = client.complete(messages, model=MODELS.agent, tools=[QUERY_SQL])

    assert json.loads(transport.requests[1].content) == exchanges[1]["request"]
    assert second.tool_calls == ()
    assert second.finish_reason == "stop"
    assert "123,456.78" in (second.content or "")
    assert second.usage == TokenUsage(input_tokens=546, output_tokens=105, cached_tokens=384)


def test_thinking_model_returns_reasoning_and_answer() -> None:
    exchanges = json.loads(FIXTURE.read_text(encoding="utf-8"))
    transport = ReplayTransport(exchanges[2:])

    response = _client(transport).complete(
        [ChatMessage(role="user", content=THINKING_TEXT)], model=MODELS.forge
    )

    assert json.loads(transport.requests[0].content) == exchanges[2]["request"]
    assert response.model == "deepseek-v4-pro"
    assert response.content == "391"
    assert response.reasoning_content
    assert response.usage == TokenUsage(input_tokens=95, output_tokens=55, cached_tokens=0)


def test_reasoning_content_is_sent_back_for_later_turns() -> None:
    message = ChatMessage(role="assistant", content="", reasoning_content="先想一想")

    body = build_request_body([message], model=MODELS.forge)

    assert body["messages"][0]["reasoning_content"] == "先想一想"


def test_http_error_raises_without_leaking_the_key() -> None:
    def reply(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "Authentication Fails"}})

    client = _client(httpx.MockTransport(reply))

    with pytest.raises(LLMError, match="401") as caught:
        client.complete([ChatMessage(role="user", content="hi")], model=MODELS.agent)
    assert "test-key" not in str(caught.value)


def test_missing_key_is_rejected_before_any_call() -> None:
    with pytest.raises(LLMError, match="DEEPSEEK_API_KEY"):
        DeepSeekClient(api_key="")
