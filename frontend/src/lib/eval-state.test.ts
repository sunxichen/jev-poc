import { describe, expect, it } from "vitest"

import { reduceEvents } from "@/lib/demo-state"
import type { EvalLaneSummaryData, EvalProgressData, EvalSummaryData } from "@/lib/events.generated"
import { evalFromSnapshot, type EvalLane } from "@/lib/eval-state"
import { AXIS_LABELS, caseRows, curve, formatTick, hitSplit, recovery, recoveryText, statusLine, summaryRows } from "@/lib/eval-view"
import { EventScript } from "@/test/fixtures"

const RUN = "s1-smoke-n4-20261021-093000"

function laneSummary(partial: Partial<EvalLaneSummaryData> = {}): EvalLaneSummaryData {
  return {
    cases: 1,
    checked: 1,
    passed: 1,
    success_rate: 1,
    same_kind: 0,
    same_kind_hits: 0,
    hit_rate: null,
    hit_rate_after_cold_start: null,
    fast_hits: 0,
    mismatches: 0,
    mismatch_rate: null,
    fallbacks: 0,
    fallback_rate: null,
    traps: 0,
    traps_rejected: 0,
    trap_rejection_rate: null,
    mean_llm_tokens: 10000,
    mean_ms: 30000,
    mean_cny: 0.01,
    forge_runs: 0,
    ...partial,
  }
}

/** 一组做完第 `index` 条；`cny` 等是到这一条为止的累计值。 */
function progress(
  lane: EvalLane,
  index: number,
  cumulative: { cny: number; llm_tokens?: number; ms?: number; learning_cny?: number; learning_ms?: number },
  extra: Partial<EvalProgressData> = {},
): EvalProgressData {
  return {
    run_id: RUN,
    lane,
    done: index,
    total: 4,
    index,
    case_id: `c${index}`,
    scenario: "s1",
    kind: "normal",
    request: `请求 ${index}`,
    path: lane === "fast" && index > 1 ? "fast_hit" : "slow",
    fallback_reason: null,
    verdict: "pass",
    reasons: [],
    skill: null,
    skill_version: null,
    error: null,
    env_changes_before: [],
    cost: { llm_tokens: 1000, llm_cached_tokens: 0, jev_input_tokens: 0, ms: 1000, cny: 0.01 },
    forge: null,
    cumulative: {
      cny: cumulative.cny,
      llm_tokens: cumulative.llm_tokens ?? Math.round(cumulative.cny * 1_000_000),
      ms: cumulative.ms ?? Math.round(cumulative.cny * 1_000_000),
      jev_input_tokens: 0,
      learning_cny: cumulative.learning_cny ?? 0,
      learning_llm_tokens: 0,
      learning_ms: cumulative.learning_ms ?? 0,
    },
    summary: laneSummary({ cases: index, checked: index, passed: index }),
    ...extra,
  }
}

function started(script: EventScript, runId = RUN, total = 4) {
  return script.emit("eval_started", {
    run_id: runId,
    eval_set: "s1-smoke",
    total,
    lanes: ["fast", "baseline"],
    kinds: { normal: total },
    env_changes: [],
    limit: total,
  })
}

// 快通道组第 1 条学习花了很多，之后命中便宜；基线组每条 0.03
const FAST = [0.05, 0.07, 0.08, 0.09]
const BASE = [0.03, 0.06, 0.09, 0.12]

function fullRun() {
  const script = started(new EventScript())
  FAST.forEach((cny, i) => {
    script.emit("eval_progress", progress("fast", i + 1, { cny }))
    script.emit("eval_progress", progress("baseline", i + 1, { cny: BASE[i] }))
  })
  return script
}

