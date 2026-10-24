import { describe, expect, it } from "vitest"

import { demoReducer, initialDemoState, reduceEvents, type DemoState } from "@/lib/demo-state"
import {
  conclusion,
  currentRequest,
  fastTotals,
  forgeSentence,
  formatCny,
  meterCards,
  prunedLabel,
  pruningSentence,
  pruningSummary,
  savings,
  sessionCost,
  slowClarification,
  slowReference,
  stageRows,
  visiblePreconditions,
} from "@/lib/demo-view"
import {
  EventScript,
  clarifiedHit,
  coldStart,
  cost,
  decision,
  fastHit,
  matched,
  repair,
  slowClarified,
  ticketDispatch,
} from "@/test/fixtures"

function current(state: DemoState) {
  const request = currentRequest(state)
  if (!request) throw new Error("没有请求")
  return request
}

describe("冷启动：慢通道逐轮归约", () => {
  const learning = new EventScript()
  coldStart(learning)
  const whileLearning = reduceEvents(learning.events)

  it("每轮的思考、工具调用和结果都记下来，并按阶段归类", () => {
    const request = current(whileLearning)
    expect(request.phase).toBe("done")
    expect(request.path).toBe("slow")
    expect(request.fast).toBeNull()
    expect(request.slow.map((r) => [r.step, r.stage])).toEqual([
      [1, "understand"],
      [2, "explore"],
      [3, "fetch"],
      [4, "produce"],
      [5, "verify"],
      [6, "produce"],
    ])
    expect(request.slow[0].thought).toBe("先看看库里有哪些表")
    expect(request.slow[1].thought).toBeNull()
    expect(request.slow[2].calls).toEqual([
      { name: "query_sql", args: { sql: "SELECT ..." }, ok: false, error: "no such column: month", latencyMs: 60 },
    ])
    expect(request.slow[5].answer).toBe("华东区 9 月销售额 52,163.49 元")
  })

  it("技能工坊工作时忙碌原因是学习，结论条提示正在学习", () => {
    expect(whileLearning.busy).toEqual({ busy: true, activity: "forge" })
    expect(current(whileLearning).forge).toMatchObject({ status: "running", attempt: 1, stage: "generate" })
    expect(conclusion(whileLearning)).toEqual({
      tone: "result",
      headline: "第一次遇到，从头想了一遍",
      detail: "从头想了 6 轮，用了 34.6 秒、15,800 token。判卷：通过。正在学习：写技能（第 1 次）……",
    })
  })

  it("学完后空闲，结论条报告学会的技能", () => {
    const script = new EventScript()
    coldStart(script).learn()
    const state = reduceEvents(script.events)
    expect(state.busy).toEqual({ busy: false, activity: null })
    expect(current(state).forge).toMatchObject({
      status: "done",
      outcome: "admitted",
      skill: { name: "monthly_dept_sales_table", version: 1 },
      learnMs: 180000,
    })
    expect(conclusion(state).detail).toBe(
      "从头想了 6 轮，用了 34.6 秒、15,800 token。判卷：通过。已学会新技能 monthly_dept_sales_table v1，下次同类请求凭经验直接办。",
    )
  })

  it("技能库为空时快通道一栏说明没有经验可用，慢通道按阶段对齐", () => {
    const request = current(whileLearning)
    const rows = stageRows(request, slowReference(whileLearning, request))
    expect(rows.map((r) => [r.label, r.fastSteps, r.slowSteps])).toEqual([
      ["理解请求", 0, 1],
      ["摸清数据", 0, 1],
      ["取数", 0, 1],
      ["产出结果", 0, 2],
      ["核对", 0, 1],
    ])
    expect(rows[0].fast).toEqual([{ kind: "no_skill" }])
  })
})

