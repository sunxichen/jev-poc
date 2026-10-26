/**
 * 评测状态 → 屏幕内容的纯函数：两组的累计曲线、学习投入回收点、汇总表、逐条结果。
 *
 * 两本账：请求账是每条请求自身的单次成本之和，两组都有；学习账是技能工坊的投入，只有
 * HabitAgent 有，是 Harness 的一次性投入，不计入任何一组的请求账。进度记录的 `cumulative`
 * 是两本账的合计，请求账 = 合计 − `learning_*`。
 *
 * 学习投入回收点：请求账上的累计节省（原有 Agent Loop − HabitAgent）首次超过 HabitAgent 累计
 * 学习投入时的用例序号。原有 Agent Loop 不学习，所以它与"HabitAgent 合计首次低于原有 Agent
 * Loop 合计"（report.json 的 comparison.break_even）是同一个条件。两组按用例序号配对，只比较
 * 两组都已完成的序号，运行中某一组跑在前面不会提前判收回。
 */

import type { EvalForgeData, EvalLaneSummaryData, EvalProgressData, EvalTotalsData } from "@/lib/events.generated"
import { FALLBACK_LABELS, formatCny } from "@/lib/demo-view"
import { EVAL_LANES, LANE_LABELS, type EvalLane, type EvalState } from "@/lib/eval-state"

export type Axis = "cny" | "llm_tokens" | "ms"

export const AXIS_LABELS: Record<Axis, string> = {
  cny: "估算费用（元）",
  llm_tokens: "大模型 token",
  ms: "耗时",
}

// ---------------------------------------------------------------- 数字

export function formatCount(value: number): string {
  return Math.round(value).toLocaleString("en-US")
}

export function formatDuration(ms: number): string {
  if (Math.abs(ms) >= 60_000) return `${(ms / 60_000).toFixed(1)} 分钟`
  return `${(ms / 1000).toFixed(1)} 秒`
}

export function formatAxis(axis: Axis, value: number): string {
  if (axis === "cny") return formatCny(value)
  if (axis === "ms") return formatDuration(value)
  return formatCount(value)
}

/** 坐标轴刻度：短一些。 */
export function formatTick(axis: Axis, value: number): string {
  if (axis === "cny") return value === 0 ? "¥0" : `¥${value < 1 ? value.toFixed(2) : value.toFixed(1)}`
  if (axis === "ms") return value >= 60_000 ? `${Math.round(value / 60_000)}m` : `${Math.round(value / 1000)}s`
  return value >= 1000 ? `${Math.round(value / 1000)}k` : String(Math.round(value))
}

function pct(value: number | null | undefined): string {
  return value === null || value === undefined ? "—" : `${(value * 100).toFixed(1)}%`
}

// ---------------------------------------------------------------- 两本账

export const LEARNING_KEY: Record<Axis, "learning_cny" | "learning_llm_tokens" | "learning_ms"> = {
  cny: "learning_cny",
  llm_tokens: "learning_llm_tokens",
  ms: "learning_ms",
}

/** 累计值里的请求账（合计 − 学习账）。 */
export function requestTotal(totals: EvalTotalsData, axis: Axis): number {
  return totals[axis] - totals[LEARNING_KEY[axis]]
}

export function learningTotal(totals: EvalTotalsData, axis: Axis): number {
  return totals[LEARNING_KEY[axis]]
}

// ---------------------------------------------------------------- 曲线

/** 一个用例序号上两组的累计值；那一组还没做到这一条时为 null。`learning` 是 HabitAgent 在
 * 这一条之后做的学习（曲线上打记号）。 */
export type CurvePoint = { index: number; fast: number | null; baseline: number | null; learning: EvalForgeData | null }

/** 默认只画请求账；`withLearning` 时 HabitAgent 叠上学习账（两本账合计）。 */
export function curve(state: EvalState, axis: Axis, withLearning = false): CurvePoint[] {
  const byIndex = new Map<number, CurvePoint>()
  for (const lane of EVAL_LANES) {
    for (const item of state.progress[lane]) {
      const point = byIndex.get(item.index) ?? { index: item.index, fast: null, baseline: null, learning: null }
      point[lane] = withLearning ? item.cumulative[axis] : requestTotal(item.cumulative, axis)
      if (lane === "fast") point.learning = item.forge
      byIndex.set(item.index, point)
    }
  }
  return [...byIndex.values()].sort((a, b) => a.index - b.index)
}

