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
from habit_agent.events import EventType
from habit_agent.executor.runner import ExecErrorKind
from habit_agent.fast_path.fast_path import FallbackReason
from habit_agent.fast_path.params import FillSource
from habit_agent.forge.forge import ForgeOperation, ForgeOutcome, ForgeStage
from habit_agent.library.evolution import UpgradeOperation
from habit_agent.library.skill import SkillStatus
from habit_agent.library.store import UseOutcome
from habit_agent.settings import REPO_ROOT

GENERATED_TS_PATH = REPO_ROOT / "frontend" / "src" / "lib" / "events.generated.ts"

BusyActivity = Literal["request", "forge"]
ClarificationSource = Literal["fast_path", "slow_path"]
DiscardReason = Literal["exec_error", "verify_failed"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _RequestScoped(_Model):
    request_id: str


# ---------------------------------------------------------------- 共用结构


class TokenUsageData(_Model):
    input_tokens: int
    output_tokens: int
    cached_tokens: int


class CostData(_Model):
    """单次成本（`PerRequestCost.to_dict()`）。"""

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


class MetricsUpdatedData(_RequestScoped):
    """请求结束：路径、回退原因和单次成本。技能工坊在它之后才开始。"""

    path: RequestPath
    fallback_reason: FallbackReason | None
    cost: CostData
    skill_usage: SkillUsageData | None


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


EVENT_SCHEMAS: dict[EventType, type[_Model]] = {
    "request_received": RequestReceivedData,
    "llm_step": LlmStepData,
    "tool_step": ToolStepData,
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