describe("命中：快通道决策归约与对照", () => {
  const script = new EventScript()
  coldStart(script).learn()
  fastHit(script)
  const state = reduceEvents(script.events)
  const request = current(state)

  it("记录 D1、选中技能的 D2、参数来源、技能脚本和 D4", () => {
    const fast = request.fast!
    expect(request.path).toBe("fast_hit")
    expect(fast.match).toMatchObject({ picked: "monthly_dept_sales_table", prob: 0.94, threshold: 0.8, passed: true })
    expect(fast.preconditions).toHaveLength(3)
    expect(visiblePreconditions(request).map((d) => [d.questionId, d.prob])).toEqual([
      ["D2.monthly_dept_sales_table.0", 0.97],
      ["D2.monthly_dept_sales_table.1", 0.99],
    ])
    expect(fast.params).toEqual([
      { name: "month", value: "2026-08", source: "rule", prob: null },
      { name: "dept", value: "华南", source: "jev_choice", prob: 0.97 },
      { name: "title", value: "华南区 8 月销售额", source: "llm", prob: null },
    ])
    expect(fast.script).toMatchObject({ status: "ok", latencyMs: 1400, toolCalls: 2 })
    expect(fast.verify).toMatchObject({ prob: 0.88, passed: true })
    // D1+D2 一次调用 480 ms，D3 300 ms，D4 200 ms
    expect(fast.jevMs).toBe(980)
    expect(request.slow).toEqual([])
  })

  it("主后端不可用而降级的判定在界面里标明", () => {
    const script = new EventScript()
    coldStart(script).learn()
    script.busy("request").emit("request_received", {
      request_id: "req_0009",
      text: "统计华南区8月的销售额，做成表格",
      scenario: null,
    })
    script.emit(
      "decision_made",
      decision("req_0009", "D1.skill.match", "D1", { monthly_dept_sales_table: 0.91, "none-of-the-above": 0.09 }, "monthly_dept_sales_table", 0.8, 2100, true),
    )
    const fast = current(reduceEvents(script.events)).fast!
    expect(fast.match).toMatchObject({
      degraded: true,
      modelVersion: "deepseek-flash",
      picked: "monthly_dept_sales_table",
      passed: true,
    })
  })

  it("慢通道一栏用学会这个技能的那次冷启动做对照", () => {
    const reference = slowReference(state, request)
    expect(reference).toMatchObject({ number: 1, own: false })
    expect(reference?.request.id).toBe("req_0001")
    const rows = stageRows(request, reference)
    expect(rows.map((r) => [r.fastSteps, r.slowSteps])).toEqual([
      [1, 1],
      [1, 1],
      [1, 1],
      [1, 2],
      [1, 1],
    ])
    expect(rows[0].fast.map((i) => i.kind)).toEqual(["match", "precondition", "precondition"])
    expect(rows[2].fast.map((i) => i.kind)).toEqual(["params", "script"])
  })

  it("结论条给出节省比例和倍数，计量条列出本次消耗", () => {
    expect(conclusion(state)).toEqual({
      tone: "result",
      headline: "这次省了 92% 的 token，快了 11 倍",
      detail: "凭经验直接办用了 3.1 秒、1,240 token；对照第 1 条请求（同类请求最近一次从头想一遍）用了 34.6 秒、15,800 token。",
    })
    const saved = savings(request, slowReference(state, request))!
    expect(Math.round(saved.tokenSaved * 100)).toBe(92)
    expect(Math.round(saved.timeSaved * 100)).toBe(91)
    // 费用：¥0.0030536 对照冷启动的 ¥0.0213
    expect(saved.fast.cny).toBeCloseTo(0.0030536)
    expect(saved.slow.cny).toBeCloseTo(0.0213)
    expect(Math.round(saved.cnySaved! * 100)).toBe(86)
    expect(meterCards(request)).toEqual([
      { label: "费用", value: "¥0.0031", sub: "大模型 ¥0.0030 · Jev ¥0.000054", wide: true },
      { label: "token", value: "1,240", sub: "大模型 1,050 · Jev 190" },
      { label: "耗时", value: "3.1s", sub: "Jev 1.0s · 工具 0.1s" },
      { label: "大模型", value: "1 次", sub: "补参数" },
      { label: "Jev", value: "3 次", sub: "认出 / 填参 / 核对" },
    ])
  })
})

