"""快通道（DESIGN 5.1）：由 Jev 判断后直接执行已有技能。

1. 一次 Jev 调用：D1（全部启用技能 + "以上都不匹配"，选项描述含不适用描述）和全部启用
   技能的 D2 前置条件。状态按 D1、D2 的帧组装后取并集，含规则预解析结果和环境事实。
2. 参数填充：规则解析 → D3 → param_filler 模型 → schema 校验（见 `params.py`）。缺必填参数
   时按配置反问（默认）或以 `param_missing` 回退；反问的回答拼接到原请求后只重新填参数，
   已选中的技能不变（DESIGN 7.2、ADR-0010）。
3. 在子进程沙箱里以暂存模式执行技能脚本：有副作用的工具调用只进暂存清单（ADR-0004）。
4. D4 结果确认（状态带上暂存清单）：通过则提交暂存清单，不通过或执行异常则丢弃。

任何一步不通过都以对应的回退原因结束，由调用方用新的 Tool SDK 宿主和新的轨迹从头
执行慢通道。被选中的技能每次都记录使用统计，停用规则由技能库执行。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from habit_agent.clarification import (
    ClarificationError,
    ClarificationResponder,
    append_clarification,
    clarification_question,
    is_superfluous,
)
from habit_agent.decision import (
    Decision,
    DecisionClient,
    DecisionError,
    WallClock,
    assemble_state,
    merge_states,
)
from habit_agent.events import EventType
from habit_agent.executor import ExecResult, SkillExecutor
from habit_agent.fast_path.params import FilledParam, ParamFill, ParamFiller
from habit_agent.fast_path.questions import (
    NO_MATCH,
    match_question,
    precondition_id,
    precondition_questions,
    verify_question,
)
from habit_agent.library import SkillLibrary, SkillVersion, UsageRecord, UseOutcome
from habit_agent.llm import LLMClient, ModelConfig
from habit_agent.metering import Clock, Meter
from habit_agent.scenarios import Outcome, ScenarioSet
from habit_agent.tools_sdk import StagedEffect, ToolHost, ToolResult
from habit_agent.trace import TraceRecorder

Emit = Callable[[EventType, dict[str, Any]], None]
FallbackReason = Literal[
    "no_match",
    "low_confidence",
    "precondition_failed",
    "param_missing",
    "param_invalid",
    "exec_error",
    "verify_failed",
]


@dataclass(frozen=True)
class FastPathReport:
    """快通道对一条请求做的全部工作。`hit` 与 `fallback_reason` 都为假时表示快通道没有
    接手（D1 为 shadow），请求照常走慢通道。"""

    trace_id: str
    hit: bool
    fallback_reason: FallbackReason | None = None
    detail: str | None = None
    skill: str | None = None
    skill_version: int | None = None
    decisions: tuple[Decision, ...] = ()
    params: tuple[FilledParam, ...] = ()
    execution: ExecResult | None = None
    outcome: Outcome | None = None
    usage: UsageRecord | None = None


class FastPath:
    def __init__(
        self,
        *,
        llm: LLMClient,
        param_model: ModelConfig,
        script_model: ModelConfig,
        decisions: DecisionClient,
        library: SkillLibrary,
        scenarios: ScenarioSet,
        executor: SkillExecutor,
        clock: Clock,
        now: WallClock,
        on_missing_param: Literal["ask_user", "fallback"] = "ask_user",
    ):
        self._decisions = decisions
        self._library = library
        self._scenarios = scenarios
        self._executor = executor
        self._clock = clock
        self._now = now
        self._on_missing_param = on_missing_param
        self._llm = llm
        self._script_model = script_model
        self._filler = ParamFiller(llm=llm, model=param_model, decisions=decisions)

    def run(
        self,
        request_text: str,
        *,
        request_id: str,
        today: date,
        parsed: Mapping[str, str],
        facts: Sequence[str],
        recorder: TraceRecorder,
        meter: Meter,
        emit: Emit,
        clarify: ClarificationResponder | None = None,
    ) -> FastPathReport:
        run = _Run(self, request_text, request_id, today, recorder, meter, emit, clarify)
        recorder.request(request_text)
        return run.execute(parsed, facts)

    def _record_use(self, name: str, outcome: UseOutcome) -> UsageRecord:
        return self._library.record_use(name, outcome, at=self._now().isoformat())


class _Run:
    """一次快通道执行的过程状态。"""

    def __init__(
        self,
        owner: FastPath,
        request_text: str,
        request_id: str,
        today: date,
        recorder: TraceRecorder,
        meter: Meter,
        emit: Emit,
        clarify: ClarificationResponder | None,
    ):
        self._o = owner
        self._text = request_text
        self._request_id = request_id
        self._today = today
        self._recorder = recorder
        self._meter = meter
        self._emit = emit
        self._clarify = clarify
        self._decisions: list[Decision] = []
        self._skill: SkillVersion | None = None
        self._params: tuple[FilledParam, ...] = ()
        self._execution: ExecResult | None = None

    def execute(self, parsed: Mapping[str, str], facts: Sequence[str]) -> FastPathReport:
        skills = self._o._library.active_skills()
        selected = self._select(skills, parsed, facts)
        if isinstance(selected, FastPathReport):
            return selected
        skill = self._skill = selected

        fill = self._fill(skill, self._text)
        clarified: str | None = None
        if fill.missing:
            clarified = self._clarify_missing(skill, fill.missing)
            if clarified is not None:
                fill = self._fill(skill, clarified)  # 只重新填参数，技能不变
        if fill.missing:
            usage = self._o._record_use(skill.name, "param_failed")
            prefix = "反问之后仍缺少必填参数" if clarified is not None else "缺少必填参数"
            return self._fallback("param_missing", f"{prefix}：" + "、".join(fill.missing), usage)
        if fill.errors:
            usage = self._o._record_use(skill.name, "param_failed")
            return self._fallback("param_invalid", "；".join(fill.errors), usage)

        # 暂存模式（ADR-0004）：有副作用的工具只进暂存清单，D4 通过后才提交。
        # 宿主同时注册模型子调用工具（DESIGN 8.4）：脚本里的 sdk.llm() 走同一条 call 消息，
        # 计量留在主进程，计入本请求的单次成本。
        host = ToolHost(
            self._o._scenarios.tools(),
            meter=self._meter,
            clock=self._o._clock,
            staging=True,
            llm=self._o._llm,
            llm_model=self._o._script_model,
            on_llm_call=self._recorder.llm_call,
        )
        self._emit(
            "script_started",
            {"skill": skill.name, "version": skill.version, "params": fill.values},
        )
        result = self._execution = self._o._executor.run(
            skill.script, fill.values, _TracedTools(host, self._recorder)
        )
        self._emit(
            "script_finished",
            {
                "skill": skill.name,
                "version": skill.version,
                "ok": result.ok,
                "latency_ms": result.latency_ms,
                "tool_calls": result.tool_calls,
                "summary": result.summary,
                "error": (
                    None
                    if result.error is None
                    else {"kind": result.error.kind, "message": result.error.message}
                ),
            },
        )
        staged = host.staged_effects
        if result.error is not None:
            self._discard(host, "exec_error")
            usage = self._o._record_use(skill.name, "exec_error")
            detail = f"技能脚本执行失败（{result.error.kind}）：{result.error.describe()}"
            return self._fallback("exec_error", detail[:2000], usage)

        if staged:
            self._emit(
                "effects_staged",
                {
                    "skill": skill.name,
                    "version": skill.version,
                    "effects": [effect.to_dict() for effect in staged],
                },
            )
        verify = self._verify(skill, clarified or self._text, result.summary or "", staged)
        if verify is not None:
            self._discard(host, "verify_failed")
            usage = self._o._record_use(skill.name, "verify_failed")
            return self._fallback("verify_failed", verify, usage)

        if staged:
            committed = host.commit()
            self._emit(
                "effects_committed",
                {
                    "skill": skill.name,
                    "version": skill.version,
                    "effects": [effect.to_dict() for effect in staged],
                    "ok": all(item.ok for item in committed),
                },
            )
        usage = self._o._record_use(skill.name, "succeeded")
        assert result.output is not None
        answer = result.output.get("answer")
        outcome = Outcome(
            answer=answer if isinstance(answer, str) else result.summary,
            artifacts=host.artifacts,
        )
        return self._report(hit=True, outcome=outcome, usage=usage)

    def _fill(self, skill: SkillVersion, request_text: str) -> ParamFill:
        """跑一次参数填充（规则 → D3 → 生成模型 → schema 校验）。"""
        fill = self._o._filler.fill(
            skill,
            request_text,
            today=self._today,
            request_id=self._request_id,
            recorder=self._recorder,
            meter=self._meter,
            emit=self._emit,
        )
        self._decisions += fill.decisions
        self._params = fill.params
        return fill

    def _clarify_missing(self, skill: SkillVersion, missing: Sequence[str]) -> str | None:
        """缺必填参数时反问一次（默认）；配置为 fallback 或没有回答方时返回 None。"""
        if self._o._on_missing_param != "ask_user" or self._clarify is None:
            return None
        properties = skill.params_schema.get("properties") or {}
        question = clarification_question(missing, properties)
        self._emit(
            "clarification_asked",
            {
                "source": "fast_path",
                "question": question,
                "skill": skill.name,
                "params": list(missing),
            },
        )
        try:
            answer = self._clarify.answer(question)
        except ClarificationError:
            return None
        superfluous = is_superfluous(answer, self._text)
        self._meter.record_clarification(superfluous=superfluous)
        self._emit(
            "clarification_answered",
            {
                "source": "fast_path",
                "question": question,
                "answer": answer,
                "superfluous": superfluous,
            },
        )
        return append_clarification(self._text, answer)

    def _discard(self, host: ToolHost, reason: FallbackReason) -> None:
        """丢弃暂存清单（执行异常或 D4 不通过），外部状态保持不变。"""
        dropped = host.discard()
        if dropped:
            self._emit(
                "effects_discarded",
                {
                    "reason": reason,
                    "skill": self._skill.name if self._skill else None,
                    "effects": [effect.to_dict() for effect in dropped],
                },
            )

    def _select(
        self, skills: list[SkillVersion], parsed: Mapping[str, str], facts: Sequence[str]
    ) -> SkillVersion | FastPathReport:
        """D1 + D2：选出技能，或给出回退 / 不接手的结论。"""
        points = self._o._decisions.points
        if points["D1"].mode == "off":
            # off 不提问：没有 D1 就无法选技能，D2 问了也没用
            return self._report(hit=False, detail="D1 为 off，快通道不判定也不接手")
        context = {"request": self._text, "parsed": dict(parsed) or None, "facts": list(facts)}
        state = merge_states(
            assemble_state(points["D1"], context), assemble_state(points["D2"], context)
        )
        try:
            decisions = self._o._decisions.ask(
                state,
                [match_question(skills), *precondition_questions(skills)],
                request_id=self._request_id,
                trace_id=self._recorder.trace.trace_id,
                meter=self._meter,
                emit=self._emit,
            )
        except DecisionError as exc:
            return self._fallback("low_confidence", f"决策后端不可用：{exc}")
        self._decisions += decisions
        by_id = {decision.question.id: decision for decision in decisions}
        match = by_id.get("D1")
        if match is None or not match.governs:
            return self._report(hit=False, detail="D1 不是 active，快通道不接手")

        picked = match.answer.picked
        if picked == NO_MATCH:
            return self._fallback(
                "no_match", f"D1 选中以上都不匹配（{match.answer.winner_prob:.2f}）"
            )
        skill = next((s for s in skills if s.name == picked), None)
        if skill is None or not match.passed:
            return self._fallback(
                "low_confidence",
                f"D1 胜出项 {picked} 的把握 {match.answer.winner_prob:.2f} "
                f"低于阈值 {match.point.threshold:.2f}",
            )
        self._skill = skill

        failed = [
            decision
            for i in range(len(skill.preconditions))
            if (decision := by_id.get(precondition_id(skill.name, i))) is not None
            and decision.governs
            and not decision.passed
        ]
        if failed:
            listed = "；".join(
                f"{d.question.text}（yes {d.answer.winner_prob:.2f} < {d.point.threshold:.2f}）"
                for d in failed
            )
            return self._fallback("precondition_failed", f"前置条件不满足：{listed}")
        return skill

    def _verify(
        self,
        skill: SkillVersion,
        request_text: str,
        summary: str,
        staged: Sequence[StagedEffect] = (),
    ) -> str | None:
        """D4：状态里带上暂存清单，Jev 判断"按这个方案执行是否满足请求"。

        反问过时请求带上回答：只看原文时，结果里出现原文没有的取值（如反问补上的部门），
        Jev 会判为不满足请求。
        """
        point = self._o._decisions.points["D4"]
        context = {
            "request": request_text,
            "skill": skill.name,
            "summary": summary,
            "staged_effects": [effect.summary for effect in staged] or None,
        }
        try:
            decisions = self._o._decisions.ask(
                assemble_state(point, context),
                [verify_question()],
                request_id=self._request_id,
                trace_id=self._recorder.trace.trace_id,
                meter=self._meter,
                emit=self._emit,
            )
        except DecisionError as exc:
            return f"决策后端不可用，无法确认结果：{exc}"
        self._decisions += decisions
        for decision in decisions:
            if decision.governs and not decision.passed:
                return (
                    f"D4 结果确认 yes {decision.answer.winner_prob:.2f} "
                    f"低于阈值 {decision.point.threshold:.2f}"
                )
        return None

    def _fallback(
        self, reason: FallbackReason, detail: str, usage: UsageRecord | None = None
    ) -> FastPathReport:
        report = self._report(hit=False, reason=reason, detail=detail, usage=usage)
        self._emit(
            "fallback",
            {
                "reason": reason,
                "detail": detail,
                "skill": report.skill,
                "skill_status": usage.status if usage else None,
                "skill_disabled": usage.disabled_now if usage else False,
            },
        )
        return report

    def _report(
        self,
        *,
        hit: bool,
        reason: FallbackReason | None = None,
        detail: str | None = None,
        outcome: Outcome | None = None,
        usage: UsageRecord | None = None,
    ) -> FastPathReport:
        return FastPathReport(
            trace_id=self._recorder.trace.trace_id,
            hit=hit,
            fallback_reason=reason,
            detail=detail,
            skill=self._skill.name if self._skill else None,
            skill_version=self._skill.version if self._skill else None,
            decisions=tuple(self._decisions),
            params=self._params,
            execution=self._execution,
            outcome=outcome,
            usage=usage,
        )


class _TracedTools:
    """把技能脚本的工具调用写进快通道的轨迹，再交给宿主执行。"""

    def __init__(self, host: ToolHost, recorder: TraceRecorder):
        self._host = host
        self._recorder = recorder

    def call(self, name: str, args: Mapping[str, Any]) -> ToolResult:
        self._recorder.tool_call(name, dict(args))
        result = self._host.call(name, args)
        self._recorder.tool_result(name, result.ok, result.content())
        return result