// ---------------------------------------------------------------- 学习投入回收点

export type Recovery = {
  /** 收回学习投入的用例序号；还没收回为 null。 */
  index: number | null
  /** 收回之后是否一直保持收回（到目前为止）；没收回为 null。 */
  staysRecovered: boolean | null
  /** 两组都完成、参与比较的条数。 */
  paired: number
  total: number
  /** 运行已经结束（或是读回的结果），结论不会再变。 */
  final: boolean
  /** 最后一条两组都完成的序号；下面两个数是到这一条为止的累计。 */
  at: number | null
  learning: number
  /** 请求账上的累计节省：原有 Agent Loop 请求账 − HabitAgent 请求账。 */
  savings: number
  /** 命中用例平均每条节省（原有 Agent Loop 同一条的单次成本 − HabitAgent 的）；还没有命中为 null。 */
  meanHitSaving: number | null
  /** 推算：按平均每条命中节省，还要多少条命中才收回。已收回或推算不出（命中没有节省）为 null。 */
  hitsToRecover: number | null
}

export function recovery(state: EvalState, axis: Axis): Recovery {
  const base = new Map(state.progress.baseline.map((item) => [item.index, item]))
  const paired = state.progress.fast.filter((item) => base.has(item.index))
  const savings = paired.map((item) => requestTotal(base.get(item.index)!.cumulative, axis) - requestTotal(item.cumulative, axis))
  const learning = paired.map((item) => learningTotal(item.cumulative, axis))
  const recovered = savings.map((saved, i) => saved > learning[i])
  const first = recovered.indexOf(true)
  const perHit = paired
    .filter((item) => item.path === "fast_hit")
    .map((item) => base.get(item.index)!.cost[axis] - item.cost[axis])
  const meanHitSaving = perHit.length ? perHit.reduce((a, b) => a + b, 0) / perHit.length : null
  const last = paired.length - 1
  const gap = last >= 0 ? learning[last] - savings[last] : null
  const hitsToRecover =
    gap !== null && gap >= 0 && meanHitSaving !== null && meanHitSaving > 0 ? Math.max(1, Math.ceil(gap / meanHitSaving)) : null
  return {
    index: first >= 0 ? paired[first].index : null,
    staysRecovered: first >= 0 ? recovered.slice(first).every(Boolean) : null,
    paired: paired.length,
    total: state.run?.total ?? 0,
    final: state.status !== "running",
    at: last >= 0 ? paired[last].index : null,
    learning: last >= 0 ? learning[last] : 0,
    savings: last >= 0 ? savings[last] : 0,
    meanHitSaving,
    hitsToRecover,
  }
}

export type RecoveryText = {
  headline: string
  detail: string
  reached: boolean
  /** 学习投入、请求账累计节省。 */
  facts: string[]
  /** 推算还要多少条命中（已收回时是结余）；还没有可比的用例为 null。 */
  projection: string | null
}

export function recoveryText(point: Recovery, axis: Axis): RecoveryText {
  const fmt = (value: number) => formatAxis(axis, value)
  const facts =
    point.at === null
      ? []
      : [`学习投入 ${fmt(point.learning)}`, `请求账累计节省 ${fmt(point.savings)}（到第 ${point.at} 条）`]
  const recoveredNow = point.at !== null && point.savings > point.learning
  let projection: string | null = null
  if (point.at !== null) {
    if (recoveredNow) projection = `已收回，请求账多省 ${fmt(point.savings - point.learning)}`
    else if (point.hitsToRecover !== null) {
      projection = `推算：命中平均每条省 ${fmt(point.meanHitSaving!)}，还要约 ${point.hitsToRecover} 条命中`
    } else projection = point.meanHitSaving === null ? "推算不出：还没有命中" : "推算不出：命中没有省下这一项"
  }
  if (point.index !== null) {
    return {
      reached: true,
      headline: `第 ${point.index} 条收回`,
      detail: point.staysRecovered
        ? "从这一条起，请求账上省下的一直多于学习投入。"
        : "这一条首次收回，之后请求账的节省又少于学习投入。",
      facts,
      projection,
    }
  }
  if (point.paired === 0) {
    return { reached: false, headline: "尚未收回", detail: "两组都完成第 1 条后开始对比。", facts, projection }
  }
  if (!point.final) {
    return {
      reached: false,
      headline: "尚未收回",
      detail: `已对比 ${point.paired} / ${point.total} 条，请求账上省下的还不够抵学习投入。`,
      facts,
      projection,
    }
  }
  return {
    reached: false,
    headline: `${point.paired} 条内未收回`,
    detail: "请求账上省下的还不够抵学习投入。",
    facts,
    projection,
  }
}

