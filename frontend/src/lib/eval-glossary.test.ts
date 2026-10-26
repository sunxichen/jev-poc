import { describe, expect, it } from "vitest"

import type { EvalForgeData, EvalLaneSummaryData, EvalProgressData, EvalSummaryData } from "@/lib/events.generated"
import { evalFromSnapshot, type EvalLane } from "@/lib/eval-state"
import {
  CASE_KINDS,
  CASE_PATHS,
  FALLBACK_REASONS,
  FORGE_OUTCOMES,
  VERDICTS,
  caseColumnExplanation,
  caseFacts,
  cellExplanation,
  curveExplanation,
  envChangeExplanation,
  evalSetExplanation,
  kindExplanation,
  laneExplanation,
  learnExplanation,
  loadedExplanation,
  metricExplanation,
  pathExplanation,
  recoveryExplanation,
  runIdExplanation,
  scenarioExplanation,
  scenarioLabel,
  statusExplanation,
  summaryColumnExplanation,
  verdictExplanation,
  type Explanation,
} from "@/lib/eval-glossary"
import { caseRows, summaryRows, type Axis } from "@/lib/eval-view"

const RUN = "default-formal-20261022"

function laneSummary(partial: Partial<EvalLaneSummaryData> = {}): EvalLaneSummaryData {
  return {
    cases: 4,
    checked: 3,
    passed: 3,
    success_rate: 1,
    same_kind: 3,
    same_kind_hits: 2,
    hit_rate: 2 / 3,
    hit_rate_after_cold_start: 1,
    fast_hits: 2,
    mismatches: 0,
    mismatch_rate: 0,
    fallbacks: 1,
    fallback_rate: 0.33,
    traps: 1,
    traps_rejected: 1,
    trap_rejection_rate: 1,
    mean_llm_tokens: 10000,
    mean_ms: 30000,
    mean_cny: 0.01,
    forge_runs: 1,
    ...partial,
  }
}

function forge(outcome: EvalForgeData["outcome"]): EvalForgeData {
  return { operation: "distill", outcome, skill: "s1_report", version: 1, llm_tokens: 40000, jev_input_tokens: 900, ms: 60000, cny: 0.04 }
}

function item(lane: EvalLane, index: number, extra: Partial<EvalProgressData> = {}): EvalProgressData {
  return {
    run_id: RUN,
    lane,
    done: index,
    total: 4,
    index,
    case_id: `c00${index}`,
    scenario: "s1",
    kind: "normal",
    request: `请求 ${index}`,
    path: "slow",
    fallback_reason: null,
    verdict: "pass",
    reasons: [],
    skill: null,
    skill_version: null,
    error: null,
    env_changes_before: [],
    cost: { llm_tokens: 12000, llm_cached_tokens: 3000, jev_input_tokens: 700, ms: 4200, cny: 0.012 },
    forge: null,
    cumulative: {
      cny: 0.05 * index,
      llm_tokens: 20000 * index,
      ms: 30000 * index,
      jev_input_tokens: 0,
      learning_cny: lane === "fast" ? 0.04 : 0,
      learning_llm_tokens: lane === "fast" ? 40000 : 0,
      learning_ms: lane === "fast" ? 60000 : 0,
    },
    summary: laneSummary(),
    ...extra,
  }
}

const SUMMARY: EvalSummaryData = {
  lanes: [
    {
      lane: "fast",
      summary: laneSummary(),
      total: { cny: 0.09, llm_tokens: 90000, ms: 90000, jev_input_tokens: 500, learning_cny: 0.04, learning_llm_tokens: 40000, learning_ms: 60000 },
    },
    {
      lane: "baseline",
      summary: laneSummary({ hit_rate: 0, same_kind_hits: 0, fast_hits: 0, mismatch_rate: null, passed: 2, success_rate: 2 / 3, forge_runs: 0 }),
      total: { cny: 0.12, llm_tokens: 120000, ms: 120000, jev_input_tokens: 0, learning_cny: 0, learning_llm_tokens: 0, learning_ms: 0 },
    },
  ],
  break_even: { cny: 3, llm_tokens: 2, ms: null },
  stays_below: { cny: true, llm_tokens: false, ms: null },
  hit_latency_ratio: 0.35,
  hit_token_ratio: 0.03,
  hit_token_ratio_with_jev: 0.05,
  targets: [
    { metric: "hit_rate", title: "同类请求快通道命中率", target: "≥ 60%", actual: 2 / 3, baseline: null, met: true },
    { metric: "hit_latency_ratio", title: "命中请求的中位耗时 / 慢通道", target: "≤ 20%", actual: 0.35, baseline: null, met: false },
  ],
}

