import { describe, expect, it } from "vitest"

import { demoReducer, initialDemoState, reduceEvents } from "@/lib/demo-state"
import { forgeStages, latestUpgrade, learnSentence, parseUnifiedDiff } from "@/lib/evolution"
import { SKILL, distill, hit, mergeRound, notWorth, repairRound, slowRequest } from "@/test/evolution-fixtures"
import { EventScript } from "@/test/fixtures"

function coldStart(script = new EventScript(), options?: Parameters<typeof distill>[2]) {
  slowRequest(script, "req_0001", "统计华东区9月的销售额，做成表格", { llm_in: 15200, llm_out: 600, total_ms: 34650 })
  return distill(script, "req_0001", options)
}

const stageSummary = (stages: ReturnType<typeof forgeStages>) => stages.map((s) => [s.label, s.status, s.detail])

describe("技能进化：归纳", () => {
  it("学习进行中：D5 判值得学，写好技能后正在重放验证", () => {
    const state = reduceEvents(coldStart(new EventScript(), { finish: false }).events)
    const [run] = state.evolution.runs
    expect(run).toMatchObject({
      requestId: "req_0001",
      requestNumber: 1,
      operation: "distill",
      target: null,
      status: "running",
      result: null,
    })
    expect(run.decisions).toEqual([
      { decisionId: "D5.trace.worth_distill", label: "值得学", picked: "yes", prob: 0.87, threshold: 0.6, passed: true },
    ])
    expect(stageSummary(forgeStages(run))).toEqual([
      ["判断要不要学", "ok", "值得学 · 把握 87%"],
      ["归纳", "ok", "写了 10,700 token · 143.0 秒"],
      ["重放验证", "running", "用原参数在沙箱里重跑，交给检查器判卷"],
      ["入库", "pending", ""],
    ])
  })

  it("学完：重放通过，v1 入库，记下学习耗时、token 和费用", () => {
    const state = reduceEvents(coldStart().events)
    const [run] = state.evolution.runs
    expect(learnSentence(run)).toBe("学习用了 150.0 秒、13,380 token、¥0.3097（不计入单次成本）")
    expect(run).toMatchObject({
      status: "done",
      outcome: "admitted",
      attempts: 1,
      learnMs: 150000,
      learnTokens: 13380,
      learnCny: 0.3096 + 0.000107,
      result: { kind: "admitted", name: SKILL, version: 1, status: "active", needsReview: false },
    })
    expect(stageSummary(forgeStages(run))).toEqual([
      ["判断要不要学", "ok", "值得学 · 把握 87%"],
      ["归纳", "ok", "写了 10,700 token · 143.0 秒"],
      ["重放验证", "ok", "检查器判 pass · 调用工具 3 次 · 1.2 秒"],
      ["入库", "ok", `${SKILL} v1 入库`],
    ])
  })

  it("第 1 次重放没过：带着错误重写，第 2 次通过后入库", () => {
    const state = reduceEvents(coldStart(new EventScript(), { replayFailsFirst: true }).events)
    const [run] = state.evolution.runs
    expect(run.steps.filter((s) => !s.ok).map((s) => [s.attempt, s.stage, s.errors])).toEqual([
      [1, "replay", ["检查器判 fail：合计不对"]],
    ])
    const stages = forgeStages(run)
    expect(stages.map((s) => [s.label, s.status, s.attempt])).toEqual([
      ["判断要不要学", "ok", null],
      ["归纳", "ok", 2],
      ["重放验证", "ok", 2],
      ["入库", "ok", null],
    ])
    expect(stages[2].detail).toBe("第 2 次 · 检查器判 pass · 调用工具 3 次 · 1.2 秒")
  })

  it("D5 判不值得学：后面的步骤跳过", () => {
    const script = new EventScript()
    slowRequest(script, "req_0001", "随便聊聊", { total_ms: 1000 })
    const state = reduceEvents(notWorth(script, "req_0001").events)
    const [run] = state.evolution.runs
    expect(run).toMatchObject({ status: "done", outcome: "not_worth", result: null })
    expect(stageSummary(forgeStages(run))).toEqual([
      ["判断要不要学", "failed", "不值得学 · 把握 20%"],
      ["归纳", "skipped", ""],
      ["重放验证", "skipped", ""],
      ["入库", "skipped", "这次只做记录，不学"],
    ])
  })
})

