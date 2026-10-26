/// <reference types="node" />
import { readFileSync } from "node:fs"
import path from "node:path"

import { describe, expect, it } from "vitest"

import type { EvalForgeData, EvalLaneSummaryData, EvalProgressData } from "@/lib/events.generated"
import { evalFromSnapshot, type EvalLane } from "@/lib/eval-state"
import { curve, recovery, recoveryText, type Axis } from "@/lib/eval-view"

/** 正式报告：页面读回正式运行时，回收点必须与报告（也就是原来的回本点）完全一致。 */
const REPORT = JSON.parse(
  readFileSync(path.resolve(process.cwd(), "../backend/evals/reports/default-20261022.json"), "utf-8"),
) as Report

type Totals = { cny: number; llm_tokens: number; ms: number }
type Row = Omit<EvalProgressData, "run_id" | "lane" | "done" | "total" | "cost" | "forge" | "cumulative" | "summary"> & {
  llm_tokens: number
  llm_cached_tokens: number
  jev_input_tokens: number
  ms: number
  request_cny: number
  forge: (EvalForgeData & { jev_calls: number; jev_ms: number }) | null
  cumulative: Totals
  cumulative_learning: Totals
}
type Recovery = { index: number | null; stays: boolean | null; learning: number; savings: number; hits_to_recover: number | null }
type Report = {
  lanes: { lane: EvalLane; repeat: number; cases: Row[] }[]
  repeats: { repeat: number; comparison: { break_even: Record<Axis, number | null>; recovery: Record<Axis, Recovery> } }[]
}

const SUMMARY = {} as EvalLaneSummaryData

function progress(lane: EvalLane, row: Row, done: number, total: number): EvalProgressData {
  return {
    run_id: "default-formal-20261022",
    lane,
    done,
    total,
    index: row.index,
    case_id: row.case_id,
    scenario: row.scenario,
    kind: row.kind,
    request: row.request,
    path: row.path,
    fallback_reason: row.fallback_reason,
    verdict: row.verdict,
    reasons: row.reasons,
    skill: row.skill,
    skill_version: row.skill_version,
    error: row.error,
    env_changes_before: row.env_changes_before,
    cost: { llm_tokens: row.llm_tokens, llm_cached_tokens: row.llm_cached_tokens, jev_input_tokens: row.jev_input_tokens, ms: row.ms, cny: row.request_cny },
    forge: row.forge,
    cumulative: {
      ...row.cumulative,
      jev_input_tokens: 0,
      learning_cny: row.cumulative_learning.cny,
      learning_llm_tokens: row.cumulative_learning.llm_tokens,
      learning_ms: row.cumulative_learning.ms,
    },
    summary: SUMMARY,
  }
}

function formalRun() {
  const lanes = REPORT.lanes.filter((entry) => entry.repeat === 1)
  const total = lanes[0].cases.length
  return evalFromSnapshot({
    started: { run_id: "default-formal-20261022", eval_set: "default", total, lanes: ["fast", "baseline"], kinds: {}, env_changes: [], limit: null },
    progress: lanes.flatMap((entry) => entry.cases.map((row, i) => progress(entry.lane, row, i + 1, total))),
    status: "finished",
    error: null,
    summary: null,
  })
}

const AXES: Axis[] = ["cny", "llm_tokens", "ms"]

describe("正式运行 default-formal-20261022：学习投入回收点", () => {
  it("与报告的 break_even（原回本点）完全一致：token 第 11 条，费用、耗时 50 条内未收回", () => {
    const state = formalRun()
    const expected = REPORT.repeats[0].comparison
    expect(Object.fromEntries(AXES.map((axis) => [axis, recovery(state, axis).index]))).toEqual(expected.break_even)
    expect(expected.break_even).toEqual({ cny: null, llm_tokens: 11, ms: null })
    for (const axis of AXES) {
      // 原来的算法：含学习的累计首次低于原 Loop
      const old = curve(state, axis, true).find((p) => p.fast! < p.baseline!)?.index ?? null
      expect(recovery(state, axis).index).toBe(old)
    }
  })

  it("学习投入、累计节省、推算条数与报告一致", () => {
    const state = formalRun()
    for (const axis of AXES) {
      const point = recovery(state, axis)
      const expected = REPORT.repeats[0].comparison.recovery[axis]
      expect(point.learning).toBeCloseTo(expected.learning, 6)
      expect(point.savings).toBeCloseTo(expected.savings, 6)
      expect(point.hitsToRecover).toBe(expected.hits_to_recover)
      expect(point.staysRecovered).toBe(expected.stays)
    }
    expect(recoveryText(recovery(state, "ms"), "ms").facts).toEqual(["学习投入 10.7 分钟", "请求账累计节省 1.2 分钟（到第 50 条）"])
    expect(recoveryText(recovery(state, "ms"), "ms").projection).toBe("推算：命中平均每条省 2.6 秒，还要约 218 条命中")
    expect(recoveryText(recovery(state, "cny"), "cny").headline).toBe("50 条内未收回")
  })
})
