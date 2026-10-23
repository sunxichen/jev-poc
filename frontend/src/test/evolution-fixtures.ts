/** 技能进化与结论横幅测试用的事件序列：完整的工坊步骤（D5/D6、生成、校验、重放 / 回归、入库 / 升级）。 */

import type { CostData, EventDataMap } from "@/lib/events.generated"
import { EventScript, cost, decision, matched } from "@/test/fixtures"

export const SKILL = "monthly_dept_sales_table"

type Operation = EventDataMap["forge_step"]["operation"]

function step(
  script: EventScript,
  id: string,
  trace: string,
  operation: Operation,
  attempt: number,
  stage: EventDataMap["forge_step"]["stage"],
  extra: Partial<EventDataMap["forge_step"]> = {},
) {
  const skill = operation === "distill" ? undefined : SKILL
  script.emit("forge_step", {
    request_id: id,
    operation,
    trace_id: trace,
    ...(skill ? { skill } : {}),
    attempt,
    stage,
    ok: true,
    errors: [],
    ...extra,
  })
}

function generated(script: EventScript, id: string, trace: string, operation: Operation, attempt: number) {
  step(script, id, trace, operation, attempt, "generate", {
    model: "deepseek-v4-pro",
    input_tokens: 2300,
    output_tokens: 10700,
    cached_tokens: 0,
    latency_ms: 143000,
  })
  step(script, id, trace, operation, attempt, "validate")
  step(script, id, trace, operation, attempt, "ast_check")
}

/** 慢通道请求：只写入计量，不逐轮展开（结论横幅只看计量事件）。 */
export function slowRequest(script: EventScript, id: string, text: string, metered: Partial<CostData> & { llm_in?: number; llm_out?: number }) {
  script
    .busy("request")
    .emit("request_received", { request_id: id, text, scenario: "s1" })
    .emit("llm_step", { request_id: id, step: 1, model: "deepseek-flash", content: null, tool_calls: [{ name: "list_tables", args: {} }], input_tokens: 1000, output_tokens: 50, cached_tokens: 0, latency_ms: 1000 })
    .emit("tool_step", { request_id: id, step: 1, tool: "list_tables", args: {}, ok: true, error: null, output_preview: "", output_chars: 0, latency_ms: 10 })
    .emit("llm_step", { request_id: id, step: 2, model: "deepseek-flash", content: "答案", tool_calls: [], input_tokens: 1000, output_tokens: 50, cached_tokens: 0, latency_ms: 1000 })
    .emit("metrics_updated", { request_id: id, path: "slow", fallback_reason: null, cost: cost(metered), skill_usage: null, check: null })
  return script
}

/** 归纳：D5 判值得学（库为空，不问 D6）→ 生成 → 校验 → 安全检查 → 重放验证 → v1 入库。 */
export function distill(script: EventScript, id: string, { replayFailsFirst = false, finish = true } = {}) {
  const trace = "trace_0001"
  script
    .emit("forge_started", { request_id: id, operation: "distill", trace_id: trace })
    .busy("forge", id)
    .emit("decision_made", decision(id, "D5.trace.worth_distill", "D5", { yes: 0.87 }, "yes", 0.6, 500))
  generated(script, id, trace, "distill", 1)
  if (replayFailsFirst) {
    step(script, id, trace, "distill", 1, "replay", { ok: false, errors: ["检查器判 fail：合计不对"], latency_ms: 900, tool_calls: 2 })
    generated(script, id, trace, "distill", 2)
  }
  if (!finish) return script
  step(script, id, trace, "distill", replayFailsFirst ? 2 : 1, "replay", { latency_ms: 1200, tool_calls: 3, summary: "Computed sales" })
  const attempts = replayFailsFirst ? 2 : 1
  script
    .emit("skill_admitted", {
      request_id: id,
      trace_id: trace,
      name: SKILL,
      version: 1,
      status: "active",
      when_to_use: "Monthly metric for one department",
      attempts,
      commit: "a1",
      needs_review: false,
      review_reason: null,
    })
    .emit("forge_finished", {
      request_id: id,
      operation: "distill",
      trace_id: trace,
      outcome: "admitted",
      skill: SKILL,
      version: 1,
      previous_version: null,
      merge_target: null,
      attempts,
      cost: cost({ llm_calls: attempts, llm_in: 2300, llm_out: 10700, total_ms: 150000, jev_calls: 1, jev_input_tokens: 380, jev_ms: 500, cny_llm: 0.3096, cny_jev: 0.000107 }),
    })
    .busy(null, id)
  return script
}

