// 由 backend/habit_agent/event_schema.py 生成，请勿手改。
// 重新生成：在仓库根目录运行 make gen-events
/* eslint-disable */

export const EVENT_TYPES = [
  "request_received",
  "llm_step",
  "tool_step",
  "context_pruned",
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
  "eval_started",
  "eval_progress",
  "eval_finished",
] as const

export type EventType = (typeof EVENT_TYPES)[number]

/** 入口裁剪移出的一段：存档 id 和它在工具输出文本视图里的行号范围。 */
export interface ArchivedBlobData {
  blob_id: string
  first_line: number
  last_line: number
  lines: number
  chars: number
}

/** 演示服务的忙碌状态。`activity`：request 处理请求中，forge 技能工坊工作中。 开始忙碌时还不知道 request_id，所以可以为空；`error` 是请求异常结束时的说明。 */
export interface BusyChangedData {
  busy: boolean
  activity: "request" | "forge" | null
  request_id: string | null
  error: string | null
}

/** 检查器的判卷结论（`CheckResult`）。 */
export interface CheckData {
  verdict: "pass" | "fail"
  reasons: string[]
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

/** 入口裁剪（D7）处理了一次超过阈值的工具输出：在同一 step 的 tool_step 之前发出，只在 开关打开时出现；全部保留时 `archived` 为空、`folded_lines` 为 0、`saved_tokens` 为 0。 `saved_tokens`：这段输出少进上下文的估算 token（`original_tokens - pruned_tokens`， 按字符估算）；之后每轮模型调用都少带这么多。`asked`：问了 D7 的块数； `archived`：移出并存档的段（相邻的块合并）；`folded_lines`：被折叠掉的重复行数； `forced_lines`：按报错关键词强制保留的行数。 */
export interface ContextPrunedData {
  request_id: string
  step: number
  tool: string
  original_chars: number
  pruned_chars: number
  original_tokens: number
  pruned_tokens: number
  saved_tokens: number
  chunks: number
  asked: number
  archived: ArchivedBlobData[]
  folded_lines: number
  forced_lines: number
}

/** 按单价表估算的费用（元）：大模型、Jev 与合计。DeepSeek 不返回金额，这里是按 token 估算的。 */
export interface CostCnyData {
  llm: number
  jev: number
  total: number
}

/** 一次计量（`PerRequestCost.to_dict()`）加估算费用 `cny`。请求的单次成本按慢通道模型计价， 技能工坊（`forge_finished`）按 forge 模型计价，与评测报告同一个计价函数。 */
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
  wait_ms: number
  cny: CostCnyData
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

/** 按三个口径分别给出的学习投入回收点（用例序号，未收回为空）：费用（元）、大模型 token、 耗时。 */
export interface EvalAxesData {
  cny: number | null
  llm_tokens: number | null
  ms: number | null
}

/** 一条用例的单次成本（DESIGN 16，不含技能工坊）：大模型 token = 输入 + 输出，缓存命中 部分单列；Jev 按输入 token 单列；`cny` 是按单价表估算的费用（元）。 */
export interface EvalCaseCostData {
  llm_tokens: number
  llm_cached_tokens: number
  jev_input_tokens: number
  ms: number
  cny: number
}

/** 评测集里的一次环境变化：在第 `before` 条用例之前执行（两组同一位置）。 */
export interface EvalEnvChangeData {
  before: number
  scenario: string
  change_id: string
  title: string
}

/** 后台评测结束。`failed` 时 `error` 是原因，`summary` 按已完成的用例计算（可能为空）。 */
export interface EvalFinishedData {
  run_id: string
  status: "finished" | "failed"
  error: string | null
  summary: EvalSummaryData | null
}

/** 技能工坊在这条用例之后做的工作，成本记在学习账上，不计入单次成本（请求账）。 */
export interface EvalForgeData {
  operation: "distill" | "repair" | "merge"
  outcome: "admitted" | "upgraded" | "rejected" | "not_worth" | "discarded"
  skill: string | null
  version: number | null
  llm_tokens: number
  jev_input_tokens: number
  ms: number
  cny: number
}

export interface EvalLaneReportData {
  lane: "fast" | "baseline"
  summary: EvalLaneSummaryData
  total: EvalTotalsData
}

/** 一组到目前为止的汇总指标，口径同 report.json 的 summary（定义见报告的 definitions）。 分母为 0 时比率为空。`mean_*` 是单次成本的平均值（`mean_cny` 单位元）。 */
export interface EvalLaneSummaryData {
  cases: number
  checked: number
  passed: number
  success_rate: number | null
  same_kind: number
  same_kind_hits: number
  hit_rate: number | null
  hit_rate_after_cold_start: number | null
  fast_hits: number
  mismatches: number
  mismatch_rate: number | null
  fallbacks: number
  fallback_rate: number | null
  traps: number
  traps_rejected: number
  trap_rejection_rate: number | null
  mean_llm_tokens: number | null
  mean_ms: number | null
  mean_cny: number | null
  forge_runs: number
}

/** 后台评测的一条用例处理完（每组每条推一次）。`done` / `total`：这一组已完成的条数 / 总条数；`index` 是用例在评测集里的序号（两组按它配对）；`verdict` 为空表示不判卷 （陷阱、前置不满足）；`cumulative` 是到这一条为止这一组的累计总账。 */
export interface EvalProgressData {
  run_id: string
  lane: "fast" | "baseline"
  done: number
  total: number
  index: number
  case_id: string
  scenario: string
  kind: "normal" | "trap" | "missing_param" | "precondition_unmet"
  request: string
  path: "slow" | "fast_hit" | "fast_fallback" | "error"
  fallback_reason: "no_match" | "low_confidence" | "precondition_failed" | "param_missing" | "param_invalid" | "exec_error" | "verify_failed" | null
  verdict: "pass" | "fail" | null
  reasons: string[]
  skill: string | null
  skill_version: number | null
  error: string | null
  env_changes_before: string[]
  cost: EvalCaseCostData
  forge: EvalForgeData | null
  cumulative: EvalTotalsData
  summary: EvalLaneSummaryData
}

/** 后台评测开始：快通道组和基线组各自从空技能库开始，同时处理同一份评测集。 `limit`：只取评测集前几条时的条数。 */
export interface EvalStartedData {
  run_id: string
  eval_set: string
  total: number
  lanes: ("fast" | "baseline")[]
  kinds: Record<string, number>
  env_changes: EvalEnvChangeData[]
  limit: number | null
}

/** 收回学习投入之后是否一直保持收回（未收回为空）。 */
export interface EvalStaysBelowData {
  cny: boolean | null
  llm_tokens: boolean | null
  ms: boolean | null
}

/** 评测报告摘要（report.json 第 1 遍）：两组的汇总与合计、学习投入回收点、命中比值和目标对照。 只跑了一组时 `break_even` / `stays_below` 为空。 */
export interface EvalSummaryData {
  lanes: EvalLaneReportData[]
  break_even: EvalAxesData | null
  stays_below: EvalStaysBelowData | null
  hit_latency_ratio: number | null
  hit_token_ratio: number | null
  hit_token_ratio_with_jev: number | null
  targets: EvalTargetData[]
}

/** DESIGN 2.3 的一项验收目标与实际值。`met` 为空表示无法判定（分母为 0 等）。 */
export interface EvalTargetData {
  metric: string
  title: string
  target: string
  actual: number | null
  baseline: number | null
  met: boolean | null
}

/** 一组的累计合计（DESIGN 16 的总账 = 请求账 + 学习账）。 `cny`（元）/ `llm_tokens` / `ms` 与 report.json 逐条明细的 `cumulative` 同口径（含学习）； `learning_*` 是学习账（技能工坊）；请求账 = 合计 − 学习账。 `jev_input_tokens` 是请求内与学习的 Jev 输入 token 之和。 */
export interface EvalTotalsData {
  cny: number
  llm_tokens: number
  ms: number
  jev_input_tokens: number
  learning_cny: number
  learning_llm_tokens: number
  learning_ms: number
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

/** 请求结束：路径、回退原因、单次成本和判卷结论。技能工坊在它之后才开始。 `check`：请求带了场景和真实参数时检查器的结论，判 pass 才会交给技能工坊；不判卷时为空。 */
export interface MetricsUpdatedData {
  request_id: string
  path: "slow" | "fast_hit" | "fast_fallback"
  fallback_reason: "no_match" | "low_confidence" | "precondition_failed" | "param_missing" | "param_invalid" | "exec_error" | "verify_failed" | null
  cost: CostData
  skill_usage: SkillUsageData | null
  check: CheckData | null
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
  context_pruned: ContextPrunedData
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
  eval_started: EvalStartedData
  eval_progress: EvalProgressData
  eval_finished: EvalFinishedData
}

export type HabitEvent = {
  [K in EventType]: { seq: number; ts: string; type: K; data: EventDataMap[K] }
}[EventType]