describe("回退：快通道放弃后慢通道接手同一条请求", () => {
  const script = new EventScript()
  script.busy("request").emit("request_received", { request_id: "req_0003", text: "华东和华南 9 月对比", scenario: null })
  matched(script, "req_0003", "monthly_dept_sales_table", [0.2, 0.99])
  script.emit("fallback", {
    request_id: "req_0003",
    reason: "precondition_failed",
    detail: "前置条件不满足：Does the request mention exactly one department?",
    skill: "monthly_dept_sales_table",
    skill_status: "active",
    skill_disabled: false,
  })
  const midway = reduceEvents(script.events)
  script
    .emit("llm_step", {
      request_id: "req_0003",
      step: 1,
      model: "deepseek-flash",
      content: "两个部门分别查",
      tool_calls: [{ name: "query_sql", args: { sql: "..." } }],
      input_tokens: 3000,
      output_tokens: 100,
      cached_tokens: 0,
      latency_ms: 4000,
    })
    .emit("tool_step", {
      request_id: "req_0003",
      step: 1,
      tool: "query_sql",
      args: { sql: "..." },
      ok: true,
      error: null,
      output_preview: "",
      output_chars: 0,
      latency_ms: 100,
    })
    .emit("metrics_updated", {
      request_id: "req_0003",
      path: "fast_fallback",
      fallback_reason: "precondition_failed",
      cost: cost({ llm_calls: 1, llm_in: 3000, llm_out: 100, total_ms: 4700, jev_calls: 1, jev_input_tokens: 400, jev_ms: 480 }),
      skill_usage: null,
      check: null,
    })
    .busy(null, "req_0003")
  const state = reduceEvents(script.events)
  const request = current(state)

  it("回退原因出现在快通道一栏的对应阶段，界面转入慢通道", () => {
    expect(current(midway).phase).toBe("slow")
    expect(conclusion(midway)).toMatchObject({ tone: "running", headline: "正在从头想一遍……" })
    const rows = stageRows(request, slowReference(state, request))
    expect(rows[0].fast.map((i) => i.kind)).toEqual(["match", "precondition", "precondition", "fallback"])
    expect(rows[2].slow.map((r) => r.step)).toEqual([1])
  })

  it("慢通道展示的是这条请求自己的步骤，快通道只计自己那部分", () => {
    expect(slowReference(state, request)).toMatchObject({ own: true, number: 1 })
    expect(fastTotals(request)).toEqual({ ms: 600, tokens: 400 })
    expect(conclusion(state)).toEqual({
      tone: "result",
      headline: "经验不适用（前提不满足），改为从头想一遍",
      detail: "从头想了 1 轮，这次一共用了 4.7 秒、3,500 token。",
    })
  })
})

describe("修复：技能升级到 v2", () => {
  const script = new EventScript()
  coldStart(script).learn()
  fastHit(script, "req_0002")
  repair(script, "req_0002")
  const state = reduceEvents(script.events)
  const request = current(state)

  it("工坊事件记录 operation、回归阶段和升级结果，结论条报告升级", () => {
    expect(request.id).toBe("req_0002")
    expect(request.forge).toMatchObject({
      status: "done",
      operation: "repair",
      stage: "regression",
      outcome: "upgraded",
      skill: { name: "monthly_dept_sales_table", version: 2 },
      learnMs: 90000,
    })
    expect(forgeSentence(request)).toBe("已修复技能 monthly_dept_sales_table，升级到 v2。")
  })
})