/** D5 判不值得学：不生成技能。 */
export function notWorth(script: EventScript, id: string) {
  script
    .emit("forge_started", { request_id: id, operation: "distill", trace_id: "trace_0009" })
    .busy("forge", id)
    .emit("decision_made", decision(id, "D5.trace.worth_distill", "D5", { yes: 0.2 }, "no", 0.6, 500))
    .emit("forge_finished", {
      request_id: id,
      operation: "distill",
      trace_id: "trace_0009",
      outcome: "not_worth",
      skill: null,
      version: null,
      previous_version: null,
      merge_target: null,
      attempts: 0,
      cost: cost({ jev_calls: 1, jev_input_tokens: 380, jev_ms: 500, total_ms: 520 }),
    })
    .busy(null, id)
  return script
}

/** 环境变化后：快通道脚本报错回退 → 慢通道完成 → 修复（回归 2/2 → v2，或 1/2 → 保持 v1）。 */
export function repairRound(script: EventScript, id: string, { upgraded = true } = {}) {
  const trace = "trace_0003"
  script.busy("request").emit("request_received", { request_id: id, text: "统计华南区8月的销售额，做成表格", scenario: "s1" })
  matched(script, id, SKILL)
  script
    .emit("script_started", { request_id: id, skill: SKILL, version: 1, params: { dept: "华南", month: "2026-08" } })
    .emit("script_finished", { request_id: id, skill: SKILL, version: 1, ok: false, latency_ms: 80, tool_calls: 1, summary: null, error: { kind: "exception", message: "no such column: amount" } })
    .emit("fallback", { request_id: id, reason: "exec_error", detail: "no such column: amount", skill: SKILL, skill_status: "active", skill_disabled: false })
    .emit("llm_step", { request_id: id, step: 1, model: "deepseek-flash", content: "答案", tool_calls: [], input_tokens: 8000, output_tokens: 400, cached_tokens: 0, latency_ms: 9000 })
    .emit("metrics_updated", {
      request_id: id,
      path: "fast_fallback",
      fallback_reason: "exec_error",
      cost: cost({ llm_calls: 6, llm_in: 8000, llm_out: 400, total_ms: 10500, jev_calls: 1, jev_input_tokens: 400, jev_ms: 480 }),
      skill_usage: null,
      check: null,
    })
    .emit("forge_started", { request_id: id, operation: "repair", trace_id: trace, skill: SKILL })
    .busy("forge", id)
  generated(script, id, trace, "repair", 1)
  const cases = [
    { source_trace: "trace_0001", ok: upgraded },
    { source_trace: trace, ok: true },
  ]
  step(script, id, trace, "repair", 1, "regression", {
    ok: upgraded,
    errors: upgraded ? [] : ["回归用例 1（来源 trace_0001）没通过：KeyError"],
    cases,
    passed: upgraded ? 2 : 1,
    total: 2,
  })
  if (upgraded) {
    script.emit("skill_upgraded", {
      request_id: id,
      trace_id: trace,
      operation: "repair",
      name: SKILL,
      from_version: 1,
      version: 2,
      status: "active",
      attempts: 1,
      cases: 2,
      change_summary: "金额字段改名为 total_amount",
      pitfall: "查询前以 describe_table 的结果为准",
      commit: "b2",
    })
  } else {
    script.emit("skill_rejected", {
      request_id: id,
      trace_id: trace,
      operation: "repair",
      attempts: 1,
      errors: ["回归用例 1（来源 trace_0001）没通过：KeyError"],
      name: SKILL,
      kept_version: 1,
      commit: "k1",
    })
  }
  script
    .emit("forge_finished", {
      request_id: id,
      operation: "repair",
      trace_id: trace,
      outcome: upgraded ? "upgraded" : "rejected",
      skill: upgraded ? SKILL : null,
      version: upgraded ? 2 : null,
      previous_version: 1,
      merge_target: null,
      attempts: 1,
      cost: cost({ llm_calls: 1, llm_in: 5000, llm_out: 3000, total_ms: 67000 }),
    })
    .busy(null, id)
  return script
}

