// 由 backend/habit_agent/event_schema.py 生成，请勿手改。
// 重新生成：在仓库根目录运行 make gen-events
/* eslint-disable */

export const EVENT_TYPES = [
  "request_received",
  "llm_step",
  "tool_step",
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
] as const

export type EventType = (typeof EVENT_TYPES)[number]

/** 演示服务的忙碌状态。`activity`：request 处理请求中，forge 技能工坊工作中。 开始忙碌时还不知道 request_id，所以可以为空；`error` 是请求异常结束时的说明。 */
export interface BusyChangedData {
  busy: boolean
  activity: "request" | "forge" | null
  request_id: string | null
  error: string | null
}

/** 反问拿到了回答。`superfluous`：回答的内容请求原文里已经有（多余反问）。 */
export interface ClarificationAnsweredData {
  request_id: string
  source: "fast_path" | "slow_path"
  question: string
  answer: string
  superfluous: boolean
}

/** 反问。快通道的问题由代码拼出，带选中的技能 `skill` 和缺失的参数 `params`； 慢通道的问题来自模型调用 ask_user，没有这两项。 */
export interface ClarificationAskedData {
  request_id: string
  source: "fast_path" | "slow_path"
  question: string
  skill?: string | null
  params?: string[] | null
}

/** 单次成本（`PerRequestCost.to_dict()`）。 */
export interface CostData {
  llm_calls: number
  llm_tokens: TokenUsageData
  llm_ms: number
  tool_calls: number
  tool_ms: number
  total_ms: number
  jev_calls: number
  jev_input_tokens: number
  jev_ms: number
  clarifications: number
  superfluous_clarifications: number
}

/** 一个决策问题的判定。`probs`：choice 为各选项概率，noul 为 {"yes": p}。 `degraded` 为真表示主决策后端不可用、这次判定由降级后端（大模型模拟打分）给出。 */
export interface DecisionMadeData {
  request_id: string
  decision_id: string
  question_id: string
  mode: "active" | "shadow" | "off"
  primitive: "choice" | "score" | "noul"
  question: string
  probs: Record<string, number>
  picked: string | null
  score: number | null
  threshold: number
  passed: boolean
  backend: string
  model_version: string
  replayed: boolean
  degraded: boolean
  latency_ms: number
}

/** 演示环境被重置：新的空技能库、初始 mock 数据，剧本回到第一步。界面从空状态重新开始。 `archived_to`：旧环境归档到的目录（没有旧环境时为空）。 */
export interface DemoResetData {
  archived_to: string | null
}

/** D4 通过，按暂存清单真正执行。`ok`：每一项都执行成功。 */
export interface EffectsCommittedData {
  request_id: string
  skill: string
  version: number
  effects: StagedEffectData[]
  ok: boolean
}

/** 执行异常或 D4 不通过，暂存清单被丢弃，外部状态没有改动。 */
export interface EffectsDiscardedData {
  request_id: string
  reason: "exec_error" | "verify_failed"
  skill: string | null
  effects: StagedEffectData[]
}

/** 快通道技能脚本执行完，有副作用的工具调用都进了暂存清单，等 D4 判定。 */
export interface EffectsStagedData {
  request_id: string
  skill: string
  version: number
  effects: StagedEffectData[]
}

/** 演示服务执行了一个环境变化操作（剧本步骤或界面操作）。`changed`：这次是否真的改动了 环境（之前已经执行过时为 false）。 */
export interface EnvChangedData {
  scenario: string
  change_id: string
  title: string
  description: string
  changed: boolean
}

export interface FallbackData {
  request_id: string
  reason: "no_match" | "low_confidence" | "precondition_failed" | "param_missing" | "param_invalid" | "exec_error" | "verify_failed"
  detail: string
  skill: string | null
  skill_status: "active" | "candidate" | "disabled" | null
  skill_disabled: boolean
}

/** `version`：入库或升级后的版本；`previous_version`：升级前的当前版本（只有修复 / 合并有）。 */
export interface ForgeFinishedData {
  request_id: string
  operation: "distill" | "repair" | "merge"
  trace_id: string
  outcome: "admitted" | "upgraded" | "rejected" | "not_worth" | "discarded"
  skill: string | null
  version: number | null
  previous_version: number | null
  merge_target: string | null
  attempts: number
  cost: CostData
}

/** 修复时带 `skill`（要修的技能）；归纳时没有。 */
export interface ForgeStartedData {
  request_id: string
  operation: "distill" | "repair" | "merge"
  trace_id: string
  skill?: string | null
}

/** `generate` 带模型和 token；`replay` 带耗时、工具调用次数和 summary； `regression`（修复 / 合并时重放全部回归用例）带每条用例的结果和 passed / total。 修复 / 合并时还带 `skill`（升级目标）。 */
export interface ForgeStepData {
  request_id: string
  operation: "distill" | "repair" | "merge"
  trace_id: string
  skill?: string | null
  attempt: number
  stage: "decide" | "generate" | "validate" | "ast_check" | "replay" | "regression"
  ok: boolean
  errors: string[]
  model?: string | null
  input_tokens?: number | null
  output_tokens?: number | null
  cached_tokens?: number | null
  latency_ms?: number | null
  tool_calls?: number | null
  summary?: string | null
  cases?: RegressionCaseResultData[] | null
  passed?: number | null
  total?: number | null
}