describe("反问：问题和回答出现在对应通道", () => {
  it("快通道缺参数时在取数阶段反问，回答后重新填参数并命中", () => {
    const { script, asking } = clarifiedHit(new EventScript(), "req_0002")
    const waiting = reduceEvents(script.events.slice(0, asking))
    expect(current(waiting).clarifications).toEqual([
      {
        source: "fast_path",
        question: "请补充以下信息：dept（部门），可选：华东、华南、华北、西南。",
        params: ["dept"],
        answer: null,
        superfluous: null,
      },
    ])
    expect(conclusion(waiting)).toMatchObject({ tone: "running", headline: "等待回答反问……" })

    const state = reduceEvents(script.events)
    const request = current(state)
    expect(request.clarifications[0]).toMatchObject({ answer: "华东", superfluous: false })
    // 重新填参数时同名参数以后一次为准，不重复
    expect(request.fast!.params.map((p) => [p.name, p.value])).toEqual([
      ["month", "2026-09"],
      ["dept", "华东"],
    ])
    const rows = stageRows(request, slowReference(state, request))
    expect(rows[2].fast.map((i) => i.kind)).toEqual(["clarification", "params", "script"])
    expect(conclusion(state)).toEqual({
      tone: "result",
      headline: "凭经验直接办完成",
      detail: "凭经验直接办用了 3.4 秒、1,290 token。还没有同类请求从头想一遍的计量，不做对比。途中反问了 1 次。",
    })
  })

  it("等演示者回答的时间不算进耗时：耗时卡片另注等待，节省条按扣除后的耗时对比", () => {
    const script = new EventScript()
    coldStart(script).learn()
    clarifiedHit(script, "req_0002", "monthly_dept_sales_table", 18_000)
    const state = reduceEvents(script.events)
    const request = current(state)

    const saved = savings(request, slowReference(state, request))!
    expect(saved.fast.ms).toBe(3400)
    expect(Math.round(saved.timeSaved * 100)).toBe(90)
    expect(meterCards(request)![2]).toEqual({
      label: "耗时",
      value: "3.4s",
      sub: "Jev 1.3s · 工具 0.0s",
      note: "另等待用户 18.0 秒",
    })
  })

  it("没有等待时耗时卡片不带附注", () => {
    const state = reduceEvents(clarifiedHit(new EventScript(), "req_0002").script.events)
    expect(meterCards(current(state))![2]).not.toHaveProperty("note")
  })

  it("慢通道的 ask_user 一轮归到理解请求阶段，并对上回答", () => {
    const state = reduceEvents(slowClarified(new EventScript(), "req_0001").events)
    const request = current(state)
    expect(request.slow.map((r) => [r.step, r.stage])).toEqual([
      [1, "understand"],
      [2, "understand"],
      [3, "produce"],
    ])
    expect(slowClarification(request, "请问是哪个部门？")).toMatchObject({ source: "slow_path", answer: "华东" })
    expect(conclusion(state).detail).toBe("从头想了 3 轮，用了 9.0 秒、6,200 token。途中反问了 1 次。")
  })
})

describe("暂存清单：先列出打算做的事，核对后提交或丢弃", () => {
  const summaries = [
    "把工单 T-1003 分派给售后组，状态改为处理中",
    "把工单 T-1007 分派给售后组，状态改为处理中",
    "给 sun.li@example.com 发通知「物流类工单分派通知」",
  ]

  it("D4 通过：暂存的 3 项在产出结果阶段列出，并标为已提交", () => {
    const script = ticketDispatch(new EventScript(), "req_0002", 0.9)
    const staged = script.events.findIndex((e) => e.type === "effects_staged")
    const waiting = current(reduceEvents(script.events.slice(0, staged + 1)))
    expect(waiting.fast!.effects).toMatchObject({ status: "staged", ok: null })
    expect(waiting.fast!.effects!.items.map((e) => e.summary)).toEqual(summaries)

    const state = reduceEvents(script.events)
    const request = current(state)
    expect(request.fast!.effects).toMatchObject({ status: "committed", ok: true, reason: null })
    const rows = stageRows(request, slowReference(state, request))
    expect(rows[3].fast.map((i) => i.kind)).toEqual(["summary", "effects"])
    expect(conclusion(state).detail).toBe("凭经验直接办用了 2.0 秒、300 token。还没有同类请求从头想一遍的计量，不做对比。D4 核对通过后执行了 3 项操作。")
  })

  it("D4 不通过：暂存清单标为已丢弃，界面转入慢通道", () => {
    const state = reduceEvents(ticketDispatch(new EventScript(), "req_0002", 0.3).events)
    const request = current(state)
    expect(request.phase).toBe("slow")
    expect(request.fast!.effects).toMatchObject({ status: "discarded", reason: "verify_failed", ok: null })
    expect(request.fast!.effects!.items).toHaveLength(3)
    const rows = stageRows(request, slowReference(state, request))
    expect(rows[3].fast.map((i) => i.kind)).toEqual(["summary", "effects"])
    expect(rows[4].fast.map((i) => i.kind)).toEqual(["verify", "fallback"])
  })
})