describe("后台评测：进度事件 → 累计曲线", () => {
  it("eval_started 后状态为运行中，两组曲线为空", () => {
    const state = reduceEvents(started(new EventScript()).events).eval
    expect(state.status).toBe("running")
    expect(state.run?.run_id).toBe(RUN)
    expect(curve(state, "cny")).toEqual([])
    expect(statusLine(state)).toBe("运行中 · HabitAgent 0/4 · 原 Agent Loop 0/4")
  })

  it("每条进度按用例序号落到曲线上，两组按序号配对", () => {
    const state = reduceEvents(fullRun().events).eval
    expect(curve(state, "cny")).toEqual([
      { index: 1, fast: 0.05, baseline: 0.03, learning: null },
      { index: 2, fast: 0.07, baseline: 0.06, learning: null },
      { index: 3, fast: 0.08, baseline: 0.09, learning: null },
      { index: 4, fast: 0.09, baseline: 0.12, learning: null },
    ])
    expect(curve(state, "llm_tokens")[0]).toEqual({ index: 1, fast: 50000, baseline: 30000, learning: null })
  })

  it("一组跑在前面时另一组的点留空", () => {
    const script = started(new EventScript())
      .emit("eval_progress", progress("fast", 1, { cny: 0.05 }))
      .emit("eval_progress", progress("fast", 2, { cny: 0.06 }))
      .emit("eval_progress", progress("baseline", 1, { cny: 0.03 }))
    const state = reduceEvents(script.events).eval
    expect(curve(state, "cny")).toEqual([
      { index: 1, fast: 0.05, baseline: 0.03, learning: null },
      { index: 2, fast: 0.06, baseline: null, learning: null },
    ])
    expect(statusLine(state)).toBe("运行中 · HabitAgent 2/4 · 原 Agent Loop 1/4")
  })

  it("默认只画请求账，学习那条打记号；含学习时叠上学习账", () => {
    const forge = { operation: "distill", outcome: "admitted", skill: "s1_report", version: 1, llm_tokens: 40000, jev_input_tokens: 900, ms: 60000, cny: 0.04 } as const
    const script = started(new EventScript())
      .emit("eval_progress", progress("fast", 1, { cny: 0.05, learning_cny: 0.04 }, { forge }))
      .emit("eval_progress", progress("baseline", 1, { cny: 0.03 }))
    const state = reduceEvents(script.events).eval
    const [requestOnly] = curve(state, "cny")
    expect(requestOnly.fast).toBeCloseTo(0.01)
    expect(requestOnly).toMatchObject({ baseline: 0.03, learning: forge })
    expect(curve(state, "cny", true)[0]).toMatchObject({ fast: 0.05, baseline: 0.03, learning: forge })
  })

  it("别的运行的进度和重复的进度不改变曲线", () => {
    const script = started(new EventScript())
      .emit("eval_progress", progress("fast", 1, { cny: 0.05 }))
      .emit("eval_progress", progress("fast", 1, { cny: 0.05 }))
      .emit("eval_progress", { ...progress("baseline", 1, { cny: 0.03 }), run_id: "other" })
      .emit("eval_finished", { run_id: "other", status: "failed", error: "x", summary: null })
    const state = reduceEvents(script.events).eval
    expect(state.status).toBe("running")
    expect(state.progress.fast).toHaveLength(1)
    expect(state.progress.baseline).toHaveLength(0)
  })

  it("新的 eval_started 换成新的运行；演示重置不清掉评测", () => {
    const script = fullRun().emit("demo_reset", { archived_to: null })
    expect(reduceEvents(script.events).eval.progress.fast).toHaveLength(4)
    started(script, "second", 2)
    const state = reduceEvents(script.events).eval
    expect(state.run?.run_id).toBe("second")
    expect(state.progress.fast).toHaveLength(0)
  })
})