/** 慢通道的一轮：模型的一句思考（可能为空）和它要调用的工具。 */
export interface LlmStepData {
  request_id: string
  step: number
  model: string
  content: string | null
  tool_calls: ToolCallData[]
  input_tokens: number
  output_tokens: number
  cached_tokens: number
  latency_ms: number
}

/** 请求结束：路径、回退原因和单次成本。技能工坊在它之后才开始。 */
export interface MetricsUpdatedData {
  request_id: string
  path: "slow" | "fast_hit" | "fast_fallback"
  fallback_reason: "no_match" | "low_confidence" | "precondition_failed" | "param_missing" | "param_invalid" | "exec_error" | "verify_failed" | null
  cost: CostData
  skill_usage: SkillUsageData | null
}

export interface ParamFilledData {
  request_id: string
  skill: string
  name: string
  value: unknown
  source: "rule" | "jev_choice" | "llm"
  prob: number | null
}

export interface RegressionCaseResultData {
  source_trace: string
  ok: boolean
}

export interface RequestReceivedData {
  request_id: string
  text: string
  scenario: string | null
}

export interface ScriptErrorData {
  kind: "rejected" | "timeout" | "exception" | "bad_result" | "crashed"
  message: string
}

export interface ScriptFinishedData {
  request_id: string
  skill: string
  version: number
  ok: boolean
  latency_ms: number
  tool_calls: number
  summary: string | null
  error: ScriptErrorData | null
}

export interface ScriptStartedData {
  request_id: string
  skill: string
  version: number
  params: Record<string, unknown>
}

export interface SkillAdmittedData {
  request_id: string
  trace_id: string
  name: string
  version: number
  status: "active" | "candidate" | "disabled"
  when_to_use: string
  attempts: number
  commit: string
  needs_review: boolean
  review_reason: string | null
}

/** 归纳没通过：新技能不入库。修复 / 合并没通过：带 `name`、`kept_version`（棘轮保留的 当前版本）和记录这次失败的技能库提交 `commit`。 */
export interface SkillRejectedData {
  request_id: string
  trace_id: string
  operation: "distill" | "repair" | "merge"
  attempts: number
  errors: string[]
  name?: string | null
  kept_version?: number | null
  commit?: string | null
}

export interface SkillStatsData {
  matched: number
  succeeded: number
  exec_error: number
  verify_failed: number
  last_used: string | null
  recent: ("succeeded" | "exec_error" | "verify_failed" | "param_failed")[]
}

/** 修复 / 合并产出的新版本通过回归验证，成为当前版本。`cases` 是新版本的回归用例数。 */
export interface SkillUpgradedData {
  request_id: string
  trace_id: string
  operation: "repair" | "merge"
  name: string
  from_version: number
  version: number
  status: "active" | "candidate" | "disabled"
  attempts: number
  cases: number
  change_summary: string
  pitfall: string | null
  commit: string
}

export interface SkillUsageData {
  name: string
  outcome: "succeeded" | "exec_error" | "verify_failed" | "param_failed"
  status: "active" | "candidate" | "disabled"
  stats: SkillStatsData
  utility: number
  disabled_now: boolean
  commit: string
}

/** 暂存清单里的一项（`StagedEffect.to_dict()`）：`summary` 是"打算做什么"的一句话。 */
export interface StagedEffectData {
  tool: string
  args: Record<string, unknown>
  summary: string
}

export interface TokenUsageData {
  input_tokens: number
  output_tokens: number
  cached_tokens: number
}

export interface ToolCallData {
  name: string
  args: Record<string, unknown>
}

export interface ToolStepData {
  request_id: string
  step: number
  tool: string
  args: Record<string, unknown>
  ok: boolean
  error: string | null
  output_preview: string
  output_chars: number
  latency_ms: number
}

export type EventDataMap = {
  request_received: RequestReceivedData
  llm_step: LlmStepData
  tool_step: ToolStepData
  metrics_updated: MetricsUpdatedData
  forge_started: ForgeStartedData
  forge_step: ForgeStepData
  forge_finished: ForgeFinishedData
  skill_admitted: SkillAdmittedData
  skill_rejected: SkillRejectedData
  skill_upgraded: SkillUpgradedData
  decision_made: DecisionMadeData
  param_filled: ParamFilledData
  script_started: ScriptStartedData
  script_finished: ScriptFinishedData
  fallback: FallbackData
  clarification_asked: ClarificationAskedData
  clarification_answered: ClarificationAnsweredData
  effects_staged: EffectsStagedData
  effects_committed: EffectsCommittedData
  effects_discarded: EffectsDiscardedData
  busy_changed: BusyChangedData
  env_changed: EnvChangedData
  demo_reset: DemoResetData
}

export type HabitEvent = {
  [K in EventType]: { seq: number; ts: string; type: K; data: EventDataMap[K] }
}[EventType]
