"""演示服务的运行核心：把同步的 HabitAgent 接到异步的 SSE 事件流上，并维护忙碌状态。

- `HabitAgent.handle` 是同步的，事件总线也是同步回调。每条请求在一个后台线程里执行；
  总线回调把事件编号、加时间戳后放进历史，再用 `loop.call_soon_threadsafe` 投递到每个
  SSE 连接各自的 asyncio 队列（线程 + 队列桥接）。
- 同一时刻只处理一条请求。`handle` 要等技能工坊完成才返回（ADR-0005），所以工坊工作
  期间同样是忙碌，`busy_changed` 会把原因从 request 切换为 forge。
- 新连接先收到全部历史再接着收实时事件，页面刷新后界面状态可以从事件重新归约出来。
- 运行时（大模型、Jev、技能库……）在第一次提交时才创建，缺密钥时只有提交失败，
  事件流照常可用。
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections import deque
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

from habit_agent.agent import HabitAgent, Request
from habit_agent.decision import WallClock, utc_now
from habit_agent.event_schema import BusyActivity
from habit_agent.events import Event, EventBus, EventType
from habit_agent.heartbeat import HEARTBEAT_EVENT, sse_message

logger = logging.getLogger(__name__)

HISTORY_LIMIT = 20_000


def _no_op() -> None:
    pass


@dataclass(frozen=True)
class DemoRuntime:
    """演示服务驱动的一套中间件：`agent` 必须把事件发到 `events` 上。"""

    agent: HabitAgent
    events: EventBus
    close: Callable[[], None] = field(default=_no_op)


RuntimeFactory = Callable[[], DemoRuntime]


class RuntimeUnavailable(Exception):
    """运行时无法创建（例如缺少密钥）。消息会原样返回给前端，不得包含密钥。"""


class Busy(Exception):
    activity: BusyActivity

    def __init__(self, activity: BusyActivity):
        super().__init__(activity)
        self.activity = activity


BUSY_MESSAGES: dict[BusyActivity, str] = {
    "request": "正在处理上一条请求，请稍后再发",
    "forge": "正在学习……学完才能发下一条",
}


class _Subscriber:
    def __init__(self, loop: asyncio.AbstractEventLoop):
        self._loop = loop
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    def push(self, envelope: dict[str, Any]) -> bool:
        try:
            self._loop.call_soon_threadsafe(self.queue.put_nowait, envelope)
        except RuntimeError:  # 连接所在的事件循环已经关闭
            return False
        return True


class DemoService:
    def __init__(
        self,
        runtime_factory: RuntimeFactory,
        *,
        now: WallClock = utc_now,
        history_limit: int = HISTORY_LIMIT,
    ):
        self._factory = runtime_factory
        self._now = now
        self._runtime: DemoRuntime | None = None
        self._runtime_lock = threading.Lock()
        # 一把锁保护忙碌状态、序号、历史和订阅者，保证所有连接看到同一个顺序
        self._lock = threading.Lock()
        self._seq = 0
        self._history: deque[dict[str, Any]] = deque(maxlen=history_limit)
        self._subscribers: list[_Subscriber] = []
        self._activity: BusyActivity | None = None
        self._request_id: str | None = None
        self._worker: threading.Thread | None = None

    # ------------------------------------------------------------ 提交

    def submit(self, request: Request) -> None:
        """开始处理一条请求并立即返回。忙碌时抛 `Busy`，运行时不可用时抛 `RuntimeUnavailable`。"""
        with self._lock:
            if self._activity is not None:
                raise Busy(self._activity)
        runtime = self._ensure_runtime()
        with self._lock:
            if self._activity is not None:
                raise Busy(self._activity)
            self._activity = "request"
            self._request_id = None
            self._append("busy_changed", self._busy_data())
            worker = threading.Thread(
                target=self._run, args=(runtime, request), name="habit-agent-request", daemon=True
            )
            self._worker = worker
        worker.start()

    def busy_state(self) -> dict[str, Any]:
        with self._lock:
            return self._busy_data()

    def wait_idle(self, timeout: float | None = None) -> bool:
        worker = self._worker
        if worker is not None:
            worker.join(timeout)
        return self.busy_state()["busy"] is False

    def close(self) -> None:
        self.wait_idle(timeout=1)
        if self._runtime is not None:
            self._runtime.close()

    def _ensure_runtime(self) -> DemoRuntime:
        with self._runtime_lock:
            if self._runtime is None:
                runtime = self._factory()
                runtime.events.subscribe(self._on_event)
                self._runtime = runtime
            return self._runtime

    def _run(self, runtime: DemoRuntime, request: Request) -> None:
        error: str | None = None
        try:
            runtime.agent.handle(request)
        except Exception as exc:
            logger.exception("处理请求失败")
            error = f"{type(exc).__name__}: {exc}"[:2000]
        with self._lock:
            self._activity = None
            self._append("busy_changed", {**self._busy_data(), "error": error})
            self._request_id = None

    def _on_event(self, event: Event) -> None:
        with self._lock:
            self._append(event.type, event.data)
            if event.type == "request_received":
                self._request_id = event.data["request_id"]
            elif event.type == "forge_started" and self._activity == "request":
                self._activity = "forge"
                self._append("busy_changed", self._busy_data())

    def _busy_data(self) -> dict[str, Any]:
        return {
            "busy": self._activity is not None,
            "activity": self._activity,
            "request_id": self._request_id,
            "error": None,
        }

    def _append(self, type_: EventType, data: dict[str, Any]) -> None:
        """调用方持有 `_lock`。"""
        self._seq += 1
        envelope = {
            "seq": self._seq,
            "ts": self._now().isoformat(timespec="milliseconds"),
            "type": type_,
            "data": data,
        }
        self._history.append(envelope)
        self._subscribers = [s for s in self._subscribers if s.push(envelope)]

    # ------------------------------------------------------------ 事件流

    async def stream(self, heartbeat_interval: float) -> AsyncIterator[str]:
        """SSE 报文：先补发历史，再实时转发；空闲时按间隔插入心跳。"""
        subscriber = _Subscriber(asyncio.get_running_loop())
        with self._lock:
            backlog = list(self._history)
            self._subscribers.append(subscriber)
        try:
            for envelope in backlog:
                yield _sse(envelope)
            loop = asyncio.get_running_loop()
            beats = 0
            next_beat = loop.time()
            while True:
                timeout = next_beat - loop.time()
                if timeout <= 0:
                    beats += 1
                    yield sse_message(HEARTBEAT_EVENT, {"seq": beats, "ts": _iso(self._now)})
                    next_beat = loop.time() + heartbeat_interval
                    continue
                try:
                    envelope = await asyncio.wait_for(subscriber.queue.get(), timeout)
                except TimeoutError:
                    continue
                yield _sse(envelope)
        finally:
            with self._lock:
                if subscriber in self._subscribers:
                    self._subscribers.remove(subscriber)


def _sse(envelope: dict[str, Any]) -> str:
    payload = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))
    return f"id: {envelope['seq']}\nevent: {envelope['type']}\ndata: {payload}\n\n"


def _iso(now: WallClock) -> str:
    return now().isoformat(timespec="milliseconds")