describe("后台评测：学习投入回收点", () => {
  it("请求账累计节省首次超过学习投入的那一条是回收点", () => {
    // 学习 0.04 在第 1 条；请求账：HabitAgent 0.03 0.035 0.04 0.045，原 Loop 0.03 0.06 0.09 0.12
    // 节省 0 0.025 0.05 0.075 → 第 3 条首次超过 0.04
    const script = started(new EventScript())
    ;[0.07, 0.075, 0.08, 0.085].forEach((cny, i) => {
      const hit = i > 0 ? { cost: { llm_tokens: 0, llm_cached_tokens: 0, jev_input_tokens: 300, ms: 500, cny: 0.005 } } : {}
      script.emit("eval_progress", progress("fast", i + 1, { cny, learning_cny: 0.04 }, hit))
      script.emit("eval_progress", progress("baseline", i + 1, { cny: 0.03 * (i + 1) }, { cost: { llm_tokens: 1000, llm_cached_tokens: 0, jev_input_tokens: 0, ms: 1000, cny: 0.03 } }))
    })
    const state = reduceEvents(script.events).eval
    const point = recovery(state, "cny")
    expect(point).toMatchObject({ index: 3, staysRecovered: true, paired: 4, total: 4, final: false, at: 4, hitsToRecover: null })
    expect(point.learning).toBeCloseTo(0.04)
    expect(point.savings).toBeCloseTo(0.075)
    expect(point.meanHitSaving).toBeCloseTo(0.025)
    const text = recoveryText(point, "cny")
    expect(text).toMatchObject({ reached: true, headline: "第 3 条收回" })
    expect(text.facts).toEqual(["学习投入 ¥0.0400", "请求账累计节省 ¥0.0750（到第 4 条）"])
    expect(text.projection).toBe("已收回，请求账多省 ¥0.0350")
  })

  it("与旧的回本点（含学习的累计首次低于原 Loop）结果相同", () => {
    const state = reduceEvents(fullRun().events).eval
    for (const axis of ["cny", "llm_tokens", "ms"] as const) {
      const old = curve(state, axis, true).find((p) => p.fast! < p.baseline!)?.index ?? null
      expect(recovery(state, axis).index).toBe(old)
    }
    expect(recovery(state, "cny")).toMatchObject({ index: 3, staysRecovered: true })
  })

  it("只比较两组都完成的序号：原 Loop 还没做到时不提前判收回", () => {
    const script = started(new EventScript())
      .emit("eval_progress", progress("fast", 1, { cny: 0.05 }))
      .emit("eval_progress", progress("baseline", 1, { cny: 0.03 }))
      .emit("eval_progress", progress("fast", 2, { cny: 0.051 }))
    const point = recovery(reduceEvents(script.events).eval, "cny")
    expect(point.index).toBeNull()
    expect(point.paired).toBe(1)
    expect(recoveryText(point, "cny")).toMatchObject({
      reached: false,
      headline: "尚未收回",
      detail: "已对比 1 / 4 条，请求账上省下的还不够抵学习投入。",
    })
  })

  it("一条都没配对时提示等两组完成第 1 条", () => {
    const state = reduceEvents(started(new EventScript()).events).eval
    const text = recoveryText(recovery(state, "cny"), "cny")
    expect(text).toMatchObject({ detail: "两组都完成第 1 条后开始对比。", facts: [], projection: null })
  })

  it("跑完仍没收回：给出学习投入、累计节省，并按命中平均节省推算还要多少条", () => {
    // 学习 0.04；请求账 HabitAgent 0.01 0.012，原 Loop 0.01 0.02 → 节省 0.008；
    // 命中第 2 条省 0.01 - 0.002 = 0.008 → 缺口 0.032 / 0.008 = 4 条
    const script = started(new EventScript(), RUN, 2)
      .emit("eval_progress", progress("fast", 1, { cny: 0.05, learning_cny: 0.04 }))
      .emit("eval_progress", progress("baseline", 1, { cny: 0.01 }))
      .emit(
        "eval_progress",
        progress("fast", 2, { cny: 0.052, learning_cny: 0.04 }, { cost: { llm_tokens: 0, llm_cached_tokens: 0, jev_input_tokens: 300, ms: 500, cny: 0.002 } }),
      )
      .emit("eval_progress", progress("baseline", 2, { cny: 0.02 }))
      .emit("eval_finished", { run_id: RUN, status: "finished", error: null, summary: null })
    const point = recovery(reduceEvents(script.events).eval, "cny")
    expect(point).toMatchObject({ index: null, staysRecovered: null, paired: 2, total: 2, final: true, hitsToRecover: 4 })
    const text = recoveryText(point, "cny")
    expect(text).toMatchObject({ reached: false, headline: "2 条内未收回", detail: "请求账上省下的还不够抵学习投入。" })
    expect(text.facts).toEqual(["学习投入 ¥0.0400", "请求账累计节省 ¥0.0080（到第 2 条）"])
    expect(text.projection).toBe("推算：命中平均每条省 ¥0.0080，还要约 4 条命中")
  })

  it("命中没有节省时说推算不出", () => {
    const script = started(new EventScript(), RUN, 2)
      .emit("eval_progress", progress("fast", 1, { cny: 0.05, ms: 70000, learning_ms: 60000 }))
      .emit("eval_progress", progress("baseline", 1, { cny: 0.01, ms: 10000 }))
      .emit("eval_progress", progress("fast", 2, { cny: 0.06, ms: 71000, learning_ms: 60000 }))
      .emit("eval_progress", progress("baseline", 2, { cny: 0.02, ms: 11000 }))
    const point = recovery(reduceEvents(script.events).eval, "ms")
    expect(point).toMatchObject({ index: null, meanHitSaving: 0, hitsToRecover: null })
    expect(recoveryText(point, "ms").projection).toBe("推算不出：命中没有省下这一项")
  })

  it("收回后又跌回时如实说明", () => {
    const script = started(new EventScript(), RUN, 3)
    ;[
      [0.03, 0.03],
      [0.05, 0.06],
      [0.1, 0.09],
    ].forEach(([fast, base], i) => {
      script.emit("eval_progress", progress("fast", i + 1, { cny: fast }))
      script.emit("eval_progress", progress("baseline", i + 1, { cny: base }))
    })
    const point = recovery(reduceEvents(script.events).eval, "cny")
    expect(point.index).toBe(2)
    expect(point.staysRecovered).toBe(false)
    expect(recoveryText(point, "cny").detail).toBe("这一条首次收回，之后请求账的节省又少于学习投入。")
  })

  it("按口径分别判定：费用收回不代表耗时收回", () => {
    const script = started(new EventScript(), RUN, 1)
      .emit("eval_progress", progress("fast", 1, { cny: 0.01, ms: 90000 }))
      .emit("eval_progress", progress("baseline", 1, { cny: 0.02, ms: 30000 }))
    const state = reduceEvents(script.events).eval
    expect(recovery(state, "cny").index).toBe(1)
    expect(recovery(state, "ms").index).toBeNull()
  })
})