// ---------------------------------------------------------------- 进度与汇总

export function laneLatest(state: EvalState, lane: EvalLane): EvalProgressData | null {
  return state.progress[lane].reduce<EvalProgressData | null>(
    (latest, item) => (latest === null || item.done > latest.done ? item : latest),
    null,
  )
}

export function laneDone(state: EvalState, lane: EvalLane): number {
  return state.progress[lane].length
}

/** 一组的汇总：结束后取报告摘要，运行中取最新一条进度带的汇总（同一套口径）。 */
export function laneSummary(state: EvalState, lane: EvalLane): EvalLaneSummaryData | null {
  const fromReport = state.summary?.lanes.find((l) => l.lane === lane)
  return fromReport?.summary ?? laneLatest(state, lane)?.summary ?? null
}

export function laneTotals(state: EvalState, lane: EvalLane): EvalTotalsData | null {
  const fromReport = state.summary?.lanes.find((l) => l.lane === lane)
  return fromReport?.total ?? laneLatest(state, lane)?.cumulative ?? null
}

/** DESIGN 2.3 的目标（报告摘要里也有，运行中还没有摘要时用这份）。 */
const TARGETS: { metric: string; title: string; target: string }[] = [
  { metric: "hit_rate", title: "同类请求快通道命中率", target: "≥ 60%" },
  { metric: "mismatch_rate", title: "误匹配率", target: "≤ 2%" },
  { metric: "success_rate", title: "整体成功率", target: "≥ 基线" },
  { metric: "hit_latency_ratio", title: "命中请求的中位耗时 / 慢通道", target: "≤ 20%" },
  { metric: "hit_token_ratio", title: "命中请求的 token / 慢通道", target: "≤ 15%" },
  { metric: "trap_rejection_rate", title: "陷阱拒绝率", target: "≥ 90%" },
]

export type Verdict = "达标" | "未达标" | "运行中" | "—"

export type SummaryKey =
  | "hit_rate"
  | "mismatch_rate"
  | "trap_rejection_rate"
  | "success_rate"
  | "hit_latency_ratio"
  | "hit_token_ratio"
  | "mean_cny"
  | "mean_tokens"
  | "mean_ms_hit"
  | "mean_ms_miss"
  | "request_account"
  | "learning_account"
  | "forge_runs"

export type SummaryRow = {
  key: SummaryKey
  title: string
  target: string | null
  fast: string
  baseline: string
  verdict: Verdict | null
}

