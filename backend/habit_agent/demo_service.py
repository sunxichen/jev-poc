"""演示服务的运行核心：把同步的 HabitAgent 接到异步的 SSE 事件流上，维护忙碌状态，
并按剧本执行"下一步"。

- `HabitAgent.handle` 是同步的，事件总线也是同步回调。每条请求在一个后台线程里执行；
  总线回调把事件编号、加时间戳后放进历史，再用 `loop.call_soon_threadsafe` 投递到每个
  SSE 连接各自的 asyncio 队列（线程 + 队列桥接）。
- 同一时刻只处理一条请求。`handle` 要等技能工坊完成才返回（ADR-0005），所以工坊工作
  期间同样是忙碌，`busy_changed` 会把原因从 request 切换为 forge。
- 反问：每条请求都带同一个界面输入回答方（ADR-0010，快通道和慢通道共用）。工作线程在
  回答方里等演示者提交回答；事件流先推出 `clarification_asked`，界面显示问题和剧本预填的
  回答，提交后请求继续。等太久或演示者取消时，回答方抛 `ClarificationError`。
- 剧本：服务记着下一步的位置。请求步骤提交请求，回答步骤回答正在等待的反问，环境步骤
  执行场景的环境变化操作；只有执行成功才前进。重置时归档旧环境（新的空技能库 + 初始
  mock 数据），剧本回到第一步，事件历史清空并发出 `demo_reset`。
- 新连接先收到全部历史再接着收实时事件，页面刷新后界面状态可以从事件重新归约出来。
- 后台评测（`eval_service`）通过 `publish` 把进度事件发到同一条事件流；它不占用忙碌状态，
  重置演示环境时也不清掉评测事件。
- 运行时（大模型、Jev、技能库……）在第一次需要时才创建，缺密钥时只有提交失败，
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
from habit_agent.clarification import InteractiveResponder
from habit_agent.decision import WallClock, utc_now
from habit_agent.demo_script import AnswerStep, DemoScript, EnvStep, RequestStep
from habit_agent.event_schema import BusyActivity
from habit_agent.events import Event, EventBus, EventType
from habit_agent.heartbeat import HEARTBEAT_EVENT, sse_message
from habit_agent.library import SkillLibrary
from habit_agent.scenarios import EnvChange, ScenarioSet

logger = logging.getLogger(__name__)

HISTORY_LIMIT = 20_000
DEFAULT_CLARIFICATION_TIMEOUT_SECONDS = 600.0
EVAL_EVENT_TYPES = frozenset({"eval_started", "eval_progress", "eval_finished"})
ANSWER_GRACE_SECONDS = 2.0
"""`clarification_asked` 发出后，工作线程要过一瞬间才开始等回答；回答来得太快时最多等这么久。"""


def _no_op() -> None:
    pass


def _nothing_archived() -> str | None:
    return None


@dataclass(frozen=True)
class DemoRuntime:
    """演示服务驱动的一套中间件：`agent` 必须把事件发到 `events` 上。
    `scenarios` 是 agent 用的同一组场景，环境操作在它上面执行。"""

    agent: HabitAgent
    events: EventBus
    scenarios: ScenarioSet | None = None
    library: SkillLibrary | None = None
    """agent 用的同一个技能库，供技能库面板和技能进化区域读取。"""
    close: Callable[[], None] = field(default=_no_op)


RuntimeFactory = Callable[[], DemoRuntime]


class RuntimeUnavailable(Exception):
    """运行时无法创建（例如缺少密钥）。消息会原样返回给前端，不得包含密钥。"""


class Busy(Exception):
    activity: BusyActivity

    def __init__(self, activity: BusyActivity):
        super().__init__(activity)
        self.activity = activity


class NoPendingClarification(Exception):
    """现在没有等待回答的反问。"""


class ScriptFinished(Exception):
    """剧本已经走完（或没有剧本）。"""


class UnknownEnvChange(KeyError):
    """场景不存在，或场景没有这个环境变化操作。"""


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
        script: DemoScript | None = None,
        reset_environment: Callable[[], str | None] = _nothing_archived,
        clarification_timeout: float = DEFAULT_CLARIFICATION_TIMEOUT_SECONDS,
        now: WallClock = utc_now,
        history_limit: int = HISTORY_LIMIT,
    ):
        """`reset_environment`：重置时归档旧环境，返回归档位置（没有旧环境时为 None）。"""
        self._factory = runtime_factory
        self._script = script
        self._reset_environment = reset_environment
        self._now = now
        self._responder = InteractiveResponder(clarification_timeout)
        self._runtime: DemoRuntime | None = None
        self._runtime_lock = threading.Lock()
        # 剧本、环境操作和重置这些控制动作依次执行，连点两下不会走两步
        self._control_lock = threading.Lock()
        # 一把锁保护忙碌状态、序号、历史、订阅者、剧本位置和开关，保证所有连接看到同一个顺序
        self._lock = threading.Lock()
        self._seq = 0
        self._history: deque[dict[str, Any]] = deque(maxlen=history_limit)
        self._subscribers: list[_Subscriber] = []
        self._activity: BusyActivity | None = None
        self._request_id: str | None = None
        self._awaiting: str | None = None
        """正在等回答的反问所属的请求。"""
        self._worker: threading.Thread | None = None
        self._cursor = 0
        self._fast_path = True
        self._pruning = False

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
                target=self._run,
                args=(runtime, request, self._fast_path, self._pruning),
                name="habit-agent-request",
                daemon=True,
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
        self._responder.cancel()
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

    def _run(self, runtime: DemoRuntime, request: Request, fast_path: bool, pruning: bool) -> None:
        error: str | None = None
        try:
            # 开关关掉即基线（快通道和技能工坊都关，同评测）；打开时用 AgentConfig 的默认。
            baseline = None if fast_path else False
            runtime.agent.handle(
                request,
                clarify=self._responder,
                fast_path=baseline,
                forge=baseline,
                pruning=pruning,
            )
        except Exception as exc:
            logger.exception("处理请求失败")
            error = f"{type(exc).__name__}: {exc}"[:2000]
        with self._lock:
            self._activity = None
            self._awaiting = None
            self._append("busy_changed", {**self._busy_data(), "error": error})
            self._request_id = None

    def _on_event(self, event: Event) -> None:
        with self._lock:
            self._append(event.type, event.data)
            request_id = event.data.get("request_id")
            if event.type == "request_received":
                self._request_id = request_id
            elif event.type == "forge_started" and self._activity == "request":
                self._activity = "forge"
                self._append("busy_changed", self._busy_data())
            if event.type == "clarification_asked":
                self._awaiting = request_id
            elif request_id is not None and request_id == self._awaiting:
                self._awaiting = None

    def publish(self, type_: EventType, data: dict[str, Any]) -> None:
        """从演示请求之外发一条事件到事件流（后台评测用），不影响忙碌状态。线程安全。"""
        with self._lock:
            self._append(type_, data)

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

    # ------------------------------------------------------------ 反问

    def answer(self, text: str) -> None:
        """回答正在等待的反问；没有在等时抛 `NoPendingClarification`。"""
        self._settle_clarification(
            lambda: self._responder.provide(text, wait_seconds=ANSWER_GRACE_SECONDS)
        )

    def cancel_clarification(self) -> None:
        """不回答这次反问：快通道按 param_missing 回退，慢通道的模型拿到一个工具错误。"""
        self._settle_clarification(
            lambda: self._responder.cancel(wait_seconds=ANSWER_GRACE_SECONDS)
        )

    def _settle_clarification(self, settle: Callable[[], bool]) -> None:
        with self._lock:
            awaiting = self._awaiting
        if awaiting is None or not settle():
            raise NoPendingClarification()

    # ------------------------------------------------------------ 环境操作

    def apply_env_change(self, scenario_id: str, change_id: str) -> EnvChange:
        """执行一个场景的环境变化操作，并在事件流里发 `env_changed`。忙碌时抛 `Busy`。"""
        with self._lock:
            if self._activity is not None:
                raise Busy(self._activity)
        runtime = self._ensure_runtime()
        with self._lock:
            if self._activity is not None:
                raise Busy(self._activity)
            try:
                if runtime.scenarios is None:
                    raise KeyError(scenario_id)
                scenario = runtime.scenarios.get(scenario_id)
            except KeyError:
                raise UnknownEnvChange(f"未注册的场景：{scenario_id}") from None
            before = {change.id: change.applied for change in scenario.env_changes()}
            if change_id not in before:
                raise UnknownEnvChange(f"场景 {scenario_id} 没有环境变化操作：{change_id}")
            change = scenario.apply_env_change(change_id)
            self._append(
                "env_changed",
                {
                    "scenario": scenario_id,
                    "change_id": change.id,
                    "title": change.title,
                    "description": change.description,
                    "changed": not before[change_id],
                },
            )
            return change

    # ------------------------------------------------------------ 剧本

    def script_state(self) -> dict[str, Any]:
        """剧本的全部回合和步骤，以及下一步的位置（`cursor`，全局步骤序号）。"""
        with self._lock:
            cursor = self._cursor
        script = self._script
        rounds: list[dict[str, Any]] = []
        index = 0
        for round_ in script.rounds if script else ():
            steps: list[dict[str, Any]] = []
            for step in round_.steps:
                item: dict[str, Any] = {"index": index, "kind": step.kind, "note": step.note}
                if step.kind == "env":
                    item.update(scenario=step.scenario, change=step.change)
                else:
                    item["text"] = step.text
                if step.kind == "request":
                    item.update(scenario=step.scenario, checked=step.truth is not None)
                steps.append(item)
                index += 1
            rounds.append(
                {"id": round_.id, "title": round_.title, "goal": round_.goal, "steps": steps}
            )
        return {
            "title": script.title if script else None,
            "rounds": rounds,
            "cursor": cursor,
            "total": index,
            "done": cursor >= index,
        }

    def run_next(self, text: str | None = None) -> dict[str, Any]:
        """执行剧本的下一步，成功后前进一步。`text`：演示者改过的请求或回答（不给就用预填）。"""
        with self._control_lock:
            step = self._next_step()
            if step.kind == "request":
                self.submit(
                    Request(text=text or step.text, scenario=step.scenario, truth=step.truth)
                )
            elif step.kind == "answer":
                self.answer(text or step.text)
            else:
                self.apply_env_change(step.scenario, step.change)
            with self._lock:
                self._cursor += 1
        return self.script_state()

    def skip(self) -> dict[str, Any]:
        """跳过下一步（例如系统没有反问，剧本里的预填回答用不上）。"""
        with self._control_lock:
            self._next_step()
            with self._lock:
                self._cursor += 1
        return self.script_state()

    def _next_step(self) -> RequestStep | AnswerStep | EnvStep:
        steps = self._script.steps() if self._script else []
        with self._lock:
            cursor = self._cursor
        if cursor >= len(steps):
            raise ScriptFinished()
        return steps[cursor][1]

    # ------------------------------------------------------------ 技能库

    def library(self) -> SkillLibrary | None:
        """当前演示环境的技能库（运行时不可用时抛 `RuntimeUnavailable`）。"""
        return self._ensure_runtime().library

    # ------------------------------------------------------------ 开关

    def switches(self) -> dict[str, bool]:
        with self._lock:
            return {"fast_path": self._fast_path, "pruning": self._pruning}

    def set_switches(
        self, *, fast_path: bool | None = None, pruning: bool | None = None
    ) -> dict[str, bool]:
        """从下一条请求起生效；正在处理的请求不受影响。没给的开关保持不变。"""
        with self._lock:
            if fast_path is not None:
                self._fast_path = fast_path
            if pruning is not None:
                self._pruning = pruning
        return self.switches()

    # ------------------------------------------------------------ 重置

    def reset(self) -> dict[str, Any]:
        """重置演示环境：归档旧环境、下次需要时重新创建运行时（新的空技能库 + 初始 mock
        数据），剧本回到第一步，快通道打开、入口裁剪关闭，事件历史清空后发出 `demo_reset`。
        忙碌时抛 `Busy`。"""
        with self._control_lock, self._runtime_lock:
            with self._lock:
                if self._activity is not None:
                    raise Busy(self._activity)
                runtime, self._runtime = self._runtime, None
            if runtime is not None:
                runtime.close()
            archived = self._reset_environment()
            with self._lock:
                # 后台评测和演示环境互不相干，重置后新连接仍要能看到评测进度
                kept = [e for e in self._history if e["type"] in EVAL_EVENT_TYPES]
                self._history.clear()
                self._history.extend(kept)
                self._cursor = 0
                self._fast_path = True
                self._pruning = False
                self._awaiting = None
                self._append("demo_reset", {"archived_to": archived})
        return self.script_state()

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