const SUMMARY: EvalSummaryData = {
  lanes: [
    {
      lane: "fast",
      summary: laneSummary({ cases: 4, checked: 4, passed: 4, same_kind: 3, same_kind_hits: 2, hit_rate: 2 / 3, fast_hits: 2, mismatch_rate: 0 }),
      total: { cny: 0.09, llm_tokens: 90000, ms: 90000, jev_input_tokens: 500, learning_cny: 0.04, learning_llm_tokens: 40000, learning_ms: 60000 },
    },
    {
      lane: "baseline",
      summary: laneSummary({ cases: 4, checked: 4, passed: 3, success_rate: 0.75 }),
      total: { cny: 0.12, llm_tokens: 120000, ms: 120000, jev_input_tokens: 0, learning_cny: 0, learning_llm_tokens: 0, learning_ms: 0 },
    },
  ],
  break_even: { cny: 3, llm_tokens: 3, ms: 3 },
  stays_below: { cny: true, llm_tokens: true, ms: true },
  hit_latency_ratio: 0.1,
  hit_token_ratio: 0.12,
  hit_token_ratio_with_jev: 0.13,
  targets: [
    { metric: "hit_rate", title: "同类请求快通道命中率", target: "≥ 60%", actual: 2 / 3, baseline: null, met: true },
    { metric: "mismatch_rate", title: "误匹配率", target: "≤ 2%", actual: 0, baseline: null, met: true },
    { metric: "trap_rejection_rate", title: "陷阱拒绝率", target: "≥ 90%", actual: null, baseline: null, met: null },
  ],
}

