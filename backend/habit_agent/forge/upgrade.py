"""技能工坊的升级：修复失败的技能、把新轨迹合并进已有技能（DESIGN 9.3，CONTEXT：修复）。

两种来源走同一个流程：forge 模型读当前技能的全部文件、回归用例、失败上下文（修复时）
和新的成功轨迹，给出最小改动的新版本 → 校验草稿 → AST 白名单检查 → 回归验证。回归验证
在沙箱里重放旧版本的全部回归用例和新轨迹的用例，每一条都要通过检查器。没通过就带着错误
重试，最多 `max_retries` 次；仍不通过时当前版本保持不变（棘轮），只在 CHANGELOG 和版本
时间线里记录。

参数定义变了时，模型用 `regression_params` 给出旧用例在新参数定义下的参数值。用例的
真实参数（检查器判卷用）不变，所以换了参数写法的旧用例仍然要算出同样的结果。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any, Literal

from habit_agent.decision import WallClock
from habit_agent.executor import check_script
from habit_agent.forge.draft import (
    SkillDraft,
    load_json_object,
    non_empty_str,
    params_errors,
    parse_draft,
)
from habit_agent.forge.prompts import (
    final_content,
    render_upgrade_request,
    retry_message,
    upgrade_system_prompt,
)
from habit_agent.library import (
    NO_PITFALLS,
    Commit,
    RegressionCase,
    SkillContent,
    SkillLibrary,
    SkillVersion,
    UpgradeOperation,
)
from habit_agent.llm import ChatMessage, LLMClient, LLMError, ModelConfig
from habit_agent.metering import Meter
from habit_agent.scenarios import ScenarioSet
from habit_agent.trace import Trace

if TYPE_CHECKING:
    # 快通道的参数填充复用 forge.draft，运行时导入会形成循环
    from habit_agent.fast_path import FastPathReport

Replay = Callable[[str, RegressionCase, Meter], tuple[list[str], dict[str, Any]]]
"""重放一条回归用例：返回 (没通过的原因, 附加信息)。"""
Step = Callable[..., None]
"""step(attempt, stage, errors, **extra)：发出一条 forge_step 事件。"""

RepairableReason = Literal["exec_error", "verify_failed"]
REPAIRABLE: tuple[RepairableReason, ...] = ("exec_error", "verify_failed")
"""这两种回退说明技能脚本本身有缺陷；其余回退原因发生在执行之前，不触发修复。"""

_TITLES = {"repair": "修复", "merge": "合并"}


@dataclass(frozen=True)
class SkillFailure:
    """快通道里技能失败的上下文，修复时交给 forge 模型。"""

    reason: RepairableReason
    detail: str
    version: int
    params: dict[str, Any]
    summary: str | None = None
    """技能脚本返回的摘要（verify_failed 时有）。"""

    @classmethod
    def from_fast_path(cls, report: FastPathReport) -> SkillFailure | None:
        """快通道以 exec_error / verify_failed 回退时的失败上下文，否则为 None。"""
        reason = report.fallback_reason
        if report.skill_version is None or reason not in REPAIRABLE:
            return None
        execution = report.execution
        return cls(
            reason=reason,
            detail=report.detail or "",
            version=report.skill_version,
            params={param.name: param.value for param in report.params},
            summary=execution.summary if execution is not None else None,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "reason": self.reason,
            "detail": self.detail,
            "version": f"v{self.version}",
            "params": self.params,
            "summary": self.summary,
        }


@dataclass(frozen=True)
class UpgradeDraft:
    draft: SkillDraft
    change_summary: str
    pitfall: str
    regression_params: list[dict[str, Any]] | None


@dataclass(frozen=True)
class UpgradeResult:
    previous: SkillVersion
    skill: SkillVersion | None
    """成为当前版本的新版本；棘轮拦下时为 None。"""
    commit: Commit
    attempt_errors: list[list[str]]
    """每次尝试没通过的原因；最后一项为空表示升级成功。"""
    cases: int = 0
    """新版本的回归用例条数（升级成功时）。"""
    change_summary: str | None = None
    pitfall: str | None = None


def parse_upgrade(
    content: str | None, *, operation: UpgradeOperation, old_cases: int
) -> tuple[UpgradeDraft | None, list[str]]:
    draft, errors = parse_draft(content)
    data, _ = load_json_object(content or "")
    if data is None:
        return None, errors
    summary = data.get("change_summary")
    if not non_empty_str(summary):
        errors.append("change_summary 必须是非空字符串（中文，一句话说明改了什么）")
    pitfall = data.get("pitfall", "")
    if not isinstance(pitfall, str):
        errors.append("pitfall 必须是字符串")
    elif operation == "repair" and not pitfall.strip():
        errors.append("修复时 pitfall 必须写明失败的原因")
    migrated = data.get("regression_params")
    if migrated is not None and (
        not isinstance(migrated, list)
        or len(migrated) != old_cases
        or not all(isinstance(item, dict) for item in migrated)
    ):
        errors.append(
            f"regression_params 必须是 {old_cases} 个参数对象组成的列表，与旧回归用例一一对应"
        )
    if errors or draft is None:
        return None, errors
    assert isinstance(summary, str) and isinstance(pitfall, str)
    return UpgradeDraft(draft, summary.strip(), pitfall.strip(), migrated), []


class SkillUpgrader:
    def __init__(
        self,
        *,
        llm: LLMClient,
        model: ModelConfig,
        library: SkillLibrary,
        scenarios: ScenarioSet,
        read_blob: Callable[[str], str],
        replay: Replay,
        max_retries: int,
        now: WallClock,
    ):
        self._llm = llm
        self._model = model
        self._library = library
        self._scenarios = scenarios
        self._read_blob = read_blob
        self._replay = replay
        self._max_retries = max_retries
        self._now = now

    def run(
        self,
        *,
        operation: UpgradeOperation,
        skill_name: str,
        failure: SkillFailure | None,
        request_text: str,
        scenario_id: str,
        truth: Mapping[str, Any],
        trace: Trace,
        facts: Sequence[str],
        meter: Meter,
        step: Step,
    ) -> UpgradeResult:
        current = self._library.get(skill_name)
        messages = [
            ChatMessage(role="system", content=upgrade_system_prompt()),
            ChatMessage(
                role="user",
                content=render_upgrade_request(
                    operation=operation,
                    skill=current,
                    failure=failure.to_dict() if failure else None,
                    request_text=request_text,
                    trace=trace,
                    tools=self._scenarios.tools(),
                    read_blob=self._read_blob,
                    facts=facts,
                ),
            ),
        ]
        new_case = RegressionCase(
            params={},
            scenario=scenario_id,
            truth=dict(truth),
            expected=final_content(trace),
            source_trace=trace.trace_id,
        )
        attempt_errors: list[list[str]] = []

        for attempt in range(1, self._max_retries + 2):
            try:
                response = self._llm.complete(messages, model=self._model)
            except LLMError as exc:
                errors = [f"调用技能工坊模型失败：{exc}"]
                step(attempt, "generate", errors)
                attempt_errors.append(errors)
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
            parsed, errors = parse_upgrade(
                response.content, operation=operation, old_cases=len(current.cases)
            )
            step(attempt, "validate", errors)
            if parsed is not None:
                cases = _regression_cases(current, parsed, new_case)
                errors = self._verify(parsed.draft, cases, meter, partial(step, attempt))
                if not errors:
                    attempt_errors.append([])
                    skill, commit = self._upgrade(
                        operation, current, parsed, cases, failure, trace.trace_id, attempt
                    )
                    return UpgradeResult(
                        previous=current,
                        skill=skill,
                        commit=commit,
                        attempt_errors=attempt_errors,
                        cases=len(cases),
                        change_summary=parsed.change_summary,
                        pitfall=parsed.pitfall or None,
                    )
            attempt_errors.append(errors)
            messages += [
                response.as_message(),
                ChatMessage(role="user", content=retry_message(errors)),
            ]

        commit = self._library.reject_upgrade(
            current.name,
            operation=operation,
            source_trace=trace.trace_id,
            errors=attempt_errors[-1],
            at=self._now().isoformat(),
        )
        return UpgradeResult(
            previous=current, skill=None, commit=commit, attempt_errors=attempt_errors
        )

    def _verify(
        self, draft: SkillDraft, cases: Sequence[RegressionCase], meter: Meter, step: Step
    ) -> list[str]:
        violations = check_script(draft.script)
        step("ast_check", violations)
        if violations:
            return ["技能脚本没有通过 AST 白名单检查：", *violations]
        errors: list[str] = []
        results: list[dict[str, Any]] = []
        for index, case in enumerate(cases, start=1):
            problems = params_errors(draft.params_schema, case.params)
            if problems:
                case_errors = [f"参数不满足新的 params_schema：{problem}" for problem in problems]
            else:
                case_errors, _ = self._replay(draft.script, case, meter)
            results.append({"source_trace": case.source_trace, "ok": not case_errors})
            errors += [f"回归用例 {index}（来源 {case.source_trace}）：{e}" for e in case_errors]
        passed = sum(1 for item in results if item["ok"])
        step("regression", errors, cases=results, passed=passed, total=len(cases))
        return errors

    def _upgrade(
        self,
        operation: UpgradeOperation,
        current: SkillVersion,
        parsed: UpgradeDraft,
        cases: Sequence[RegressionCase],
        failure: SkillFailure | None,
        trace_id: str,
        attempt: int,
    ) -> tuple[SkillVersion, Commit]:
        draft = parsed.draft
        version = current.version + 1
        content = SkillContent(
            name=current.name,
            description=draft.description,
            when_to_use=draft.when_to_use,
            not_for=draft.not_for,
            preconditions=draft.preconditions,
            params_schema=draft.params_schema,
            script=draft.script,
            cases=tuple(cases),
            pitfalls=_pitfalls(current, version, operation, trace_id, parsed.pitfall),
        )
        notes = []
        if failure is not None:
            notes.append(f"失败：v{failure.version} {failure.reason}：{failure.detail[:200]}")
        if parsed.pitfall:
            notes.append(f"已知坑：{parsed.pitfall}")
        old = len(current.cases)
        notes.append(
            f"验证：第 {attempt} 次生成通过 AST 检查与回归验证（{old} 条旧用例"
            + ("" if len(cases) == old else " + 1 条新轨迹用例")
            + "，检查器全部 pass）"
        )
        return self._library.upgrade(
            current.name,
            content,
            operation=operation,
            source_trace=trace_id,
            summary=parsed.change_summary,
            notes=notes,
            at=self._now().isoformat(),
        )


def _regression_cases(
    current: SkillVersion, parsed: UpgradeDraft, new_case: RegressionCase
) -> list[RegressionCase]:
    """旧用例（参数按需换成新参数定义下的写法）+ 新轨迹的用例。

    新请求的真实参数与某条旧用例相同时不重复添加。
    """
    migrated = parsed.regression_params
    old = [
        case if migrated is None else _with_params(case, migrated[index])
        for index, case in enumerate(current.cases)
    ]
    if any(c.scenario == new_case.scenario and c.truth == new_case.truth for c in old):
        return old
    return [*old, _with_params(new_case, parsed.draft.case_params)]


def _with_params(case: RegressionCase, params: Mapping[str, Any]) -> RegressionCase:
    return RegressionCase(
        params=dict(params),
        scenario=case.scenario,
        truth=case.truth,
        expected=case.expected,
        source_trace=case.source_trace,
    )


def _pitfalls(
    current: SkillVersion, version: int, operation: UpgradeOperation, trace_id: str, pitfall: str
) -> str:
    existing = current.pitfalls.strip()
    lines = [] if existing in ("", NO_PITFALLS) else [existing]
    if pitfall:
        lines.append(f"- v{version}（{_TITLES[operation]}，来源 {trace_id}）：{pitfall}")
    return "\n".join(lines) or NO_PITFALLS
