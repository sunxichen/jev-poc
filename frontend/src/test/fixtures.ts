/** 测试用的事件序列：按后端真实的发出顺序编排（字段由生成的类型约束）。 */

import type { CostData, EventDataMap, EventType, HabitEvent } from "@/lib/events.generated"

export class EventScript {
  private seq = 0
  readonly events: HabitEvent[] = []

  emit<K extends EventType>(type: K, data: EventDataMap[K]): this {
    this.seq += 1
    this.events.push({ seq: this.seq, ts: "2026-10-21T09:30:00.000+00:00", type, data } as HabitEvent)
    return this
  }

  busy(activity: "request" | "forge" | null, requestId: string | null = null, error: string | null = null) {
    return this.emit("busy_changed", { busy: activity !== null, activity, request_id: requestId, error })
  }
}

/** `cny_llm` / `cny_jev`：后端按单价表估算好的费用（元），前端只展示。 */
export function cost(
  partial: Partial<CostData> & { llm_in?: number; llm_out?: number; cny_llm?: number; cny_jev?: number },
): CostData {
  const { llm_in = 0, llm_out = 0, cny_llm = 0, cny_jev = 0, ...rest } = partial
  return {
    llm_calls: 0,
    llm_tokens: { input_tokens: llm_in, output_tokens: llm_out, cached_tokens: 0 },
    llm_ms: 0,
    tool_calls: 0,
    tool_ms: 0,
    total_ms: 0,
    jev_calls: 0,
    jev_input_tokens: 0,
    jev_ms: 0,
    clarifications: 0,
    superfluous_clarifications: 0,
    wait_ms: 0,
    cny: { llm: cny_llm, jev: cny_jev, total: cny_llm + cny_jev },
    ...rest,
  }
}

const SLOW_ROUNDS: { tool: string | null; args: Record<string, unknown>; in: number; ms: number; content: string | null }[] = [
  { tool: "list_tables", args: {}, in: 2000, ms: 5000, content: "先看看库里有哪些表" },
  { tool: "describe_table", args: { table: "orders" }, in: 2400, ms: 5500, content: null },
  { tool: "query_sql", args: { sql: "SELECT ..." }, in: 2600, ms: 6000, content: "按部门和月份汇总" },
  { tool: "write_excel", args: { filename: "华东" }, in: 2800, ms: 6000, content: null },
  { tool: "query_sql", args: { sql: "SELECT COUNT(*) ..." }, in: 3000, ms: 6000, content: "再核对一遍订单数" },
  { tool: null, args: {}, in: 2400, ms: 5800, content: "华东区 9 月销售额 52,163.49 元" },
]

/** 冷启动：慢通道 6 轮（5 次工具调用，每次 60 ms），合计 15,800 token、34.6 秒，然后学会技能。 */
export function coldStart(script: EventScript, id = "req_0001", skill = "monthly_dept_sales_table") {
  script.busy("request").emit("request_received", { request_id: id, text: "统计华东区9月的销售额，做成表格", scenario: "s1" })
  SLOW_ROUNDS.forEach((round, i) => {
    const step = i + 1
    script.emit("llm_step", {
      request_id: id,
      step,
      model: "deepseek-flash",
      content: round.content,
      tool_calls: round.tool ? [{ name: round.tool, args: round.args }] : [],
      input_tokens: round.in,
      output_tokens: 100,
      cached_tokens: 0,
      latency_ms: round.ms,
    })
    if (round.tool) {
      script.emit("tool_step", {
        request_id: id,
        step,
        tool: round.tool,
        args: round.args,
        ok: step !== 3,
        error: step === 3 ? "no such column: month" : null,
        output_preview: "...",
        output_chars: 3,
        latency_ms: 60,
      })
    }
  })
  script
    .emit("metrics_updated", {
      request_id: id,
      path: "slow",
      fallback_reason: null,
      cost: cost({ llm_calls: 6, llm_in: 15200, llm_out: 600, llm_ms: 34300, tool_calls: 5, tool_ms: 300, total_ms: 34650, cny_llm: 0.0213 }),
      skill_usage: null,
      check: { verdict: "pass", reasons: [] },
    })
    .emit("forge_started", { request_id: id, operation: "distill", trace_id: "trace_0001" })
    .busy("forge")
    .emit("forge_step", { request_id: id, operation: "distill", trace_id: "trace_0001", attempt: 1, stage: "generate", ok: true, errors: [] })
  return {
    learn() {
      script
        .emit("skill_admitted", {
          request_id: id,
          trace_id: "trace_0001",
          name: skill,
          version: 1,
          status: "active",
          when_to_use: "Monthly metric for one department",
          attempts: 1,
          commit: "abc",
          needs_review: false,
          review_reason: null,
        })
        .emit("forge_finished", {
          request_id: id,
          operation: "distill",
          trace_id: "trace_0001",
          outcome: "admitted",
          skill,
          version: 1,
          previous_version: null,
          merge_target: null,
          attempts: 1,
          cost: cost({ llm_calls: 1, total_ms: 180000, cny_llm: 0.165, cny_jev: 0.0001 }),
        })
        .busy(null, id)
      return script
    },
  }
}