function loaded() {
  return evalFromSnapshot({
    started: {
      run_id: RUN,
      eval_set: "default",
      total: 4,
      lanes: ["fast", "baseline"],
      kinds: { normal: 2, trap: 1, missing_param: 1 },
      env_changes: [{ before: 3, scenario: "s1", change_id: "rename_amount", title: "把订单表的 amount 字段改名为 total_amount" }],
      limit: null,
    },
    progress: [
      item("fast", 1, { forge: forge("admitted") }),
      item("fast", 2, { path: "fast_hit", skill: "s1_report", skill_version: 1, cumulative: { ...item("fast", 2).cumulative, llm_tokens: 30000 } }),
      item("fast", 3, { path: "fast_fallback", fallback_reason: "exec_error", env_changes_before: ["rename_amount"], forge: forge("upgraded") }),
      item("fast", 4, { scenario: "s2", kind: "trap", path: "fast_fallback", fallback_reason: "no_match", verdict: null }),
      ...[1, 2, 3, 4].map((i) => item("baseline", i, i === 4 ? { scenario: "s2", kind: "trap", verdict: null } : {})),
    ],
    status: "finished",
    error: null,
    summary: SUMMARY,
  })
}

function expectFilled(e: Explanation) {
  expect(e.title.trim()).not.toBe("")
  expect(e.what.trim().length).toBeGreaterThan(10)
  expect(e.how.trim().length).toBeGreaterThan(10)
  expect(e.read.trim().length).toBeGreaterThan(5)
  for (const fact of e.facts ?? []) expect(fact.trim()).not.toBe("")
  expect(JSON.stringify(e)).not.toMatch(/undefined|NaN|null/)
}

