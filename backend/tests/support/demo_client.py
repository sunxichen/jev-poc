"""演示服务 HTTP/SSE seam 的测试工具：用 FastAPI 测试客户端读事件流并校验格式。"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from typing import Any

from fastapi.testclient import TestClient

from habit_agent.event_schema import EventEnvelope, validate_event

Messages = Iterator[tuple[str, str | None, dict[str, Any]]]

MAX_HEARTBEATS = 500
"""读流时最多容忍的心跳数（约 10 秒），防止期望的事件一直不来时测试卡死。"""


@contextmanager
def event_stream(client: TestClient) -> Iterator[Messages]:
    """逐条产出 (SSE 事件名, id, JSON 载荷)。"""
    with client.stream("GET", "/api/events") as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")

        def messages() -> Messages:
            name: str | None = None
            event_id: str | None = None
            for line in response.iter_lines():
                if line.startswith("event: "):
                    name = line.removeprefix("event: ")
                elif line.startswith("id: "):
                    event_id = line.removeprefix("id: ")
                elif line.startswith("data: "):
                    assert name is not None
                    yield name, event_id, json.loads(line.removeprefix("data: "))
                    name, event_id = None, None

        yield messages()


def read_until(messages: Messages, done: Callable[[dict[str, Any]], bool]) -> list[dict[str, Any]]:
    """读到 `done(事件)` 为真的那条为止，返回业务事件（不含心跳），并按共享定义校验格式。"""
    envelopes: list[dict[str, Any]] = []
    heartbeats = 0
    for name, event_id, payload in messages:
        if name == "heartbeat":
            heartbeats += 1
            assert heartbeats < MAX_HEARTBEATS, f"等不到期望的事件，已收到 {types(envelopes)}"
            continue
        envelope = EventEnvelope.model_validate(payload, strict=True)
        assert name == envelope.type
        assert event_id == str(envelope.seq)
        validate_event(envelope.type, envelope.data)
        envelopes.append(payload)
        if done(payload):
            return envelopes
    raise AssertionError("事件流提前结束")


def read_until_idle(messages: Messages, *, idle_count: int = 1) -> list[dict[str, Any]]:
    """读到第 `idle_count` 次"空闲"为止。"""
    remaining = idle_count

    def idle(envelope: dict[str, Any]) -> bool:
        nonlocal remaining
        if envelope["type"] == "busy_changed" and not envelope["data"]["busy"]:
            remaining -= 1
        return remaining == 0

    return read_until(messages, idle)


def read_until_type(messages: Messages, type_: str) -> list[dict[str, Any]]:
    return read_until(messages, lambda envelope: envelope["type"] == type_)


def types(envelopes: Sequence[dict[str, Any]]) -> list[str]:
    return [envelope["type"] for envelope in envelopes]