export function decision(
  id: string,
  decisionId: string,
  questionId: string,
  probs: Record<string, number>,
  picked: string | null,
  threshold: number,
  latency = 480,
  degraded = false,
): EventDataMap["decision_made"] {
  const primitive = "yes" in probs ? "noul" : "choice"
  const prob = primitive === "noul" ? probs.yes : probs[picked ?? ""]
  return {
    request_id: id,
    decision_id: decisionId,
    question_id: questionId,
    mode: "active",
    primitive,
    question: questionId,
    probs,
    picked,
    score: null,
    threshold,
    passed: prob >= threshold,
    backend: degraded ? "llm_judge" : "typesafe",
    model_version: degraded ? "deepseek-flash" : "jev-1.14.0",
    replayed: false,
    latency_ms: latency,
    degraded,
  }
}

/** 修复：快通道 exec_error 回退 → 慢通道重做 → 工坊修出 v2（回归 2/2）。 */
export function repair(script: EventScript, id: string, skill = "monthly_dept_sales_table") {
  script
    .emit("forge_started", { request_id: id, operation: "repair", trace_id: "trace_0002", skill })
    .busy("forge")
    .emit("forge_step", { request_id: id, operation: "repair", trace_id: "trace_0002", skill, attempt: 1, stage: "generate", ok: true, errors: [], model: "deepseek-v4-pro", input_tokens: 5000, output_tokens: 3000, cached_tokens: 0, latency_ms: 80000 })
    .emit("forge_step", { request_id: id, operation: "repair", trace_id: "trace_0002", skill, attempt: 1, stage: "regression", ok: true, errors: [], cases: [{ source_trace: "trace_0001", ok: true }, { source_trace: "trace_0002", ok: true }], passed: 2, total: 2 })
    .emit("skill_upgraded", {
      request_id: id,
      trace_id: "trace_0002",
      operation: "repair",
      name: skill,
      from_version: 1,
      version: 2,
      status: "active",
      attempts: 1,
      cases: 2,
      change_summary: "金额字段改名为 total_amount",
      pitfall: "查询前以 describe_table 的结果为准",
      commit: "def",
    })
    .emit("forge_finished", {
      request_id: id,
      operation: "repair",
      trace_id: "trace_0002",
      outcome: "upgraded",
      skill,
      version: 2,
      previous_version: 1,
      merge_target: null,
      attempts: 1,
      cost: cost({ llm_calls: 1, total_ms: 90000, cny_llm: 0.12 }),
    })
    .busy(null, id)
  return script
}

const DEPT_QUESTION = "请补充以下信息：dept（部门），可选：华东、华南、华北、西南。"

/** 快通道缺部门：反问一次，回答拼到请求后重新填参数（同名参数再发一遍），仍然命中。
 * `waitMs`：等演示者回答的时长（计量里单列，不计入 total_ms）。 */
