"""事件总线：中间件把处理过程推给订阅方（演示界面、CLI、测试）。

事件类型沿用 DESIGN 14.2 与 PRD 的清单，按 ticket 逐步加入 `EventType`。
每条事件的 data 都带 `request_id`。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

EventType = Literal[
    "request_received",
    "llm_step",
    "tool_step",
    "context_pruned",
    "metrics_updated",
    "forge_started",
    "forge_step",
    "forge_finished",
    "skill_admitted",
    "skill_rejected",
    "skill_upgraded",
    "decision_made",
    "param_filled",
    "script_started",
    "script_finished",
    "fallback",
    "clarification_asked",
    "clarification_answered",
    "effects_staged",
    "effects_committed",
    "effects_discarded",
    "busy_changed",
    "env_changed",
    "demo_reset",
    "eval_started",
    "eval_progress",
    "eval_finished",
]


@dataclass(frozen=True)
class Event:
    seq: int
    type: EventType
    data: dict[str, Any]


Handler = Callable[[Event], None]


class EventBus:
    def __init__(self) -> None:
        self._handlers: list[Handler] = []
        self._seq = 0

    def subscribe(self, handler: Handler) -> Callable[[], None]:
        self._handlers.append(handler)
        return lambda: self._handlers.remove(handler)

    def publish(self, type_: EventType, data: dict[str, Any]) -> Event:
        self._seq += 1
        event = Event(seq=self._seq, type=type_, data=data)
        for handler in list(self._handlers):
            handler(event)
        return event