export function summaryRows(state: EvalState): SummaryRow[] {
  const fast = laneSummary(state, "fast")
  const base = laneSummary(state, "baseline")
  const fastTotal = laneTotals(state, "fast")
  const baseTotal = laneTotals(state, "baseline")
  const targets = new Map((state.summary?.targets ?? []).map((t) => [t.metric, t]))
  const verdict = (metric: string): Verdict => {
    const met = targets.get(metric)?.met
    if (met === true) return "达标"
    if (met === false) return "未达标"
    return state.status === "running" ? "运行中" : "—"
  }
  const ratio = (s: EvalLaneSummaryData | null, value: (s: EvalLaneSummaryData) => string) => (s ? value(s) : "—")
  const target = (metric: string) => TARGETS.find((t) => t.metric === metric)!
  const row = (metric: SummaryKey, f: string, b: string): SummaryRow => ({
    key: metric,
    title: targets.get(metric)?.title ?? target(metric).title,
    target: targets.get(metric)?.target ?? target(metric).target,
    fast: f,
    baseline: b,
    verdict: verdict(metric),
  })
  const summary = state.summary
  const afterRun = state.status === "running" ? "结束后计算" : "—"
  return [
    row(
      "hit_rate",
      ratio(fast, (s) => `${pct(s.hit_rate)}（${s.same_kind_hits}/${s.same_kind}）`),
      ratio(base, (s) => pct(s.hit_rate)),
    ),
    row(
      "mismatch_rate",
      ratio(fast, (s) => `${pct(s.mismatch_rate)}（${s.mismatches}/${s.fast_hits}）`),
      ratio(base, (s) => pct(s.mismatch_rate)),
    ),
    row(
      "trap_rejection_rate",
      ratio(fast, (s) => `${pct(s.trap_rejection_rate)}（${s.traps_rejected}/${s.traps}）`),
      ratio(base, (s) => pct(s.trap_rejection_rate)),
    ),
    row(
      "success_rate",
      ratio(fast, (s) => `${pct(s.success_rate)}（${s.passed}/${s.checked}）`),
      ratio(base, (s) => `${pct(s.success_rate)}（${s.passed}/${s.checked}）`),
    ),
    row("hit_latency_ratio", summary ? pct(summary.hit_latency_ratio) : afterRun, "—"),
    row("hit_token_ratio", summary ? pct(summary.hit_token_ratio) : afterRun, "—"),
    {
      key: "mean_cny",
      title: "单次成本：平均费用（元）",
      target: null,
      fast: ratio(fast, (s) => (s.mean_cny === null ? "—" : formatCny(s.mean_cny))),
      baseline: ratio(base, (s) => (s.mean_cny === null ? "—" : formatCny(s.mean_cny))),
      verdict: null,
    },
    {
      key: "mean_tokens",
      title: "单次成本：平均大模型 token",
      target: null,
      fast: ratio(fast, (s) => (s.mean_llm_tokens === null ? "—" : formatCount(s.mean_llm_tokens))),
      baseline: ratio(base, (s) => (s.mean_llm_tokens === null ? "—" : formatCount(s.mean_llm_tokens))),
      verdict: null,
    },
    hitSplitRow(state, "mean_ms_hit"),
    hitSplitRow(state, "mean_ms_miss"),    {
      key: "request_account",
      title: "请求账：费用 · 耗时",
      target: null,
      fast: fastTotal ? requestAccount(fastTotal) : "—",
      baseline: baseTotal ? requestAccount(baseTotal) : "—",
      verdict: null,
    },
    {
      key: "learning_account",
      title: "学习账：费用 · 耗时",
      target: null,
      fast: fastTotal ? learningAccount(fastTotal) : "—",
      baseline: baseTotal ? (learnedNothing(baseTotal) ? "不学习" : learningAccount(baseTotal)) : "—",
      verdict: null,
    },
    {
      key: "forge_runs",
      title: "技能工坊次数",
      target: null,
      fast: ratio(fast, (s) => `${s.forge_runs} 次`),
      baseline: ratio(base, (s) => `${s.forge_runs} 次`),
      verdict: null,
    },
  ]
}

export type HitSplit = { cases: number; fast: number; baseline: number }

/** 按 HabitAgent 是否命中快通道把两组都完成的用例分开，各取单次耗时的平均。原有 Agent Loop
 * 取同一批序号，两边比的是同样的请求。没有这类用例时为 null。 */
export function hitSplit(state: EvalState, hit: boolean): HitSplit | null {
  const base = new Map(state.progress.baseline.map((item) => [item.index, item]))
  const cases = state.progress.fast.filter((item) => base.has(item.index) && (item.path === "fast_hit") === hit)
  if (!cases.length) return null
  const mean = (values: number[]) => values.reduce((a, b) => a + b, 0) / values.length
  return {
    cases: cases.length,
    fast: mean(cases.map((item) => item.cost.ms)),
    baseline: mean(cases.map((item) => base.get(item.index)!.cost.ms)),
  }
}

function hitSplitRow(state: EvalState, key: "mean_ms_hit" | "mean_ms_miss"): SummaryRow {
  const split = hitSplit(state, key === "mean_ms_hit")
  return {
    key,
    title: key === "mean_ms_hit" ? "单次耗时：命中快通道的用例" : "单次耗时：没命中、走慢通道的用例",
    target: null,
    fast: split ? `${formatDuration(split.fast)}（${split.cases} 条）` : "—",
    baseline: split ? formatDuration(split.baseline) : "—",
    verdict: null,
  }
}

