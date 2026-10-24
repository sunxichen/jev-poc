"""HabitAgent 中间件主入口：处理一条请求。

对外只有 `handle`（输入请求和一个可选的**反问回答方**）。内部按 Harness 的三个挂载点
组织：请求前（快通道）、工具返回后（入口裁剪，默认关闭）、任务结束后（技能工坊）。技能库有启用
技能时先走快通道；命中就直接返回，回退时慢通道用新的 Tool SDK 宿主和新的轨迹从头执行。
检查器判 pass 的慢通道轨迹交给技能工坊：快通道以 exec_error / verify_failed 回退时修复
那个技能，否则归纳；工坊同步运行，`handle` 在它完成后才返回（ADR-0005）。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any, Literal

from habit_agent.clarification import ClarificationResponder, WaitMeteredResponder
from habit_agent.decision import DecisionClient, WallClock, utc_now
from habit_agent.events import EventBus, EventType
from habit_agent.executor import SkillExecutor
from habit_agent.fast_path import FallbackReason, FastPath, FastPathReport
from habit_agent.forge import ForgeReport, SkillFailure, SkillForge
from habit_agent.library import SkillLibrary
from habit_agent.llm import LLMClient
from habit_agent.metering import Clock, Meter, PerRequestCost, default_clock, elapsed_ms
from habit_agent.pricing import DEFAULT_PRICING, Pricing, cost_payload
from habit_agent.pruning import ContextArchive, ContextPruner
from habit_agent.rules import parse_request
from habit_agent.scenarios import CheckResult, Outcome, ScenarioSet
from habit_agent.settings import AgentConfig
from habit_agent.slow_path import SlowPath, slow_path_system_prompt
from habit_agent.tools_sdk import ToolHost
from habit_agent.trace import Trace, TraceRecorder, TraceStore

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
    fallback_reason: FallbackReason | None
    outcome: Outcome
    check: CheckResult | None
    trace: Trace
    """产出最终结果的轨迹：命中时是快通道的轨迹，否则是慢通道的轨迹。"""
    trace_path: Path
    cost: PerRequestCost
    """单次成本（快通道与回退后的慢通道合计），不含技能工坊。"""
    forge: ForgeReport | None = None
    """技能工坊对这条请求做的工作；没有触发时为 None。"""
    fast: FastPathReport | None = None
    """快通道的过程；技能库没有启用技能时为 None。"""


class HabitAgent:
    def __init__(
        self,
        *,
        llm: LLMClient,
        scenarios: ScenarioSet,
        library: SkillLibrary,
        traces: TraceStore,
        events: EventBus,
        decisions: DecisionClient,
        config: AgentConfig,
        clock: Clock = default_clock,
        today: Callable[[], date] = date.today,
        now: WallClock = utc_now,
        executor: SkillExecutor | None = None,
        pricing: Pricing = DEFAULT_PRICING,
    ):
        """`pricing`：给 `metrics_updated` / `forge_finished` 的 cost 估算人民币金额，与评测报告
        同口径（请求内按慢通道模型计价，技能工坊按 forge 模型计价）。"""
        self._scenarios = scenarios
        self._library = library
        self._traces = traces
        self._events = events
        self._decisions = decisions
        self._clock = clock
        self._today = today
        self._pricing = pricing
        self._agent_model = config.models.agent.name
        executor = executor or SkillExecutor(
            timeout_seconds=config.script_timeout_seconds, clock=clock
        )
        self._slow_path = SlowPath(
            llm, model=config.models.agent, max_steps=config.slow_path_max_steps
        )
        self._fast_path = FastPath(
            llm=llm,
            param_model=config.models.param_filler,
            script_model=config.models.script,
            decisions=decisions,
            library=library,
            scenarios=scenarios,
            executor=executor,
            clock=clock,
            now=now,
            on_missing_param=config.on_missing_param,
        )
        self._forge = SkillForge(
            llm=llm,
            model=config.models.forge,
            script_model=config.models.script,
            library=library,
            scenarios=scenarios,
            traces=traces,
            executor=executor,
            decisions=decisions,
            max_retries=config.forge_max_retries,
            clock=clock,
            now=now,
            pricing=pricing,
        )
        self._fast_path_enabled = config.fast_path_enabled
        self._forge_enabled = config.forge_enabled
        self._pruning_enabled = config.pruning_enabled
        self._pruning_min_chars = config.pruning_min_chars
        self._pruning_chunk_chars = config.pruning_chunk_chars
        self._request_count = 0

    def handle(
        self,
        request: Request,
        *,
        clarify: ClarificationResponder | None = None,
        fast_path: bool | None = None,
        forge: bool | None = None,
        pruning: bool | None = None,
    ) -> RequestResult:
        """`fast_path` / `forge` / `pruning` 逐次覆盖 `AgentConfig` 里对应的开关，
        为 None 时用配置。"""
        use_fast_path = self._fast_path_enabled if fast_path is None else fast_path
        use_forge = self._forge_enabled if forge is None else forge
        use_pruning = self._pruning_enabled if pruning is None else pruning
        self._request_count += 1
        request_id = f"req_{self._request_count:04d}"
        started = self._clock()

        def emit(type_: EventType, data: dict[str, Any]) -> None:
            self._events.publish(type_, {"request_id": request_id, **data})

        emit("request_received", {"text": request.text, "scenario": request.scenario})

        meter = Meter()
        if clarify is not None:
            clarify = WaitMeteredResponder(clarify, meter, self._clock)
        today = self._today()
        facts = self._scenarios.facts(request.text, today)

        fast: FastPathReport | None = None
        if use_fast_path and self._library.active_names():
            recorder = self._traces.new_recorder()
            fast = self._fast_path.run(
                request.text,
                request_id=request_id,
                today=today,
                parsed=parse_request(request.text, today),
                facts=facts,
                recorder=recorder,
                meter=meter,
                emit=emit,
                clarify=clarify,
            )
            if fast.hit:
                assert fast.outcome is not None
                return self._record_outcome(
                    request_id,
                    self._finish(
                        request, request_id, started, meter, recorder, fast.outcome, emit, fast=fast
                    ),
                )
            recorder.final({"fallback_reason": fast.fallback_reason, "detail": fast.detail}, None)
            self._traces.save(recorder.trace)

        host = ToolHost(self._scenarios.tools(), meter=meter, clock=self._clock)
        recorder = self._traces.new_recorder()
        pruner: ContextPruner | None = None
        if use_pruning:
            trace_id = recorder.trace.trace_id
            pruner = ContextPruner(
                self._decisions,
                ContextArchive(self._traces.root / "context" / trace_id),
                task=request.text,
                request_id=request_id,
                trace_id=trace_id,
                meter=meter,
                emit=emit,
                min_chars=self._pruning_min_chars,
                chunk_chars=self._pruning_chunk_chars,
            )
        slow = self._slow_path.run(
            request.text,
            system_prompt=slow_path_system_prompt(
                today, can_ask_user=clarify is not None, can_expand=pruner is not None
            ),
            host=host,
            recorder=recorder,
            meter=meter,
            emit=emit,
            clarify=clarify,
            pruner=pruner,
        )
        outcome = Outcome(answer=slow.answer, artifacts=host.artifacts)
        result = self._finish(
            request, request_id, started, meter, recorder, outcome, emit, fast=fast
        )

        if use_forge and result.check is not None and result.check.passed:
            assert request.scenario is not None and request.truth is not None
            failure = SkillFailure.from_fast_path(fast) if fast is not None else None
            if failure is not None:
                assert fast is not None and fast.skill is not None
                report = self._forge.repair(
                    skill_name=fast.skill,
                    failure=failure,
                    request_text=request.text,
                    scenario_id=request.scenario,
                    truth=request.truth,
                    trace=recorder.trace,
                    emit=emit,
                    facts=facts,
                )
                return self._record_outcome(request_id, replace(result, forge=report))
            report = self._forge.distill(
                request_text=request.text,
                scenario_id=request.scenario,
                truth=request.truth,
                trace=recorder.trace,
                emit=emit,
                request_id=request_id,
                facts=facts,
            )
            result = replace(result, forge=report)
        return self._record_outcome(request_id, result)

    def _record_outcome(self, request_id: str, result: RequestResult) -> RequestResult:
        """请求结束后用检查器结论回填账本的真实结果（PRD 54；DESIGN 12）。

        技能工坊的 D5/D6 也写这条请求的账本，所以回填放在最后一步（工坊之后）。没有检查器
        结论（请求没带真实参数）时留空：没有真实结果可回填。
        """
        check = result.check
        if check is not None:
            self._decisions.record_outcome(
                request_id, outcome=check.verdict, reason="；".join(check.reasons) or None
            )
        return result

    def _finish(
        self,
        request: Request,
        request_id: str,
        started: float,
        meter: Meter,
        recorder: TraceRecorder,
        outcome: Outcome,
        emit: Callable[[EventType, dict[str, Any]], None],
        *,
        fast: FastPathReport | None,
    ) -> RequestResult:
        check = self._check(request, outcome)
        recorder.final(outcome.to_dict(), check.verdict if check else None)
        trace_path = self._traces.save(recorder.trace)
        cost = meter.snapshot(elapsed_ms(self._clock, started))
        if fast is None or (not fast.hit and fast.fallback_reason is None):
            path: RequestPath = "slow"
        else:
            path = "fast_hit" if fast.hit else "fast_fallback"
        reason = fast.fallback_reason if fast is not None else None
        usage = fast.usage.to_dict() if fast is not None and fast.usage is not None else None
        emit(
            "metrics_updated",
            {
                "path": path,
                "fallback_reason": reason,
                "cost": cost_payload(cost, self._pricing, self._agent_model),
                "skill_usage": usage,
                "check": {"verdict": check.verdict, "reasons": list(check.reasons)}
                if check is not None
                else None,
            },
        )
        return RequestResult(
            request_id=request_id,
            path=path,
            fallback_reason=reason,
            outcome=outcome,
            check=check,
            trace=recorder.trace,
            trace_path=trace_path,
            cost=cost,
            fast=fast,
        )

    def _check(self, request: Request, outcome: Outcome) -> CheckResult | None:
        if request.scenario is None or request.truth is None:
            return None
        return self._scenarios.get(request.scenario).check(request.truth, outcome)
