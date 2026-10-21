"""SSE 心跳端点的测试：格式、间隔、序号单调递增。"""

from __future__ import annotations

import json
import time
from datetime import datetime

from fastapi.testclient import TestClient

from habit_agent.app import create_app
from habit_agent.settings import Settings


def _read_events(client: TestClient, count: int) -> list[dict[str, object]]:
    """从 SSE 流里读取前 `count` 条事件后关闭连接。"""
    events: list[dict[str, object]] = []
    with client.stream("GET", "/api/events") as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        event_name: str | None = None
        for line in response.iter_lines():
            if line.startswith("event: "):
                event_name = line.removeprefix("event: ")
            elif line.startswith("data: "):
                assert event_name == "heartbeat"
                events.append(json.loads(line.removeprefix("data: ")))
                if len(events) == count:
                    break
    return events


def test_health() -> None:
    client = TestClient(create_app(Settings(heartbeat_interval_seconds=0.01)))
    assert client.get("/api/health").json() == {"status": "ok"}


def test_heartbeat_events_are_well_formed_and_ordered() -> None:
    client = TestClient(create_app(Settings(heartbeat_interval_seconds=0.01)))
    events = _read_events(client, 3)

    assert [event["seq"] for event in events] == [1, 2, 3]
    for event in events:
        ts = event["ts"]
        assert isinstance(ts, str)
        # ISO 8601 且带 UTC 偏移
        assert datetime.fromisoformat(ts).tzinfo is not None


def test_heartbeat_respects_configured_interval() -> None:
    interval = 0.2
    client = TestClient(create_app(Settings(heartbeat_interval_seconds=interval)))

    started = time.monotonic()
    events = _read_events(client, 3)
    elapsed = time.monotonic() - started

    assert len(events) == 3
    # 第一条立即发出，其余两条各等待一个间隔；给调度留出宽裕的下界。
    assert elapsed >= interval