function requestAccount(totals: EvalTotalsData): string {  return `${formatCny(requestTotal(totals, "cny"))} · ${formatDuration(requestTotal(totals, "ms"))}`
}

function learningAccount(totals: EvalTotalsData): string {
  return `${formatCny(totals.learning_cny)} · ${formatDuration(totals.learning_ms)}`
}

function learnedNothing(totals: EvalTotalsData): boolean {
  return totals.learning_cny === 0 && totals.learning_ms === 0 && totals.learning_llm_tokens === 0
}

// ---------------------------------------------------------------- 逐条

export type CaseCell = {
  path: string
  verdict: "pass" | "fail" | null
  learned: string | null
  error: string | null
  /** 这一条的原始进度记录，悬停明细用。 */
  item: EvalProgressData
}

export type CaseRow = {
  index: number
  kind: string
  kindId: EvalProgressData["kind"]
  scenario: string
  scenarioId: string
  request: string
  envChange: boolean
  envChanges: string[]
  /** 这一条是它所在场景在评测集里的第一条：那时还没有这个场景的技能，只能冷启动。 */
  coldStart: boolean
  fast: CaseCell | null
  baseline: CaseCell | null
}

export const KIND_LABELS: Record<string, string> = {
  normal: "普通",
  trap: "陷阱",
  missing_param: "缺参数",
  precondition_unmet: "前置不满足",
}

export const SCENARIO_LABELS: Record<string, string> = {
  s1: "S1 报表",
  s2: "S2 抽取",
  s3: "S3 工单",
}

export function pathLabel(item: Pick<EvalProgressData, "path" | "fallback_reason">): string {
  if (item.path === "fast_hit") return "凭经验直接办"
  if (item.path === "fast_fallback") {
    return `回退：${item.fallback_reason ? FALLBACK_LABELS[item.fallback_reason] : "其他"}`
  }
  if (item.path === "error") return "出错"
  return "从头想一遍"
}

export const LEARN_LABELS: Record<string, string> = {
  admitted: "学会新技能",
  upgraded: "升级技能",
  rejected: "没学成",
  not_worth: "不值得学",
  discarded: "已有技能覆盖",
}

function cell(item: EvalProgressData | undefined): CaseCell | null {
  if (!item) return null
  return {
    path: pathLabel(item),
    verdict: item.verdict,
    learned: item.forge ? `${LEARN_LABELS[item.forge.outcome] ?? item.forge.outcome}（${formatDuration(item.forge.ms)}）` : null,
    error: item.error,
    item,
  }
}

export function caseRows(state: EvalState): CaseRow[] {
  const indexes = curve(state, "cny").map((p) => p.index)
  const firstOfScenario = new Map<string, number>()
  return indexes.map((index) => {
    const fast = state.progress.fast.find((p) => p.index === index)
    const base = state.progress.baseline.find((p) => p.index === index)
    const any = (fast ?? base)!
    if (!firstOfScenario.has(any.scenario)) firstOfScenario.set(any.scenario, index)
    return {
      index,
      kind: KIND_LABELS[any.kind] ?? any.kind,
      kindId: any.kind,
      scenario: SCENARIO_LABELS[any.scenario] ?? any.scenario.toUpperCase(),
      scenarioId: any.scenario,
      request: any.request,
      envChange: any.env_changes_before.length > 0,
      envChanges: any.env_changes_before,
      coldStart: firstOfScenario.get(any.scenario) === index,
      fast: cell(fast),
      baseline: cell(base),
    }
  })
}

/** 状态行：运行中显示两组各做到第几条。 */
export function statusLine(state: EvalState): string {
  const run = state.run
  if (!run) return "还没有评测结果"
  const done = EVAL_LANES.map((lane) => `${LANE_LABELS[lane]} ${laneDone(state, lane)}/${run.total}`).join(" · ")
  switch (state.status) {
    case "running":
      return `运行中 · ${done}`
    case "finished":
      return `已完成 · ${run.eval_set} · ${run.total} 条`
    case "failed":
      return `中途失败 · ${done}`
    case "incomplete":
      return `没有跑完 · ${done}`
    default:
      return done
  }
}
