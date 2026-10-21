"""SSE 心跳事件：打通前后端的最小路径。

事件格式沿用 DESIGN 14.2 的 SSE 约定，事件名为 `heartbeat`，
载荷是带自增序号和时间戳的 JSON。
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime

HEARTBEAT_EVENT = "heartbeat"


def sse_message(event: str, data: dict[str, object]) -> str:
    """把一条事件序列化成 SSE 报文（以空行结尾）。"""
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event}\ndata: {payload}\n\n"


async def heartbeat_stream(interval_seconds: float) -> AsyncIterator[str]:
    """按固定间隔无限产出心跳事件；第一条约立即发出。"""
    sequence = 0
    while True:
        sequence += 1
        yield sse_message(
            HEARTBEAT_EVENT,
            {
                "seq": sequence,
                "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
            },
        )
        await asyncio.sleep(interval_seconds)