describe("评测页悬停解释：每种取值都有解释", () => {
  it("每种路径、每个回退原因都有解释，并按用例类型说明是好是坏", () => {
    for (const path of CASE_PATHS) {
      const reasons = path === "fast_fallback" ? [...FALLBACK_REASONS, null] : [null]
      for (const reason of reasons) {
        for (const kind of CASE_KINDS) {
          for (const lane of ["fast", "baseline"] as const) {
            for (const coldStart of [true, false]) expectFilled(pathExplanation(path, reason, { kind, lane, coldStart }))
          }
        }
      }
    }
    expect(FALLBACK_REASONS).toHaveLength(7)
    expect(pathExplanation("fast_fallback", "precondition_failed").title).toBe("回退：前提不满足")
    expect(pathExplanation("fast_fallback", "no_match").what).toContain("D1")
    expect(pathExplanation("fast_fallback", "precondition_failed").what).toContain("D2")
    expect(pathExplanation("fast_fallback", "verify_failed").what).toContain("D4")
    expect(pathExplanation("fast_hit", null, { kind: "trap", lane: "fast" }).read).toContain("误匹配")
    expect(pathExplanation("fast_fallback", "no_match", { kind: "trap", lane: "fast" }).read).toContain("正确")
  })

  it("判卷三种情况、学习五种结果、四类用例、三个场景都有解释", () => {
    for (const verdict of VERDICTS) expectFilled(verdictExplanation(verdict))
    expect(verdictExplanation(null).title).toBe("不判卷")
    expect(verdictExplanation("fail", ["销售额不对"]).facts).toEqual(["理由：销售额不对"])
    for (const outcome of FORGE_OUTCOMES) expectFilled(learnExplanation(forge(outcome)))
    expect(learnExplanation(forge("not_worth")).what).toContain("D5")
    expect(learnExplanation(forge("discarded")).what).toContain("D6")
    expect(learnExplanation(forge("admitted")).how).toContain("重放")
    for (const kind of CASE_KINDS) expectFilled(kindExplanation(kind))
    expect(kindExplanation("trap").how).toContain("不照常执行")
    expect(kindExplanation("precondition_unmet").how).toContain("不照常执行")
    for (const scenario of ["s1", "s2", "s3"]) expectFilled(scenarioExplanation(scenario))
    expect(["s1", "s2", "s3"].map(scenarioLabel)).toEqual(["S1 报表", "S2 抽取", "S3 工单"])
    expectFilled(scenarioExplanation("s9"))
  })

  it("页头、两组、列头、回收点和曲线都有解释", () => {
    const state = loaded()
    for (const lane of ["fast", "baseline"] as const) expectFilled(laneExplanation(lane))
    for (const e of [loadedExplanation(state), runIdExplanation(state), statusExplanation(state), evalSetExplanation(state)]) {
      expectFilled(e)
    }
    for (const column of ["metric", "target", "fast", "baseline", "verdict"] as const) expectFilled(summaryColumnExplanation(column))
    for (const column of ["index", "request", "fast", "baseline"] as const) expectFilled(caseColumnExplanation(column))
    for (const axis of ["cny", "llm_tokens", "ms"] as Axis[]) {
      expectFilled(recoveryExplanation(state, axis))
      expectFilled(curveExplanation(state, axis))
      expectFilled(curveExplanation(state, axis, true))
    }
  })

  it("汇总表每一行都有解释，空状态下也不出现空白", () => {
    const state = loaded()
    for (const row of summaryRows(state)) expectFilled(metricExplanation(state, row.key))
    const empty = evalFromSnapshot({
      started: { run_id: RUN, eval_set: "default", total: 50, lanes: ["fast", "baseline"], kinds: {}, env_changes: [], limit: null },
      progress: [],
      status: "incomplete",
      error: null,
      summary: null,
    })
    for (const row of summaryRows(empty)) expectFilled(metricExplanation(empty, row.key))
    expectFilled(evalSetExplanation(empty))
    expectFilled(recoveryExplanation(empty, "cny"))
  })
})