describe("后台评测：汇总表与读回的运行", () => {
  it("结束后汇总表取报告摘要，对照 DESIGN 2.3 的目标", () => {
    const script = fullRun().emit("eval_finished", { run_id: RUN, status: "finished", error: null, summary: SUMMARY })
    const state = reduceEvents(script.events).eval
    expect(statusLine(state)).toBe("已完成 · s1-smoke · 4 条")
    const rows = Object.fromEntries(summaryRows(state).map((r) => [r.key, r]))
    expect(rows.hit_rate).toMatchObject({ target: "≥ 60%", fast: "66.7%（2/3）", verdict: "达标" })
    expect(rows.mismatch_rate).toMatchObject({ fast: "0.0%（0/2）", verdict: "达标" })
    expect(rows.trap_rejection_rate.verdict).toBe("—")
    expect(rows.success_rate).toMatchObject({ fast: "100.0%（4/4）", baseline: "75.0%（3/4）" })
    expect(rows.hit_token_ratio.fast).toBe("12.0%")
    expect(rows.request_account).toMatchObject({ title: "请求账：费用 · 耗时", fast: "¥0.0500 · 30.0 秒", baseline: "¥0.1200 · 2.0 分钟" })
    expect(rows.learning_account).toMatchObject({ title: "学习账：费用 · 耗时", fast: "¥0.0400 · 1.0 分钟", baseline: "不学习" })
    expect(summaryRows(state).some((r) => r.title.includes("其中学习"))).toBe(false)
    expect(rows.mean_cny).toMatchObject({ title: "单次成本：平均费用（元）", fast: "¥0.0100" })
    expect(AXIS_LABELS.cny).toBe("估算费用（元）")
    expect(formatTick("cny", 0.25)).toBe("¥0.25")
  })

  it("单次耗时按 HabitAgent 是否命中拆成两行，原有 Agent Loop 取同样的序号", () => {
    const cost = (ms: number) => ({ llm_tokens: 1000, llm_cached_tokens: 0, jev_input_tokens: 0, ms, cny: 0.01 })
    const script = started(new EventScript())
    // HabitAgent 第 1 条走慢通道、第 2、3 条命中、第 4 条退回；原 Loop 只做到第 3 条
    const fastMs = [5000, 1000, 2000, 6000]
    const baseMs = [4000, 4000, 6000]
    fastMs.forEach((ms, i) => {
      const extra = { cost: cost(ms), path: (i === 1 || i === 2 ? "fast_hit" : i === 3 ? "fast_fallback" : "slow") as EvalProgressData["path"] }
      script.emit("eval_progress", progress("fast", i + 1, { cny: 0.01 * (i + 1) }, extra))
    })
    baseMs.forEach((ms, i) => script.emit("eval_progress", progress("baseline", i + 1, { cny: 0.01 * (i + 1) }, { cost: cost(ms) })))
    const state = reduceEvents(script.events).eval
    expect(hitSplit(state, true)).toEqual({ cases: 2, fast: 1500, baseline: 5000 })
    expect(hitSplit(state, false)).toEqual({ cases: 1, fast: 5000, baseline: 4000 })
    const rows = Object.fromEntries(summaryRows(state).map((r) => [r.key, r]))
    expect(rows.mean_ms_hit).toMatchObject({ title: "单次耗时：命中快通道的用例", fast: "1.5 秒（2 条）", baseline: "5.0 秒" })
    expect(rows.mean_ms_miss).toMatchObject({ title: "单次耗时：没命中、走慢通道的用例", fast: "5.0 秒（1 条）", baseline: "4.0 秒" })
    expect(hitSplit(reduceEvents(started(new EventScript()).events).eval, true)).toBeNull()
  })

  it("运行中汇总取最新一条进度，目标一栏显示运行中", () => {    const state = reduceEvents(fullRun().events).eval
    const rows = Object.fromEntries(summaryRows(state).map((r) => [r.key, r]))
    expect(rows.success_rate).toMatchObject({ fast: "100.0%（4/4）", verdict: "运行中" })
    expect(rows.hit_token_ratio.fast).toBe("结束后计算")
  })

  it("读回的运行与实时归约得到同样的曲线、回本点和逐条结果", () => {
    const script = fullRun().emit("eval_finished", { run_id: RUN, status: "finished", error: null, summary: SUMMARY })
    const live = reduceEvents(script.events).eval
    const progressItems = script.events.flatMap((e) => (e.type === "eval_progress" ? [e.data] : []))
    const loaded = evalFromSnapshot({
      started: live.run!,
      progress: [...progressItems].reverse(),
      status: "finished",
      error: null,
      summary: SUMMARY,
    })
    expect(loaded).toEqual(live)
    expect(recovery(loaded, "cny").final).toBe(true)
    expect(caseRows(loaded).map((r) => [r.index, r.fast?.path, r.baseline?.path])).toEqual([
      [1, "从头想一遍", "从头想一遍"],
      [2, "凭经验直接办", "从头想一遍"],
      [3, "凭经验直接办", "从头想一遍"],
      [4, "凭经验直接办", "从头想一遍"],
    ])
  })

  it("中途失败时状态与错误如实显示", () => {
    const script = started(new EventScript())
      .emit("eval_progress", progress("fast", 1, { cny: 0.05 }))
      .emit("eval_finished", { run_id: RUN, status: "failed", error: "RuntimeError: boom", summary: null })
    const state = reduceEvents(script.events).eval
    expect(state.status).toBe("failed")
    expect(state.error).toBe("RuntimeError: boom")
    expect(statusLine(state)).toBe("中途失败 · HabitAgent 1/4 · 原 Agent Loop 0/4")
    expect(recovery(state, "cny").final).toBe(true)
  })
})