describe("等待回答的反问：界面知道系统停在哪儿", () => {
  it("快通道反问时记下问题和缺的参数，回答后清掉", () => {
    const { script, asking } = clarifiedHit(new EventScript(), "req_0002")
    const waiting = reduceEvents(script.events.slice(0, asking))
    expect(waiting.awaiting).toEqual({
      requestId: "req_0002",
      source: "fast_path",
      question: "请补充以下信息：dept（部门），可选：华东、华南、华北、西南。",
      params: ["dept"],
    })
    expect(waiting.busy).toEqual({ busy: true, activity: "request" })
    expect(reduceEvents(script.events.slice(0, asking + 1)).awaiting).toBeNull()
  })

  it("慢通道 ask_user 的反问同样等待回答", () => {
    const script = slowClarified(new EventScript(), "req_0001")
    const asked = script.events.findIndex((e) => e.type === "clarification_asked")
    expect(reduceEvents(script.events.slice(0, asked + 1)).awaiting).toMatchObject({
      source: "slow_path",
      question: "请问是哪个部门？",
      params: [],
    })
    expect(reduceEvents(script.events.slice(0, asked + 2)).awaiting).toBeNull()
  })

  it("不回答或超时：快通道按缺少必要信息回退，反问随之结束", () => {
    const { script, asking } = clarifiedHit(new EventScript(), "req_0002")
    const cancelled = new EventScript()
    script.events.slice(0, asking).forEach((e) => cancelled.emit(e.type, e.data as never))
    cancelled.emit("fallback", {
      request_id: "req_0002",
      reason: "param_missing",
      detail: "没有拿到回答",
      skill: "monthly_dept_sales_table",
      skill_status: "active",
      skill_disabled: false,
    })
    const state = reduceEvents(cancelled.events)
    expect(state.awaiting).toBeNull()
    expect(current(state).phase).toBe("slow")
    expect(current(state).clarifications[0].answer).toBeNull()
  })

  it("请求异常结束时反问也随之结束", () => {
    const { script, asking } = clarifiedHit(new EventScript(), "req_0002")
    const failed = new EventScript()
    script.events.slice(0, asking).forEach((e) => failed.emit(e.type, e.data as never))
    failed.busy(null, "req_0002", "ClarificationError: 取消")
    const state = reduceEvents(failed.events)
    expect(state.awaiting).toBeNull()
    expect(state.busy.busy).toBe(false)
  })
})

describe("环境变化与重置", () => {
  const learned = new EventScript()
  coldStart(learned).learn()
  learned.emit("env_changed", {
    scenario: "s1",
    change_id: "rename_amount",
    title: "把订单表的 amount 字段改名为 total_amount",
    description: "orders 表的金额字段 amount 改名为 total_amount，指标口径同步更新；数据本身不变。",
    changed: true,
  })

  it("环境变化记在第几条请求之后，结论条先说环境变了", () => {
    const state = reduceEvents(learned.events)
    expect(state.envChanges).toEqual([
      {
        scenario: "s1",
        changeId: "rename_amount",
        title: "把订单表的 amount 字段改名为 total_amount",
        description: "orders 表的金额字段 amount 改名为 total_amount，指标口径同步更新；数据本身不变。",
        changed: true,
        afterRequests: 1,
      },
    ])
    expect(conclusion(state)).toMatchObject({ tone: "result", headline: "环境变了：把订单表的 amount 字段改名为 total_amount" })

    const next = new EventScript()
    learned.events.forEach((e) => next.emit(e.type, e.data as never))
    next.busy("request").emit("request_received", { request_id: "req_0002", text: "统计华北区7月的销售额，做成表格", scenario: "s1" })
    expect(conclusion(reduceEvents(next.events)).headline).toBe("收到请求……")
  })

  it("demo_reset 让界面回到初始状态，连接保持，之后的事件照常归约", () => {
    const reset = new EventScript()
    learned.events.forEach((e) => reset.emit(e.type, e.data as never))
    reset.emit("demo_reset", { archived_to: "runtime/demo-archive/20261021-093000" })
    const opened = demoReducer(initialDemoState, { kind: "opened" })
    const state = reduceEvents(reset.events, opened)
    expect(state).toMatchObject({ connected: true, requests: [], envChanges: [], awaiting: null, resets: 1 })
    expect(state.busy).toEqual({ busy: false, activity: null })
    expect(state.lastType).toBe("demo_reset")

    fastHit(reset, "req_0003")
    expect(reduceEvents(reset.events, opened).requests.map((r) => r.id)).toEqual(["req_0003"])
  })
})
describe("费用：每条请求、学习与本场累计", () => {
  it("金额统一为 ¥ 加足够的小数位，不会显示成 ¥0.00", () => {
    expect(formatCny(0)).toBe("¥0")
    expect(formatCny(0.0213)).toBe("¥0.0213")
    expect(formatCny(0.0000536)).toBe("¥0.000054")
    expect(formatCny(0.0004)).toBe("¥0.0004")
    expect(formatCny(1.6)).toBe("¥1.60")
    for (const value of [0.001, 0.00001, 0.0000012]) expect(formatCny(value)).not.toMatch(/^¥0\.0+$/)
  })

  it("慢通道请求的计量卡片显示费用，拆成大模型和 Jev", () => {
    const script = new EventScript()
    coldStart(script)
    expect(meterCards(current(reduceEvents(script.events)))![0]).toEqual({
      label: "费用",
      value: "¥0.0213",
      sub: "大模型 ¥0.0213 · Jev ¥0",
      wide: true,
    })
  })

  it("本场累计含全部请求和学习；学习进行中还不计", () => {
    const script = new EventScript()
    const learning = coldStart(script)
    expect(sessionCost(reduceEvents(script.events))).toEqual({ requests: 0.0213, learning: 0, total: 0.0213 })
    learning.learn()
    fastHit(script)
    const total = sessionCost(reduceEvents(script.events))
    expect(total.requests).toBeCloseTo(0.0213 + 0.0030536)
    expect(total.learning).toBeCloseTo(0.1651)
    expect(total.total).toBeCloseTo(0.0213 + 0.0030536 + 0.1651)
  })

  it("修复的学习费用也算进本场累计", () => {
    const script = new EventScript()
    coldStart(script).learn()
    fastHit(script, "req_0002")
    repair(script, "req_0002")
    expect(sessionCost(reduceEvents(script.events)).learning).toBeCloseTo(0.1651 + 0.12)
  })

  it("重置演示后本场累计清零", () => {
    const script = new EventScript()
    coldStart(script).learn()
    script.emit("demo_reset", { archived_to: "runtime/demo-archive/20261021-093000" })
    expect(sessionCost(reduceEvents(script.events))).toEqual({ requests: 0, learning: 0, total: 0 })
    fastHit(script, "req_0002")
    expect(sessionCost(reduceEvents(script.events)).total).toBeCloseTo(0.0030536)
  })
})