describe("技能进化：修复与合并", () => {
  it("修复：回归 2/2 通过，v1 升级到 v2，记下改动和已知坑", () => {
    const script = coldStart()
    hit(script, "req_0002")
    const state = reduceEvents(repairRound(script, "req_0003").events)
    expect(state.evolution.runs.map((r) => [r.requestNumber, r.operation, r.outcome])).toEqual([
      [1, "distill", "admitted"],
      [3, "repair", "upgraded"],
    ])
    const run = state.evolution.runs[1]
    expect(run).toMatchObject({
      target: SKILL,
      result: {
        kind: "upgraded",
        name: SKILL,
        fromVersion: 1,
        version: 2,
        cases: 2,
        changeSummary: "金额字段改名为 total_amount",
        pitfall: "查询前以 describe_table 的结果为准",
      },
    })
    expect(stageSummary(forgeStages(run))).toEqual([
      ["修复", "ok", "写了 10,700 token · 143.0 秒"],
      ["回归验证", "ok", "全部 2 条回归用例通过"],
      ["升级", "ok", "v1 → v2"],
    ])
    expect(latestUpgrade(state.evolution)).toEqual({ name: SKILL, fromVersion: 1, toVersion: 2, requestNumber: 3 })
  })

  it("棘轮：回归没全过，保持 v1，不出现升级", () => {
    const state = reduceEvents(repairRound(coldStart(), "req_0002", { upgraded: false }).events)
    const run = state.evolution.runs[1]
    expect(run.result).toEqual({
      kind: "rejected",
      name: SKILL,
      keptVersion: 1,
      errors: ["回归用例 1（来源 trace_0001）没通过：KeyError"],
    })
    expect(stageSummary(forgeStages(run))).toEqual([
      ["修复", "ok", "写了 10,700 token · 143.0 秒"],
      ["回归验证", "failed", "回归用例通过 1/2 条"],
      ["升级", "failed", "没通过，保持 v1 不变（棘轮）"],
    ])
    expect(latestUpgrade(state.evolution)).toBeNull()
  })

  it("合并：D6 判合并到已有技能，operation 改为 merge，升级目标技能", () => {
    const script = coldStart()
    slowRequest(script, "req_0002", "统计华南区8月的订单数，做成表格", { total_ms: 30000 })
    const state = reduceEvents(mergeRound(script, "req_0002").events)
    const run = state.evolution.runs[1]
    expect(run).toMatchObject({ operation: "merge", target: SKILL, outcome: "upgraded" })
    expect(run.decisions.map((d) => [d.label, d.picked, d.prob])).toEqual([
      ["值得学", "yes", 0.87],
      ["新建 / 合并 / 丢弃", `merge:${SKILL}`, 0.81],
    ])
    expect(stageSummary(forgeStages(run))).toEqual([
      ["判断要不要学", "ok", `值得学 · 把握 87%；合并到 ${SKILL} · 把握 81%`],
      ["合并", "ok", "写了 10,700 token · 143.0 秒"],
      ["回归验证", "ok", "全部 2 条回归用例通过"],
      ["升级", "ok", "v2 → v3"],
    ])
    expect(latestUpgrade(state.evolution)).toMatchObject({ fromVersion: 2, toVersion: 3 })
  })

  it("重置和重新连接都清空技能进化", () => {
    const script = coldStart()
    const learned = reduceEvents(script.events)
    expect(learned.evolution.runs).toHaveLength(1)
    script.emit("demo_reset", { archived_to: null })
    expect(reduceEvents(script.events).evolution.runs).toEqual([])
    expect(demoReducer(learned, { kind: "opened" }).evolution).toEqual(initialDemoState.evolution)
  })
})

describe("diff 文本解析", () => {
  it("区分文件头、片段头、增加、删除和上下文行", () => {
    const text = [
      "--- v1/run.py",
      "+++ v2/run.py",
      "@@ -1,3 +1,3 @@",
      " def run(params, sdk):",
      '-    col = "amount"',
      '+    col = "total_amount"',
      "     return col",
      "",
    ].join("\n")
    expect(parseUnifiedDiff(text)).toEqual([
      { kind: "file", text: "--- v1/run.py" },
      { kind: "file", text: "+++ v2/run.py" },
      { kind: "hunk", text: "@@ -1,3 +1,3 @@" },
      { kind: "context", text: " def run(params, sdk):" },
      { kind: "del", text: '-    col = "amount"' },
      { kind: "add", text: '+    col = "total_amount"' },
      { kind: "context", text: "     return col" },
    ])
  })

  it("空 diff 没有行", () => {
    expect(parseUnifiedDiff("")).toEqual([])
  })
})