describe("评测页悬停解释：带上本次运行的数字", () => {
  it("评测集说明列出评测集名、条数、用例类型、场景和环境变化", () => {
    const facts = evalSetExplanation(loaded()).facts!.join("\n")
    expect(facts).toContain("评测集 default，本次 4 条")
    expect(facts).toContain("普通 2、陷阱 1、缺参数 1")
    expect(facts).toContain("S1 报表 3、S2 抽取 1")
    expect(facts).toContain("第 3 条之前环境变化：把订单表的 amount 字段改名为 total_amount")
  })

  it("指标说明带分子分母和结论", () => {
    const state = loaded()
    expect(metricExplanation(state, "hit_rate").facts).toEqual([
      "HabitAgent：2 / 3 = 66.7%",
      "去掉每个场景第一条（冷启动）后：100.0%",
      "结论：达标（目标 ≥ 60%）",
    ])
    expect(metricExplanation(state, "success_rate").facts).toContain("原有 Agent Loop：2 / 3 = 66.7%")
    expect(metricExplanation(state, "hit_latency_ratio").facts).toEqual(["本次：35.0%", "结论：未达标（目标 ≤ 20%）"])
    expect(metricExplanation(state, "request_account").facts).toEqual([
      "HabitAgent ¥0.0500、30.0 秒、大模型 token 50,000",
      "原有 Agent Loop ¥0.1200、2.0 分钟、大模型 token 120,000",
    ])
    expect(metricExplanation(state, "learning_account").facts).toEqual([
      "HabitAgent ¥0.0400、1.0 分钟、大模型 token 40,000",
      "技能工坊 1 次",
      "原有 Agent Loop 不学习",
    ])
    expect(metricExplanation(state, "learning_account").read).toContain("ADR-0005")
  })

  it("组名用 HabitAgent（快通道 + 自进化）和原有 Agent Loop，不再出现快通道组 / 基线组", () => {
    expect(laneExplanation("fast").title).toBe("HabitAgent（快通道 + 自进化）")
    expect(laneExplanation("baseline").title).toBe("原有 Agent Loop")
    const state = loaded()
    const all = JSON.stringify([
      laneExplanation("fast"),
      laneExplanation("baseline"),
      ...summaryRows(state).map((r) => metricExplanation(state, r.key)),
      ...(["cny", "llm_tokens", "ms"] as Axis[]).flatMap((axis) => [recoveryExplanation(state, axis), curveExplanation(state, axis)]),
      ...(["metric", "target", "fast", "baseline", "verdict"] as const).map(summaryColumnExplanation),
      ...(["index", "request", "fast", "baseline"] as const).map(caseColumnExplanation),
      ...caseRows(state).flatMap((r) => [r.fast, r.baseline].map((c) => cellExplanation(c!.item, r.coldStart))),
    ])
    expect(all).not.toMatch(/快通道组|基线组|其中学习|回本/)
  })

  it("回收点说明给出回收序号、学习投入、累计节省和推算", () => {
    // 请求账 token = 合计 − 学习 40000：HabitAgent −20000 −10000 20000 40000，原 Loop 20000 40000 60000 80000
    // → 节省 40000 50000 40000 40000，只有第 2 条超过学习投入；命中第 2 条两组单次成本相同
    const facts = recoveryExplanation(loaded(), "llm_tokens").facts!
    expect(facts).toEqual([
      "第 2 条首次收回，之后请求账的节省又少于学习投入",
      "学习投入 40,000",
      "请求账累计节省 40,000（到第 4 条）",
      "命中用例平均每条省 0",
      "推算不出：命中没有省下这一项",
    ])
    expect(curveExplanation(loaded(), "llm_tokens").facts).toContain("HabitAgent 在第 1、3 条之后学习（曲线上的菱形记号）")
    expect(curveExplanation(loaded(), "llm_tokens", true).facts![0]).toBe("现在显示：HabitAgent 叠上了学习账（含学习）")
  })

  it("单元格明细列出技能、回退原因、判卷、token、Jev、耗时、费用和学习", () => {
    const rows = caseRows(loaded())
    expect(rows.map((r) => [r.scenario, r.kindId, r.envChange, r.coldStart])).toEqual([
      ["S1 报表", "normal", false, true],
      ["S1 报表", "normal", false, false],
      ["S1 报表", "normal", true, false],
      ["S2 抽取", "trap", false, true],
    ])
    const facts = caseFacts(rows[2].fast!.item)
    expect(facts).toEqual([
      "HabitAgent · 第 3 条（c003）· S1 报表 · 普通",
      "技能：没有用到技能",
      "回退原因：技能脚本出错（exec_error）",
      "判卷：判卷通过",
      "大模型 token：12,000（其中缓存命中 3,000）",
      "Jev 输入 token：700",
      "耗时：4.2 秒（不含等反问回答）",
      "估算费用：¥0.0120",
      "之后学习：升级技能，¥0.0400、1.0 分钟",
      "累计请求账到这一条：¥0.1100、20,000 token、30.0 秒",
      "累计学习账到这一条：¥0.0400、40,000 token、1.0 分钟",
    ])
    const hit = cellExplanation(rows[1].fast!.item)
    expect(hit.title).toBe("凭经验直接办")
    expect(hit.facts).toContain("技能：s1_report v1")
    expect(cellExplanation(rows[3].fast!.item, true).read).toContain("拒绝了它，是正确的")
    expect(cellExplanation(rows[2].fast!.item, false).read).toContain("多花了成本")
    expect(pathExplanation("fast_fallback", "no_match", { kind: "normal", lane: "fast", coldStart: true }).read).toContain("冷启动")
    expect(envChangeExplanation(loaded(), rows[2].envChanges).facts).toEqual([
      "这条之前：S1 报表 把订单表的 amount 字段改名为 total_amount",
    ])
  })
})