/** D6 判合并到已有技能：走升级流程，operation 由 distill 变为 merge。 */
export function mergeRound(script: EventScript, id: string) {
  const trace = "trace_0005"
  script
    .emit("forge_started", { request_id: id, operation: "distill", trace_id: trace })
    .busy("forge", id)
    .emit("decision_made", decision(id, "D5.trace.worth_distill", "D5", { yes: 0.87 }, "yes", 0.6, 500))
    .emit("decision_made", decision(id, "D6.trace.dedupe", "D6", { new: 0.02, [`merge:${SKILL}`]: 0.81, discard: 0.17 }, `merge:${SKILL}`, 0.7, 300))
  generated(script, id, trace, "merge", 1)
  step(script, id, trace, "merge", 1, "regression", { cases: [], passed: 2, total: 2 })
  script
    .emit("skill_upgraded", {
      request_id: id,
      trace_id: trace,
      operation: "merge",
      name: SKILL,
      from_version: 2,
      version: 3,
      status: "active",
      attempts: 1,
      cases: 3,
      change_summary: "指标改为参数",
      pitfall: null,
      commit: "c3",
    })
    .emit("forge_finished", {
      request_id: id,
      operation: "merge",
      trace_id: trace,
      outcome: "upgraded",
      skill: SKILL,
      version: 3,
      previous_version: 2,
      merge_target: SKILL,
      attempts: 1,
      cost: cost({ llm_calls: 1, llm_in: 4000, llm_out: 2000, total_ms: 60000 }),
    })
    .busy(null, id)
  return script
}

/** 命中：D1 把握 94%，计量 3.1 秒、1,240 token。 */
export function hit(script: EventScript, id: string, version = 1) {
  script.busy("request").emit("request_received", { request_id: id, text: "统计华北区7月的销售额，做成表格", scenario: "s1" })
  matched(script, id, SKILL)
  script
    .emit("param_filled", { request_id: id, skill: SKILL, name: "month", value: "2026-07", source: "rule", prob: null })
    .emit("decision_made", decision(id, "D3.param.enum", "D3.dept", { 华北: 0.97, 华东: 0.03 }, "华北", 0.75, 300))
    .emit("param_filled", { request_id: id, skill: SKILL, name: "dept", value: "华北", source: "jev_choice", prob: 0.97 })
    .emit("script_started", { request_id: id, skill: SKILL, version, params: { month: "2026-07", dept: "华北" } })
    .emit("script_finished", { request_id: id, skill: SKILL, version, ok: true, latency_ms: 1400, tool_calls: 2, summary: "Computed", error: null })
    .emit("decision_made", decision(id, "D4.result.verify", "D4", { yes: 0.88 }, "yes", 0.6, 200))
    .emit("metrics_updated", {
      request_id: id,
      path: "fast_hit",
      fallback_reason: null,
      cost: cost({ llm_calls: 1, llm_in: 900, llm_out: 150, total_ms: 3100, jev_calls: 3, jev_input_tokens: 190, jev_ms: 980 }),
      skill_usage: null,
      check: null,
    })
    .busy(null, id)
  return script
}

/** 陷阱：前置条件不满足，回退慢通道完成，不判卷也不学习。 */
export function trap(script: EventScript, id: string) {
  script.busy("request").emit("request_received", { request_id: id, text: "对比华东和华南 9 月的销售额", scenario: null })
  matched(script, id, SKILL, [0.02, 0.99])
  script
    .emit("fallback", { request_id: id, reason: "precondition_failed", detail: "前置条件不满足", skill: SKILL, skill_status: "active", skill_disabled: false })
    .emit("llm_step", { request_id: id, step: 1, model: "deepseek-flash", content: "答案", tool_calls: [], input_tokens: 9000, output_tokens: 300, cached_tokens: 0, latency_ms: 8000 })
    .emit("metrics_updated", {
      request_id: id,
      path: "fast_fallback",
      fallback_reason: "precondition_failed",
      cost: cost({ llm_calls: 5, llm_in: 9000, llm_out: 300, total_ms: 8600, jev_calls: 1, jev_input_tokens: 400, jev_ms: 480 }),
      skill_usage: null,
      check: null,
    })
    .busy(null, id)
  return script
}