describe("事件流的健壮性", () => {
  it("重复或倒序的序号被忽略", () => {
    const script = new EventScript()
    fastHit(script, "req_0001")
    const once = reduceEvents(script.events)
    expect(reduceEvents(script.events, once)).toBe(once)
  })

  it("坏报文只记录错误，不改变界面状态", () => {
    const state = demoReducer(initialDemoState, { kind: "raw", raw: "not json" })
    expect(state.requests).toEqual([])
    expect(state.streamError).not.toBeNull()
    const unknown = demoReducer(initialDemoState, {
      kind: "raw",
      raw: JSON.stringify({ seq: 1, ts: "t", type: "nope", data: {} }),
    })
    expect(unknown.lastSeq).toBe(0)
  })

  it("合法报文经解析后归约", () => {
    const script = new EventScript().busy("request")
    const state = demoReducer(initialDemoState, { kind: "raw", raw: JSON.stringify(script.events[0]) })
    expect(state.busy).toEqual({ busy: true, activity: "request" })
  })

  it("重新连上时清空状态，等待服务补发历史", () => {
    const script = new EventScript()
    fastHit(script, "req_0001")
    const state = demoReducer(reduceEvents(script.events), { kind: "opened" })
    expect(state).toEqual({ ...initialDemoState, connected: true })
  })

  it("请求异常结束时结论条报告错误", () => {
    const script = new EventScript()
    script.busy("request").emit("request_received", { request_id: "req_0001", text: "x", scenario: null })
    script.busy(null, "req_0001", "LLMError: timeout")
    const state = reduceEvents(script.events)
    expect(current(state).phase).toBe("done")
    expect(conclusion(state)).toEqual({ tone: "result", headline: "这次处理出错了", detail: "LLMError: timeout" })
  })

  it("还没有请求时给出引导文案", () => {
    expect(conclusion(initialDemoState).tone).toBe("idle")
  })
})