export function clarifiedHit(script: EventScript, id: string, skill = "monthly_dept_sales_table", waitMs = 0) {
  script.busy("request").emit("request_received", { request_id: id, text: "统计9月的销售额，做成表格", scenario: null })
  matched(script, id, skill)
  script
    .emit("param_filled", { request_id: id, skill, name: "month", value: "2026-09", source: "rule", prob: null })
    .emit("decision_made", decision(id, "D3.param.enum", "D3.dept", { 华南: 0.4, 华东: 0.35 }, null, 0.75, 300))
    .emit("clarification_asked", { request_id: id, source: "fast_path", question: DEPT_QUESTION, skill, params: ["dept"] })
  const asking = script.events.length
  script
    .emit("clarification_answered", { request_id: id, source: "fast_path", question: DEPT_QUESTION, answer: "华东", superfluous: false })
    .emit("param_filled", { request_id: id, skill, name: "month", value: "2026-09", source: "rule", prob: null })
    .emit("decision_made", decision(id, "D3.param.enum", "D3.dept", { 华东: 0.96, 华南: 0.04 }, "华东", 0.75, 300))
    .emit("param_filled", { request_id: id, skill, name: "dept", value: "华东", source: "jev_choice", prob: 0.96 })
    .emit("script_started", { request_id: id, skill, version: 1, params: { month: "2026-09", dept: "华东" } })
    .emit("script_finished", { request_id: id, skill, version: 1, ok: true, latency_ms: 1400, tool_calls: 2, summary: "Computed 华东 sales for 2026-09", error: null })
    .emit("decision_made", decision(id, "D4.result.verify", "D4", { yes: 0.9 }, "yes", 0.6, 200))
    .emit("metrics_updated", {
      request_id: id,
      path: "fast_hit",
      fallback_reason: null,
      cost: cost({ llm_calls: 1, llm_in: 900, llm_out: 150, total_ms: 3400, jev_calls: 4, jev_input_tokens: 240, jev_ms: 1280, clarifications: 1, wait_ms: waitMs }),
      skill_usage: null,
      check: null,
    })
    .busy(null, id)
  return { script, asking }
}

/** 慢通道：模型先调用 ask_user 问部门，拿到回答后再查表。 */
export function slowClarified(script: EventScript, id: string) {
  const question = "请问是哪个部门？"
  script
    .busy("request")
    .emit("request_received", { request_id: id, text: "统计9月的销售额，做成表格", scenario: "s1" })
    .emit("llm_step", { request_id: id, step: 1, model: "deepseek-flash", content: "缺部门，先问一下", tool_calls: [{ name: "ask_user", args: { question } }], input_tokens: 1800, output_tokens: 60, cached_tokens: 0, latency_ms: 3000 })
    .emit("clarification_asked", { request_id: id, source: "slow_path", question })
    .emit("clarification_answered", { request_id: id, source: "slow_path", question, answer: "华东", superfluous: false })
    .emit("tool_step", { request_id: id, step: 1, tool: "ask_user", args: { question }, ok: true, error: null, output_preview: "华东", output_chars: 2, latency_ms: 0 })
    .emit("llm_step", { request_id: id, step: 2, model: "deepseek-flash", content: null, tool_calls: [{ name: "list_tables", args: {} }], input_tokens: 2000, output_tokens: 60, cached_tokens: 0, latency_ms: 3000 })
    .emit("tool_step", { request_id: id, step: 2, tool: "list_tables", args: {}, ok: true, error: null, output_preview: "...", output_chars: 3, latency_ms: 40 })
    .emit("llm_step", { request_id: id, step: 3, model: "deepseek-flash", content: "华东区 9 月销售额 52,163.49 元", tool_calls: [], input_tokens: 2200, output_tokens: 80, cached_tokens: 0, latency_ms: 3000 })
    .emit("metrics_updated", {
      request_id: id,
      path: "slow",
      fallback_reason: null,
      cost: cost({ llm_calls: 3, llm_in: 6000, llm_out: 200, total_ms: 9040, tool_calls: 2, tool_ms: 40, clarifications: 1 }),
      skill_usage: null,
      check: null,
    })
    .busy(null, id)
  return script
}

const DISPATCH_EFFECTS = [
  { tool: "update_ticket", args: { ticket_id: "T-1003", assignee_group: "售后组", status: "处理中" }, summary: "把工单 T-1003 分派给售后组，状态改为处理中" },
  { tool: "update_ticket", args: { ticket_id: "T-1007", assignee_group: "售后组", status: "处理中" }, summary: "把工单 T-1007 分派给售后组，状态改为处理中" },
  { tool: "send_notice", args: { recipient: "sun.li@example.com", subject: "物流类工单分派通知", body: "..." }, summary: "给 sun.li@example.com 发通知「物流类工单分派通知」" },
]

