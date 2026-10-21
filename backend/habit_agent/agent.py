"""HabitAgent 中间件主入口：处理一条请求。

对外只有 `handle`。内部按 Harness 的三个挂载点组织：请求前（快通道，05）、
工具返回后（入口裁剪，17）、任务结束后（技能工坊，03）。快通道接入之前，
所有请求都交给慢通道。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Literal

from habit_agent.events import EventBus, EventType
from habit_agent.library import SkillLibrary
from habit_agent.llm import LLMClient
from habit_agent.metering import Clock, Meter, PerRequestCost, default_clock, elapsed_ms
from habit_agent.scenarios import CheckResult, Outcome, ScenarioSet
from habit_agent.settings import AgentConfig
from habit_agent.slow_path import SlowPath, slow_path_system_prompt
from habit_agent.tools_sdk import ToolHost
from habit_agent.trace import Trace, TraceStore

RequestPath = Literal["slow", "fast_hit", "fast_fallback"]


@dataclass(frozen=True)
class Request:
    text: str
    scenario: str | None = None
    """场景 id。与 `truth` 一起提供时，请求结束后由该场景的检查器判卷。"""
    truth: Mapping[str, Any] | None = None
    """真实参数（评测集或剧本提供）。决策后端和大模型看不到它。"""


@dataclass(frozen=True)
class RequestResult:
    request_id: str
    path: RequestPath
    fallback_reason: str | None
    outcome: Outcome
    check: CheckResult | None
    trace: Trace
    trace_path: Path
    cost: PerRequestCost


class HabitAgent:
    def __init__(
        self,
        *,
        llm: LLMClient,
        scenarios: ScenarioSet,
        library: SkillLibrary,
        traces: TraceStore,
        events: EventBus,
        config: AgentConfig,
        clock: Clock = default_clock,
        today: Callable[[], date] = date.today,
    ):
        self._scenarios = scenarios
        self._library = library
        self._traces = traces
        self._events = events
        self._clock = clock
        self._today = today
        self._slow_path = SlowPath(
            llm, model=config.models.agent, max_steps=config.slow_path_max_steps
        )
        self._request_count = 0

    def handle(self, request: Request) -> RequestResult:
        self._request_count += 1
        request_id = f"req_{self._request_count:04d}"
        started = self._clock()

        def emit(type_: EventType, data: dict[str, Any]) -> None:
            self._events.publish(type_, {"request_id": request_id, **data})

        emit("request_received", {"text": request.text, "scenario": request.scenario})

        meter = Meter()
        host = ToolHost(self._scenarios.tools(), meter=meter, clock=self._clock)
        recorder = self._traces.new_recorder()
        slow = self._slow_path.run(
            request.text,
            system_prompt=slow_path_system_prompt(self._today()),
            host=host,
            recorder=recorder,
            meter=meter,
            emit=emit,
        )
        outcome = Outcome(answer=slow.answer, artifacts=host.artifacts)
        check = self._check(request, outcome)
        recorder.final(outcome.to_dict(), check.verdict if check else None)
        trace_path = self._traces.save(recorder.trace)

        cost = meter.snapshot(elapsed_ms(self._clock, started))
        emit("metrics_updated", {"path": "slow", "cost": cost.to_dict()})
        return RequestResult(
            request_id=request_id,
            path="slow",
            fallback_reason=None,
            outcome=outcome,
            check=check,
            trace=recorder.trace,
            trace_path=trace_path,
            cost=cost,
        )

    def _check(self, request: Request, outcome: Outcome) -> CheckResult | None:
        if request.scenario is None or request.truth is None:
            return None
        return self._scenarios.get(request.scenario).check(request.truth, outcome)
