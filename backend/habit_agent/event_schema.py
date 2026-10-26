"""共享事件定义：`events.EventType` 中每种事件的载荷结构（前后端唯一的一份）。

后端只在测试里按这里的模型校验真实发出的事件，前端的 TypeScript 类型由
`render_typescript()` 生成到 `frontend/src/lib/events.generated.ts`（`make gen-events`），
不手写第二份。新增事件类型或字段时，先改这里，再重新生成。

SSE 上每条事件的外层是 `EventEnvelope`：`seq` 是演示服务事件流里的序号，`ts` 是服务
收到事件的时间（UTC），`data` 是下面对应类型的载荷。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Literal, get_args

from pydantic import BaseModel, ConfigDict
from pydantic.json_schema import models_json_schema

from habit_agent.agent import RequestPath
from habit_agent.decision.points import DecisionMode
from habit_agent.decision.types import Primitive
from habit_agent.evals.runner import CasePath, Lane
from habit_agent.events import EventType
from habit_agent.executor.runner import ExecErrorKind
from habit_agent.fast_path.fast_path import FallbackReason
from habit_agent.fast_path.params import FillSource
from habit_agent.forge.forge import ForgeOperation, ForgeOutcome, ForgeStage
from habit_agent.library.evolution import UpgradeOperation
from habit_agent.library.skill import SkillStatus
from habit_agent.library.store import UseOutcome
from habit_agent.scenarios.base import CaseKind, Verdict
from habit_agent.settings import REPO_ROOT

GENERATED_TS_PATH = REPO_ROOT / "frontend" / "src" / "lib" / "events.generated.ts"

BusyActivity = Literal["request", "forge"]
ClarificationSource = Literal["fast_path", "slow_path"]
DiscardReason = Literal["exec_error", "verify_failed"]
EvalEndStatus = Literal["finished", "failed"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _RequestScoped(_Model):
    request_id: str


# ---------------------------------------------------------------- 共用结构


class TokenUsageData(_Model):
    input_tokens: int
    output_tokens: int
    cached_tokens: int


class CostCnyData(_Model):
    """按单价表估算的费用（元）：大模型、Jev 与合计。DeepSeek 不返回金额，这里是按 token 估算的。"""

    llm: float
    jev: float
    total: float


class CostData(_Model):
    """一次计量（`PerRequestCost.to_dict()`）加估算费用 `cny`。请求的单次成本按慢通道模型计价，
    技能工坊（`forge_finished`）按 forge 模型计价，与评测报告同一个计价函数。"""

    llm_calls: int
    llm_tokens: TokenUsageData
    llm_ms: int
    tool_calls: int
    tool_ms: int
    total_ms: int
    jev_calls: int
    jev_input_tokens: int
    jev_ms: int
    clarifications: int
    superfluous_clarifications: int
    wait_ms: int
    """反问时等用户回答的时长，不计入 `total_ms`（技能工坊不等用户，恒为 0）。"""
    cny: CostCnyData


class SkillStatsData(_Model):
    matched: int
    succeeded: int
    exec_error: int
    verify_failed: int
    last_used: str | None
    recent: list[UseOutcome]


class SkillUsageData(_Model):
    name: str
    outcome: UseOutcome
    status: SkillStatus
    stats: SkillStatsData
    utility: float
    disabled_now: bool
    commit: str


class ToolCallData(_Model):
    name: str
    args: dict[str, Any]


class ScriptErrorData(_Model):
    kind: ExecErrorKind
    message: str


class StagedEffectData(_Model):
    """暂存清单里的一项（`StagedEffect.to_dict()`）：`summary` 是"打算做什么"的一句话。"""

    tool: str
    args: dict[str, Any]
    summary: str


class ArchivedBlobData(_Model):
    """入口裁剪移出的一段：存档 id 和它在工具输出文本视图里的行号范围。"""

    blob_id: str
    first_line: int
    last_line: int
    lines: int
    chars: int


class RegressionCaseResultData(_Model):
    source_trace: str
    ok: bool


# ---------------------------------------------------------------- 各事件载荷


class RequestReceivedData(_RequestScoped):
    text: str
    scenario: str | None


class LlmStepData(_RequestScoped):
    """慢通道的一轮：模型的一句思考（可能为空）和它要调用的工具。"""

    step: int
    model: str
    content: str | None
    tool_calls: list[ToolCallData]
    input_tokens: int
    output_tokens: int
    cached_tokens: int
    latency_ms: int


class ToolStepData(_RequestScoped):
    step: int
    tool: str
    args: dict[str, Any]
    ok: bool
    error: str | None
    output_preview: str
    output_chars: int
    latency_ms: int


class CheckData(_Model):
    """检查器的判卷结论（`CheckResult`）。"""

    verdict: Verdict
    reasons: list[str]


class ContextPrunedData(_RequestScoped):
    """入口裁剪（D7）处理了一次超过阈值的工具输出：在同一 step 的 tool_step 之前发出，只在
    开关打开时出现；全部保留时 `archived` 为空、`folded_lines` 为 0、`saved_tokens` 为 0。
    `saved_tokens`：这段输出少进上下文的估算 token（`original_tokens - pruned_tokens`，
    按字符估算）；之后每轮模型调用都少带这么多。`asked`：问了 D7 的块数；
    `archived`：移出并存档的段（相邻的块合并）；`folded_lines`：被折叠掉的重复行数；
    `forced_lines`：按报错关键词强制保留的行数。"""

    step: int
    tool: str
    original_chars: int
    pruned_chars: int
    original_tokens: int
    pruned_tokens: int
    saved_tokens: int
    chunks: int
    asked: int
    archived: list[ArchivedBlobData]
    folded_lines: int
    forced_lines: int


class MetricsUpdatedData(_RequestScoped):
    """请求结束：路径、回退原因、单次成本和判卷结论。技能工坊在它之后才开始。
    `check`：请求带了场景和真实参数时检查器的结论，判 pass 才会交给技能工坊；不判卷时为空。"""

    path: RequestPath
    fallback_reason: FallbackReason | None
    cost: CostData
    skill_usage: SkillUsageData | None
    check: CheckData | None


class ForgeStartedData(_RequestScoped):
    """修复时带 `skill`（要修的技能）；归纳时没有。"""

    operation: ForgeOperation
    trace_id: str
    skill: str | None = None


class ForgeStepData(_RequestScoped):
    """`generate` 带模型和 token；`replay` 带耗时、工具调用次数和 summary；
    `regression`（修复 / 合并时重放全部回归用例）带每条用例的结果和 passed / total。
    修复 / 合并时还带 `skill`（升级目标）。"""

    operation: ForgeOperation
    trace_id: str
    skill: str | None = None
    attempt: int
    stage: ForgeStage
    ok: bool
    errors: list[str]
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_tokens: int | None = None
    latency_ms: int | None = None
    tool_calls: int | None = None
    summary: str | None = None
    cases: list[RegressionCaseResultData] | None = None
    passed: int | None = None
    total: int | None = None


class ForgeFinishedData(_RequestScoped):
    """`version`：入库或升级后的版本；`previous_version`：升级前的当前版本（只有修复 / 合并有）。"""

    operation: ForgeOperation
    trace_id: str
    outcome: ForgeOutcome
    skill: str | None
    version: int | None
    previous_version: int | None
    merge_target: str | None
    attempts: int
    cost: CostData


class SkillAdmittedData(_RequestScoped):
    trace_id: str
    name: str
    version: int
    status: SkillStatus
    when_to_use: str
    attempts: int
    commit: str
    needs_review: bool
    review_reason: str | None


class SkillRejectedData(_RequestScoped):
    """归纳没通过：新技能不入库。修复 / 合并没通过：带 `name`、`kept_version`（棘轮保留的
    当前版本）和记录这次失败的技能库提交 `commit`。"""

    trace_id: str
    operation: ForgeOperation
    attempts: int
    errors: list[str]
    name: str | None = None
    kept_version: int | None = None
    commit: str | None = None


class SkillUpgradedData(_RequestScoped):
    """修复 / 合并产出的新版本通过回归验证，成为当前版本。`cases` 是新版本的回归用例数。"""

    trace_id: str
    operation: UpgradeOperation
    name: str
    from_version: int
    version: int
    status: SkillStatus
    attempts: int
    cases: int
    change_summary: str
    pitfall: str | None
    commit: str


class DecisionMadeData(_RequestScoped):
    """一个决策问题的判定。`probs`：choice 为各选项概率，noul 为 {"yes": p}。

    `degraded` 为真表示主决策后端不可用、这次判定由降级后端（大模型模拟打分）给出。
    """

    decision_id: str
    question_id: str
    mode: DecisionMode
    primitive: Primitive
    question: str
    probs: dict[str, float]
    picked: str | None
    score: float | None
    threshold: float
    passed: bool
    backend: str
    model_version: str
    replayed: bool
    degraded: bool
    latency_ms: int


class ParamFilledData(_RequestScoped):
    skill: str
    name: str
    value: Any
    source: FillSource
    prob: float | None


class ScriptStartedData(_RequestScoped):
    skill: str
    version: int
    params: dict[str, Any]


class ScriptFinishedData(_RequestScoped):
    skill: str
    version: int
    ok: bool
    latency_ms: int
    tool_calls: int
    summary: str | None
    error: ScriptErrorData | None


class FallbackData(_RequestScoped):
    reason: FallbackReason
    detail: str
    skill: str | None
    skill_status: SkillStatus | None
    skill_disabled: bool


class ClarificationAskedData(_RequestScoped):
    """反问。快通道的问题由代码拼出，带选中的技能 `skill` 和缺失的参数 `params`；
    慢通道的问题来自模型调用 ask_user，没有这两项。"""

    source: ClarificationSource
    question: str
    skill: str | None = None
    params: list[str] | None = None


class ClarificationAnsweredData(_RequestScoped):
    """反问拿到了回答。`superfluous`：回答的内容请求原文里已经有（多余反问）。"""

    source: ClarificationSource
    question: str
    answer: str
    superfluous: bool


class EffectsStagedData(_RequestScoped):
    """快通道技能脚本执行完，有副作用的工具调用都进了暂存清单，等 D4 判定。"""

    skill: str
    version: int
    effects: list[StagedEffectData]


class EffectsCommittedData(_RequestScoped):
    """D4 通过，按暂存清单真正执行。`ok`：每一项都执行成功。"""

    skill: str
    version: int
    effects: list[StagedEffectData]
    ok: bool


class EffectsDiscardedData(_RequestScoped):
    """执行异常或 D4 不通过，暂存清单被丢弃，外部状态没有改动。"""

    reason: DiscardReason
    skill: str | None
    effects: list[StagedEffectData]


class BusyChangedData(_Model):
    """演示服务的忙碌状态。`activity`：request 处理请求中，forge 技能工坊工作中。
    开始忙碌时还不知道 request_id，所以可以为空；`error` 是请求异常结束时的说明。"""

    busy: bool
    activity: BusyActivity | None
    request_id: str | None
    error: str | None


class EnvChangedData(_Model):
    """演示服务执行了一个环境变化操作（剧本步骤或界面操作）。`changed`：这次是否真的改动了
    环境（之前已经执行过时为 false）。"""

    scenario: str
    change_id: str
    title: str
    description: str
    changed: bool


class DemoResetData(_Model):
    """演示环境被重置：新的空技能库、初始 mock 数据，剧本回到第一步。界面从空状态重新开始。
    `archived_to`：旧环境归档到的目录（没有旧环境时为空）。"""

    archived_to: str | None


# ---------------------------------------------------------------- 后台评测（回合 6）


class EvalEnvChangeData(_Model):
    """评测集里的一次环境变化：在第 `before` 条用例之前执行（两组同一位置）。"""

    before: int
    scenario: str
    change_id: str
    title: str


class EvalStartedData(_Model):
    """后台评测开始：快通道组和基线组各自从空技能库开始，同时处理同一份评测集。
    `limit`：只取评测集前几条时的条数。"""

    run_id: str
    eval_set: str
    total: int
    lanes: list[Lane]
    kinds: dict[str, int]
    env_changes: list[EvalEnvChangeData]
    limit: int | None


class EvalCaseCostData(_Model):
    """一条用例的单次成本（DESIGN 16，不含技能工坊）：大模型 token = 输入 + 输出，缓存命中
    部分单列；Jev 按输入 token 单列；`cny` 是按单价表估算的费用（元）。"""

    llm_tokens: int
    llm_cached_tokens: int
    jev_input_tokens: int
    ms: int
    cny: float


class EvalForgeData(_Model):
    """技能工坊在这条用例之后做的工作，成本记在学习账上，不计入单次成本（请求账）。"""

    operation: ForgeOperation
    outcome: ForgeOutcome
    skill: str | None
    version: int | None
    llm_tokens: int
    jev_input_tokens: int
    ms: int
    cny: float
    """学习费用（元），按 forge 模型计价。"""


class EvalTotalsData(_Model):
    """一组的累计合计（DESIGN 16 的总账 = 请求账 + 学习账）。
    `cny`（元）/ `llm_tokens` / `ms` 与 report.json 逐条明细的 `cumulative` 同口径（含学习）；
    `learning_*` 是学习账（技能工坊）；请求账 = 合计 − 学习账。
    `jev_input_tokens` 是请求内与学习的 Jev 输入 token 之和。"""

    cny: float
    llm_tokens: int
    ms: int
    jev_input_tokens: int
    learning_cny: float
    learning_llm_tokens: int
    learning_ms: int


class EvalLaneSummaryData(_Model):
    """一组到目前为止的汇总指标，口径同 report.json 的 summary（定义见报告的 definitions）。
    分母为 0 时比率为空。`mean_*` 是单次成本的平均值（`mean_cny` 单位元）。"""

    cases: int
    checked: int
    passed: int
    success_rate: float | None
    same_kind: int
    same_kind_hits: int
    hit_rate: float | None
    hit_rate_after_cold_start: float | None
    fast_hits: int
    mismatches: int
    mismatch_rate: float | None
    fallbacks: int
    fallback_rate: float | None
    traps: int
    traps_rejected: int
    trap_rejection_rate: float | None
    mean_llm_tokens: float | None
    mean_ms: float | None
    mean_cny: float | None
    forge_runs: int


class EvalProgressData(_Model):
    """后台评测的一条用例处理完（每组每条推一次）。`done` / `total`：这一组已完成的条数 /
    总条数；`index` 是用例在评测集里的序号（两组按它配对）；`verdict` 为空表示不判卷
    （陷阱、前置不满足）；`cumulative` 是到这一条为止这一组的累计总账。"""

    run_id: str
    lane: Lane
    done: int
    total: int
    index: int
    case_id: str
    scenario: str
    kind: CaseKind
    request: str
    path: CasePath
    fallback_reason: FallbackReason | None
    verdict: Verdict | None
    reasons: list[str]
    skill: str | None
    skill_version: int | None
    error: str | None
    env_changes_before: list[str]
    cost: EvalCaseCostData
    forge: EvalForgeData | None
    cumulative: EvalTotalsData
    summary: EvalLaneSummaryData


class EvalTargetData(_Model):
    """DESIGN 2.3 的一项验收目标与实际值。`met` 为空表示无法判定（分母为 0 等）。"""

    metric: str
    title: str
    target: str
    actual: float | None
    baseline: float | None
    met: bool | None


class EvalAxesData(_Model):
    """按三个口径分别给出的学习投入回收点（用例序号，未收回为空）：费用（元）、大模型 token、
    耗时。"""

    cny: int | None
    llm_tokens: int | None
    ms: int | None


class EvalStaysBelowData(_Model):
    """收回学习投入之后是否一直保持收回（未收回为空）。"""

    cny: bool | None
    llm_tokens: bool | None
    ms: bool | None


class EvalLaneReportData(_Model):
    lane: Lane
    summary: EvalLaneSummaryData
    total: EvalTotalsData


class EvalSummaryData(_Model):
    """评测报告摘要（report.json 第 1 遍）：两组的汇总与合计、学习投入回收点、命中比值和目标对照。
    只跑了一组时 `break_even` / `stays_below` 为空。"""

    lanes: list[EvalLaneReportData]
    break_even: EvalAxesData | None
    stays_below: EvalStaysBelowData | None
    hit_latency_ratio: float | None
    hit_token_ratio: float | None
    hit_token_ratio_with_jev: float | None
    targets: list[EvalTargetData]


class EvalFinishedData(_Model):
    """后台评测结束。`failed` 时 `error` 是原因，`summary` 按已完成的用例计算（可能为空）。"""

    run_id: str
    status: EvalEndStatus
    error: str | None
    summary: EvalSummaryData | None


EVENT_SCHEMAS: dict[EventType, type[_Model]] = {
    "request_received": RequestReceivedData,
    "llm_step": LlmStepData,
    "tool_step": ToolStepData,
    "context_pruned": ContextPrunedData,
    "metrics_updated": MetricsUpdatedData,
    "forge_started": ForgeStartedData,
    "forge_step": ForgeStepData,
    "forge_finished": ForgeFinishedData,
    "skill_admitted": SkillAdmittedData,
    "skill_rejected": SkillRejectedData,
    "skill_upgraded": SkillUpgradedData,
    "decision_made": DecisionMadeData,
    "param_filled": ParamFilledData,
    "script_started": ScriptStartedData,
    "script_finished": ScriptFinishedData,
    "fallback": FallbackData,
    "clarification_asked": ClarificationAskedData,
    "clarification_answered": ClarificationAnsweredData,
    "effects_staged": EffectsStagedData,
    "effects_committed": EffectsCommittedData,
    "effects_discarded": EffectsDiscardedData,
    "busy_changed": BusyChangedData,
    "env_changed": EnvChangedData,
    "demo_reset": DemoResetData,
    "eval_started": EvalStartedData,
    "eval_progress": EvalProgressData,
    "eval_finished": EvalFinishedData,
}


class EventEnvelope(_Model):
    seq: int
    ts: str
    type: EventType
    data: dict[str, Any]


def validate_event(type_: EventType, data: dict[str, Any]) -> _Model:
    return EVENT_SCHEMAS[type_].model_validate(data, strict=True)


# ---------------------------------------------------------------- TypeScript 生成


def render_typescript() -> str:
    """从载荷模型的 JSON Schema 生成 TypeScript 类型。"""
    models = list(EVENT_SCHEMAS.values())
    _, top = models_json_schema(
        [(model, "validation") for model in models], ref_template="#/$defs/{model}"
    )
    defs: dict[str, Any] = top.get("$defs", {})
    event_types = list(get_args(EventType))

    lines = [
        "// 由 backend/habit_agent/event_schema.py 生成，请勿手改。",
        "// 重新生成：在仓库根目录运行 make gen-events",
        "/* eslint-disable */",
        "",
        "export const EVENT_TYPES = [",
        *[f"  {json.dumps(name)}," for name in event_types],
        "] as const",
        "",
        "export type EventType = (typeof EVENT_TYPES)[number]",
        "",
    ]
    for name in sorted(defs):
        lines += _render_def(name, defs[name])
    lines += [
        "export type EventDataMap = {",
        *[f"  {name}: {EVENT_SCHEMAS[name].__name__}" for name in event_types],
        "}",
        "",
        "export type HabitEvent = {",
        "  [K in EventType]: { seq: number; ts: string; type: K; data: EventDataMap[K] }",
        "}[EventType]",
        "",
    ]
    return "\n".join(lines)


def _render_def(name: str, schema: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    if schema.get("description"):
        lines.append(f"/** {_doc(schema['description'])} */")
    if schema.get("type") != "object" or "properties" not in schema:
        return [*lines, f"export type {name} = {_ts(schema)}", ""]
    required = set(schema.get("required", []))
    lines.append(f"export interface {name} {{")
    for prop, spec in schema["properties"].items():
        optional = "" if prop in required else "?"
        lines.append(f"  {prop}{optional}: {_ts(spec)}")
    return [*lines, "}", ""]


def _ts(schema: dict[str, Any]) -> str:
    if "$ref" in schema:
        return schema["$ref"].rsplit("/", 1)[1]
    if "anyOf" in schema:
        return " | ".join(_ts(option) for option in schema["anyOf"])
    if "const" in schema:
        return json.dumps(schema["const"], ensure_ascii=False)
    if "enum" in schema:
        return " | ".join(json.dumps(value, ensure_ascii=False) for value in schema["enum"])
    kind = schema.get("type")
    if kind == "string":
        return "string"
    if kind in ("integer", "number"):
        return "number"
    if kind == "boolean":
        return "boolean"
    if kind == "null":
        return "null"
    if kind == "array":
        item = _ts(schema.get("items", {}))
        return f"({item})[]" if " | " in item else f"{item}[]"
    if kind == "object":
        values = schema.get("additionalProperties")
        value = _ts(values) if isinstance(values, dict) else "unknown"
        return f"Record<string, {value}>"
    return "unknown"


def _doc(text: str) -> str:
    return " ".join(text.split()).replace("*/", "* /")


def main() -> None:
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else GENERATED_TS_PATH
    target.write_text(render_typescript(), encoding="utf-8")
    print(f"已生成 {target}")
