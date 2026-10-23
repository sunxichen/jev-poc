"""技能工坊：把慢通道的成功轨迹沉淀为技能（CONTEXT：归纳），以及修复、合并已有技能。

同步运行（ADR-0005）：HabitAgent 在返回前等它处理完。每次尝试依次做：forge 模型生成
技能草稿 → 校验草稿结构 → AST 白名单检查 → 沙箱重放验证（检查器判 pass）。失败时把
错误交还模型重试，最多 `max_retries` 次；全部失败则丢弃。工坊自己的消耗单独计量，
不计入请求的单次成本。

生成之前先问 D5（是否值得归纳）和 D6（新建 / 合并到 X / 丢弃），见 `gate.py`。D6 判为
合并到 X 时，和修复（`repair`）一样升级 X 的版本，见 `upgrade.py`。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Literal

from habit_agent.decision import Decision, DecisionClient, WallClock, utc_now
from habit_agent.events import EventType
from habit_agent.executor import SkillExecutor, check_script
from habit_agent.forge.draft import SkillDraft, parse_draft
from habit_agent.forge.gate import GatePlan, plan_distill
from habit_agent.forge.prompts import (
    distill_system_prompt,
    final_content,
    render_distill_request,
    retry_message,
)
from habit_agent.forge.upgrade import SkillFailure, SkillUpgrader
from habit_agent.library import (
    Commit,
    RegressionCase,
    SkillContent,
    SkillLibrary,
    SkillVersion,
    UpgradeOperation,
)
from habit_agent.llm import ChatMessage, LLMClient, LLMError, ModelConfig
from habit_agent.metering import Clock, Meter, PerRequestCost, default_clock, elapsed_ms
from habit_agent.pricing import DEFAULT_PRICING, Pricing, cost_payload
from habit_agent.scenarios import Outcome, ScenarioSet, scenario_checkpoint
from habit_agent.tools_sdk import ToolHost
from habit_agent.trace import Trace, TraceStore

Emit = Callable[[EventType, dict[str, Any]], None]
ForgeOperation = Literal["distill", "repair", "merge"]
ForgeStage = Literal["decide", "generate", "validate", "ast_check", "replay", "regression"]
ForgeOutcome = Literal["admitted", "upgraded", "rejected", "not_worth", "discarded"]
"""admitted：归纳出的新技能入库；upgraded：修复或合并产出的新版本通过回归验证，成为当前
版本；rejected：生成的技能（或新版本）没有通过验证——归纳时丢弃，升级时保持旧版本（棘轮）；
not_worth：D5 判为不值得归纳；discarded：D6 选了丢弃。"""

_GATE_OUTCOMES: dict[str, ForgeOutcome] = {
    "not_worth": "not_worth",
    "discard": "discarded",
}

_TRACEBACK_CHARS = 2000


@dataclass(frozen=True)
class ForgeAttempt:
    attempt: int
    errors: list[str] = field(default_factory=list)
    """这次尝试没通过的原因；为空表示通过。"""

    @property
    def passed(self) -> bool:
        return not self.errors


@dataclass(frozen=True)
class ForgeReport:
    operation: ForgeOperation
    trace_id: str
    outcome: ForgeOutcome
    attempts: list[ForgeAttempt]
    cost: PerRequestCost
    """技能工坊自身的消耗（学习耗时、token 和 D5/D6 的 Jev 调用），计入总账，不计入单次成本。"""
    skill: SkillVersion | None = None
    commit: Commit | None = None
    decisions: tuple[Decision, ...] = ()
    """D5、D6 的判定（off 的决策点不在其中）。"""
    merge_target: str | None = None
    """D6 选中"合并到 X"时的 X。"""
    review_reason: str | None = None
    """新建的技能为何待人工复核（D6 把握不足或决策后端不可用）。"""
    previous_version: int | None = None
    """升级（修复 / 合并）前的当前版本号。"""


class SkillForge:
    def __init__(
        self,
        *,
        llm: LLMClient,
        model: ModelConfig,
        script_model: ModelConfig,
        library: SkillLibrary,
        scenarios: ScenarioSet,
        traces: TraceStore,
        executor: SkillExecutor,
        decisions: DecisionClient,
        max_retries: int = 2,
        clock: Clock = default_clock,
        now: WallClock = utc_now,
        pricing: Pricing = DEFAULT_PRICING,
    ):
        """`pricing`：`forge_finished` 的 cost 里按 forge 模型估算的人民币金额。"""
        self._now = now
        self._pricing = pricing
        self._upgrader = SkillUpgrader(
            llm=llm,
            model=model,
            library=library,
            scenarios=scenarios,
            read_blob=traces.read_blob,
            replay=self._replay,
            max_retries=max_retries,
            now=now,
        )
        self._decisions = decisions
        self._llm = llm
        self._model = model
        self._script_model = script_model
        self._library = library
        self._scenarios = scenarios
        self._traces = traces
        self._executor = executor
        self._max_retries = max_retries
        self._clock = clock

    def distill(
        self,
        *,
        request_text: str,
        scenario_id: str,
        truth: Mapping[str, Any],
        trace: Trace,
        emit: Emit,
        request_id: str | None = None,
        facts: Sequence[str] = (),
    ) -> ForgeReport:
        """处理一条检查器判 pass 的轨迹：先过 D5、D6，需要新建时再归纳。

        `facts` 是事实提供器为这条请求算出的环境事实，交给模型参考，以便前置条件能用
        事实来回答（例如所请求的月份有没有数据）。
        """
        started = self._clock()
        meter = Meter()
        emit("forge_started", {"operation": "distill", "trace_id": trace.trace_id})
        plan = plan_distill(
            self._decisions,
            request_text=request_text,
            trace=trace,
            skills=self._library.active_skills(),
            request_id=request_id,
            meter=meter,
            emit=emit,
        )
        if plan.errors:
            emit(
                "forge_step",
                {
                    "operation": "distill",
                    "trace_id": trace.trace_id,
                    "attempt": 0,
                    "stage": "decide",
                    "ok": False,
                    "errors": list(plan.errors),
                },
            )
        if plan.action == "merge":
            assert plan.merge_target is not None
            return self._upgrade(
                "merge",
                plan.merge_target,
                None,
                request_text=request_text,
                scenario_id=scenario_id,
                truth=truth,
                trace=trace,
                emit=emit,
                facts=facts,
                meter=meter,
                started=started,
                decisions=plan.decisions,
            )
        if plan.action != "distill":
            report = ForgeReport(
                operation="distill",
                trace_id=trace.trace_id,
                outcome=_GATE_OUTCOMES[plan.action],
                attempts=[],
                cost=meter.snapshot(elapsed_ms(self._clock, started)),
                decisions=plan.decisions,
                merge_target=plan.merge_target,
            )
            return self._finish(report, emit)
        return self._generate(
            request_text, scenario_id, truth, trace, emit, plan, meter, started, facts
        )

    def repair(
        self,
        *,
        skill_name: str,
        failure: SkillFailure,
        request_text: str,
        scenario_id: str,
        truth: Mapping[str, Any],
        trace: Trace,
        emit: Emit,
        facts: Sequence[str] = (),
    ) -> ForgeReport:
        """快通道里技能失败、慢通道随后成功完成同一请求时，修复这个技能（不问 D5、D6）。"""
        started = self._clock()
        emit(
            "forge_started",
            {"operation": "repair", "trace_id": trace.trace_id, "skill": skill_name},
        )
        return self._upgrade(
            "repair",
            skill_name,
            failure,
            request_text=request_text,
            scenario_id=scenario_id,
            truth=truth,
            trace=trace,
            emit=emit,
            facts=facts,
            meter=Meter(),
            started=started,
        )

    def _upgrade(
        self,
        operation: UpgradeOperation,
        skill_name: str,
        failure: SkillFailure | None,
        *,
        request_text: str,
        scenario_id: str,
        truth: Mapping[str, Any],
        trace: Trace,
        emit: Emit,
        facts: Sequence[str],
        meter: Meter,
        started: float,
        decisions: tuple[Decision, ...] = (),
    ) -> ForgeReport:
        def step(attempt: int, stage: ForgeStage, errors: list[str], **extra: Any) -> None:
            emit(
                "forge_step",
                {
                    "operation": operation,
                    "trace_id": trace.trace_id,
                    "skill": skill_name,
                    "attempt": attempt,
                    "stage": stage,
                    "ok": not errors,
                    "errors": errors,
                    **extra,
                },
            )

        result = self._upgrader.run(
            operation=operation,
            skill_name=skill_name,
            failure=failure,
            request_text=request_text,
            scenario_id=scenario_id,
            truth=truth,
            trace=trace,
            facts=facts,
            meter=meter,
            step=step,
        )
        attempts = [
            ForgeAttempt(index, errors)
            for index, errors in enumerate(result.attempt_errors, start=1)
        ]
        previous = result.previous.version
        if result.skill is not None:
            emit(
                "skill_upgraded",
                {
                    "trace_id": trace.trace_id,
                    "operation": operation,
                    "name": skill_name,
                    "from_version": previous,
                    "version": result.skill.version,
                    "status": result.skill.status,
                    "attempts": len(attempts),
                    "cases": result.cases,
                    "change_summary": result.change_summary,
                    "pitfall": result.pitfall,
                    "commit": result.commit.sha,
                },
            )
        else:
            emit(
                "skill_rejected",
                {
                    "trace_id": trace.trace_id,
                    "operation": operation,
                    "name": skill_name,
                    "kept_version": previous,
                    "attempts": len(attempts),
                    "errors": attempts[-1].errors,
                    "commit": result.commit.sha,
                },
            )
        report = ForgeReport(
            operation=operation,
            trace_id=trace.trace_id,
            outcome="upgraded" if result.skill is not None else "rejected",
            attempts=attempts,
            cost=meter.snapshot(elapsed_ms(self._clock, started)),
            skill=result.skill,
            commit=result.commit,
            decisions=decisions,
            merge_target=skill_name if operation == "merge" else None,
            previous_version=previous,
        )
        return self._finish(report, emit)

    def _generate(
        self,
        request_text: str,
        scenario_id: str,
        truth: Mapping[str, Any],
        trace: Trace,
        emit: Emit,
        plan: GatePlan,
        meter: Meter,
        started: float,
        facts: Sequence[str],
    ) -> ForgeReport:

        def step(attempt: int, stage: ForgeStage, errors: list[str], **extra: Any) -> None:
            emit(
                "forge_step",
                {
                    "operation": "distill",
                    "trace_id": trace.trace_id,
                    "attempt": attempt,
                    "stage": stage,
                    "ok": not errors,
                    "errors": errors,
                    **extra,
                },
            )

        tools = self._scenarios.tools()
        messages = [
            ChatMessage(role="system", content=distill_system_prompt()),
            ChatMessage(
                role="user",
                content=render_distill_request(
                    request_text, trace, tools, self._traces.read_blob, facts=facts
                ),
            ),
        ]
        expected = final_content(trace)
        attempts: list[ForgeAttempt] = []
        admitted: tuple[SkillVersion, Commit] | None = None

        for attempt in range(1, self._max_retries + 2):
            try:
                response = self._llm.complete(messages, model=self._model)
            except LLMError as exc:
                errors = [f"调用技能工坊模型失败：{exc}"]
                step(attempt, "generate", errors)
                attempts.append(ForgeAttempt(attempt, errors))
                continue
            meter.record_llm(response.usage, response.latency_ms)
            step(
                attempt,
                "generate",
                [],
                model=response.model,
                input_tokens=response.usage.input_tokens,
                output_tokens=response.usage.output_tokens,
                cached_tokens=response.usage.cached_tokens,
                latency_ms=response.latency_ms,
            )

            draft, errors = parse_draft(response.content)
            step(attempt, "validate", errors)
            if draft is not None:
                case = RegressionCase(
                    params=draft.case_params,
                    scenario=scenario_id,
                    truth=dict(truth),
                    expected=expected,
                    source_trace=trace.trace_id,
                )
                errors = self._verify(draft, case, meter, partial(step, attempt))
                if not errors:
                    attempts.append(ForgeAttempt(attempt))
                    admitted = self._admit(draft, case, trace.trace_id, attempt, plan.review_reason)
                    break
            attempts.append(ForgeAttempt(attempt, errors))
            messages += [
                response.as_message(),
                ChatMessage(role="user", content=retry_message(errors)),
            ]

        cost = meter.snapshot(elapsed_ms(self._clock, started))
        if admitted is not None:
            skill, commit = admitted
            emit(
                "skill_admitted",
                {
                    "trace_id": trace.trace_id,
                    "name": skill.name,
                    "version": skill.version,
                    "status": skill.status,
                    "when_to_use": skill.when_to_use,
                    "attempts": len(attempts),
                    "commit": commit.sha,
                    "needs_review": plan.review_reason is not None,
                    "review_reason": plan.review_reason,
                },
            )
        else:
            emit(
                "skill_rejected",
                {
                    "trace_id": trace.trace_id,
                    "operation": "distill",
                    "attempts": len(attempts),
                    "errors": attempts[-1].errors,
                },
            )
        report = ForgeReport(
            operation="distill",
            trace_id=trace.trace_id,
            outcome="admitted" if admitted else "rejected",
            attempts=attempts,
            cost=cost,
            skill=admitted[0] if admitted else None,
            commit=admitted[1] if admitted else None,
            decisions=plan.decisions,
            review_reason=plan.review_reason if admitted else None,
        )
        return self._finish(report, emit)

    def _finish(self, report: ForgeReport, emit: Emit) -> ForgeReport:
        emit(
            "forge_finished",
            {
                "operation": report.operation,
                "trace_id": report.trace_id,
                "outcome": report.outcome,
                "skill": report.skill.name if report.skill else None,
                "version": report.skill.version if report.skill else None,
                "previous_version": report.previous_version,
                "merge_target": report.merge_target,
                "attempts": len(report.attempts),
                "cost": cost_payload(report.cost, self._pricing, self._model.name),
            },
        )
        return report

    def _verify(
        self,
        draft: SkillDraft,
        case: RegressionCase,
        meter: Meter,
        step: Callable[..., None],
    ) -> list[str]:
        violations = check_script(draft.script)
        step("ast_check", violations)
        if violations:
            return ["技能脚本没有通过 AST 白名单检查：", *violations]
        errors, extra = self._replay(draft.script, case, meter)
        step("replay", errors, **extra)
        return errors

    def _replay(
        self, script: str, case: RegressionCase, meter: Meter
    ) -> tuple[list[str], dict[str, Any]]:
        """重放验证：直接执行模式的新宿主 + 沙箱执行 + 场景检查器。

        场景提供 checkpoint() 时（如 S3）先在它的隔离范围里重放：副作用只落在场景的
        初始快照上，退出后恢复真实状态，所以重放不会重复派单或重复通知。
        """
        with scenario_checkpoint(self._scenarios.get(case.scenario)):
            return self._replay_in_place(script, case, meter)

    def _replay_in_place(
        self, script: str, case: RegressionCase, meter: Meter
    ) -> tuple[list[str], dict[str, Any]]:
        host = ToolHost(
            self._scenarios.tools(),
            meter=meter,
            clock=self._clock,
            llm=self._llm,
            llm_model=self._script_model,
        )
        result = self._executor.run(script, case.params, host)
        extra: dict[str, Any] = {"latency_ms": result.latency_ms, "tool_calls": result.tool_calls}
        if result.error is not None:
            detail = result.error.describe()[-_TRACEBACK_CHARS:]
            return [f"重放执行失败（{result.error.kind}）：{detail}"], extra
        assert result.output is not None
        answer = result.output.get("answer")
        outcome = Outcome(
            answer=answer if isinstance(answer, str) else result.summary,
            artifacts=host.artifacts,
        )
        check = self._scenarios.get(case.scenario).check(case.truth, outcome)
        extra["summary"] = result.summary
        if not check.passed:
            return ["重放结果没有通过检查器：" + "；".join(check.reasons)], extra
        return [], extra

    def _admit(
        self,
        draft: SkillDraft,
        case: RegressionCase,
        trace_id: str,
        attempt: int,
        review_reason: str | None,
    ) -> tuple[SkillVersion, Commit]:
        content = SkillContent(
            name=self._library.available_name(draft.name),
            description=draft.description,
            when_to_use=draft.when_to_use,
            not_for=draft.not_for,
            preconditions=draft.preconditions,
            params_schema=draft.params_schema,
            script=draft.script,
            cases=(case,),
        )
        notes = [f"验证：第 {attempt} 次生成通过 AST 检查与重放验证（检查器 pass）"]
        return self._library.admit(
            content,
            source_trace=trace_id,
            notes=notes,
            review_reason=review_reason,
            at=self._now().isoformat(),
        )