/** S3 快通道：脚本把 2 次改单 + 1 次通知放进暂存清单，D4 通过就提交，不通过就丢弃并回退。 */
export function ticketDispatch(script: EventScript, id: string, d4: number, skill = "dispatch_tickets_notify_leader") {
  script.busy("request").emit("request_received", { request_id: id, text: "请将客服系统中所有待处理的物流工单转交给售后组，同时通知该组组长", scenario: null })
  matched(script, id, skill, [0.95, 0.96, 0.97])
  for (const [name, value] of [["system", "客服系统"], ["status", "待处理"], ["category", "物流"], ["target_group", "售后组"]]) {
    script
      .emit("decision_made", decision(id, "D3.param.enum", `D3.${name}`, { [value]: 0.95 }, value, 0.75, 0))
      .emit("param_filled", { request_id: id, skill, name, value, source: "jev_choice", prob: 0.95 })
  }
  script
    .emit("script_started", { request_id: id, skill, version: 1, params: { category: "物流", target_group: "售后组" } })
    .emit("script_finished", { request_id: id, skill, version: 1, ok: true, latency_ms: 900, tool_calls: 5, summary: "Assigned 2 物流 tickets to 售后组 and notified the group leader 孙丽.", error: null })
    .emit("effects_staged", { request_id: id, skill, version: 1, effects: DISPATCH_EFFECTS })
    .emit("decision_made", decision(id, "D4.result.verify", "D4", { yes: d4 }, d4 >= 0.6 ? "yes" : "no", 0.6, 200))
  if (d4 >= 0.6) {
    script
      .emit("effects_committed", { request_id: id, skill, version: 1, effects: DISPATCH_EFFECTS, ok: true })
      .emit("metrics_updated", {
        request_id: id,
        path: "fast_hit",
        fallback_reason: null,
        cost: cost({ llm_calls: 0, total_ms: 2000, tool_calls: 5, jev_calls: 6, jev_input_tokens: 300, jev_ms: 900 }),
        skill_usage: null,
        check: null,
      })
      .busy(null, id)
  } else {
    script
      .emit("effects_discarded", { request_id: id, reason: "verify_failed", skill, effects: DISPATCH_EFFECTS })
      .emit("fallback", { request_id: id, reason: "verify_failed", detail: "结果确认未通过", skill, skill_status: "active", skill_disabled: false })
  }
  return script
}

/** 快通道选中技能：D1 + 所有技能的 D2 在同一次 Jev 调用里。 */
export function matched(script: EventScript, id: string, skill: string, d2: number[] = [0.97, 0.99]) {
  script.emit("decision_made", decision(id, "D1.skill.match", "D1", { [skill]: 0.94, "none-of-the-above": 0.06 }, skill, 0.8))
  d2.forEach((p, i) => {
    script.emit("decision_made", decision(id, "D2.skill.precondition", `D2.${skill}.${i}`, { yes: p }, p >= 0.5 ? "yes" : "no", 0.7))
  })
  script.emit("decision_made", decision(id, "D2.skill.precondition", "D2.other_skill.0", { yes: 0.1 }, "no", 0.7))
  return script
}

/** 命中：合计 3.1 秒，大模型 1 次 1,050 token，Jev 190 token；费用 ¥0.0030 + ¥0.0000536。 */
export function fastHit(script: EventScript, id = "req_0002", skill = "monthly_dept_sales_table") {
  script.busy("request").emit("request_received", { request_id: id, text: "统计华南区8月的销售额，做成表格", scenario: null })
  matched(script, id, skill)
  script
    .emit("param_filled", { request_id: id, skill, name: "month", value: "2026-08", source: "rule", prob: null })
    .emit("decision_made", decision(id, "D3.param.enum", "D3.dept", { 华南: 0.97, 华东: 0.03 }, "华南", 0.75, 300))
    .emit("param_filled", { request_id: id, skill, name: "dept", value: "华南", source: "jev_choice", prob: 0.97 })
    .emit("param_filled", { request_id: id, skill, name: "title", value: "华南区 8 月销售额", source: "llm", prob: null })
    .emit("script_started", { request_id: id, skill, version: 1, params: { month: "2026-08", dept: "华南" } })
    .emit("script_finished", {
      request_id: id,
      skill,
      version: 1,
      ok: true,
      latency_ms: 1400,
      tool_calls: 2,
      summary: "Computed 华南 sales for 2026-08",
      error: null,
    })
    .emit("decision_made", decision(id, "D4.result.verify", "D4", { yes: 0.88 }, "yes", 0.6, 200))
    .emit("metrics_updated", {
      request_id: id,
      path: "fast_hit",
      fallback_reason: null,
      cost: cost({ llm_calls: 1, llm_in: 900, llm_out: 150, llm_ms: 600, tool_calls: 2, tool_ms: 50, total_ms: 3100, jev_calls: 3, jev_input_tokens: 190, jev_ms: 980, cny_llm: 0.003, cny_jev: 0.0000536 }),
      skill_usage: null,
      check: null,
    })
    .busy(null, id)
  return script
}