describe("入口裁剪：D7 判定与裁剪记录", () => {
  const id = "req_0001"
  function pruned(): EventScript {
    const script = new EventScript()
    script.busy("request").emit("request_received", { request_id: id, text: "列出华东区9月的全部订单明细", scenario: null })
    script.emit("llm_step", {
      request_id: id,
      step: 1,
      model: "deepseek-flash",
      content: null,
      tool_calls: [{ name: "query_sql", args: { sql: "SELECT ..." } }],
      input_tokens: 1000,
      output_tokens: 50,
      cached_tokens: 0,
      latency_ms: 100,
    })
    script.emit("decision_made", decision(id, "D7.tool.admission", "D7", { yes: 0.05 }, "no", 0.3, 250))
    script.emit("decision_made", decision(id, "D7.tool.admission", "D7", { yes: 0.9 }, "yes", 0.3, 250))
    script.emit("context_pruned", {
      request_id: id,
      step: 1,
      tool: "query_sql",
      original_chars: 6456,
      pruned_chars: 1401,
      original_tokens: 1698,
      pruned_tokens: 448,
      saved_tokens: 1250,
      chunks: 3,
      asked: 2,
      archived: [{ blob_id: "blob_1", first_line: 1, last_line: 55, lines: 55, chars: 4024 }],
      folded_lines: 58,
      forced_lines: 1,
    })
    script.emit("tool_step", {
      request_id: id,
      step: 1,
      tool: "query_sql",
      args: { sql: "SELECT ..." },
      ok: true,
      error: null,
      output_preview: "[已存档 #blob_1：…]",
      output_chars: 1401,
      latency_ms: 20,
    })
    script.emit("llm_step", {
      request_id: id,
      step: 2,
      model: "deepseek-flash",
      content: null,
      tool_calls: [{ name: "expand", args: { blob_id: "blob_1" } }],
      input_tokens: 1500,
      output_tokens: 50,
      cached_tokens: 0,
      latency_ms: 100,
    })
    script.emit("tool_step", {
      request_id: id,
      step: 2,
      tool: "expand",
      args: { blob_id: "blob_1" },
      ok: true,
      error: null,
      output_preview: "...",
      output_chars: 4024,
      latency_ms: 0,
    })
    return script
  }

  it("裁剪记录挂在请求上，D7 不进快通道一栏", () => {
    const request = current(reduceEvents(pruned().events))
    expect(request.fast).toBeNull()
    expect(request.phase).toBe("slow")
    expect(request.pruning.map((p) => [p.step, p.tool, p.saved_tokens])).toEqual([[1, "query_sql", 1250]])
    expect(request.slow[0].calls[0]).toMatchObject({ name: "query_sql", ok: true })
  })

  it("计量合计节省的 token，并标出取回次数", () => {
    const request = current(reduceEvents(pruned().events))
    const summary = pruningSummary(request)
    expect(summary).toEqual({ outputs: 1, asked: 2, savedTokens: 1250, archived: 1, folded: 58, expanded: 1 })
    expect(pruningSentence(summary!)).toBe(
      "入口裁剪：1 次工具输出少进上下文 ≈1,250 token（存档 1 段 · 折叠重复 58 行 · 取回 1 次）",
    )
    expect(prunedLabel(request.pruning[0])).toBe("入口裁剪：少 ≈1,250 token · 存档 1 段 · 折叠重复 58 行 · 保留报错 1 行")
  })

  it("Jev 判定每块都要保留时，说明问过了、原样保留", () => {
    const event = pruned().events.find((e) => e.type === "context_pruned")
    if (event?.type !== "context_pruned") throw new Error("没有 context_pruned")
    const kept = { ...event.data, archived: [], folded_lines: 0, forced_lines: 0, saved_tokens: 0 }
    expect(prunedLabel(kept)).toBe("入口裁剪：Jev 看了 2 块，都和任务有关，原样保留")
    const summary = { outputs: 1, asked: 2, savedTokens: 0, archived: 0, folded: 0, expanded: 0 }
    expect(pruningSentence(summary)).toBe("入口裁剪：Jev 看了 2 块，都和任务有关，原样保留，这次没有省下 token")
  })

  it("没有裁剪时计量里不出现入口裁剪", () => {
    const script = new EventScript()
    coldStart(script)
    expect(pruningSummary(current(reduceEvents(script.events)))).toBeNull()
  })
})
