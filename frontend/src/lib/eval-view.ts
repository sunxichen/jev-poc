/**
 * 评测状态 → 屏幕内容的纯函数：两组的累计曲线、回本点、汇总表、逐条结果。
 *
 * 回本点（DESIGN 16）：快通道组累计总账首次低于基线组累计总账时的用例序号。两组按用例序号
 * 配对，只比较两组都已完成的序号，所以运行中某一组跑在前面不会提前判回本。与报告
 * （report.json 的 comparison.break_even）同口径：累计值都含学习成本。
 */

import type { EvalLaneSummaryData, EvalProgressData, EvalTotalsData } from "@/lib/events.generated"
import { FALLBACK_LABELS, formatCny } from "@/lib/demo-view"
import { EVAL_LANES, type EvalLane, type EvalState } from "@/lib/eval-state"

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
  if (ms >= 60_000) return `${(ms / 60_000).toFixed(1)} 分钟`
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

// ---------------------------------------------------------------- 曲线

/** 一个用例序号上两组的累计值；那一组还没做到这一条时为 null。 */
export type CurvePoint = { index: number; fast: number | null; baseline: number | null }

export function curve(state: EvalState, axis: Axis): CurvePoint[] {
  const byIndex = new Map<number, CurvePoint>()
  for (const lane of EVAL_LANES) {
    for (const item of state.progress[lane]) {
      const point = byIndex.get(item.index) ?? { index: item.index, fast: null, baseline: null }
      point[lane] = item.cumulative[axis]
      byIndex.set(item.index, point)
    }
  }
  return [...byIndex.values()].sort((a, b) => a.index - b.index)
}

// ---------------------------------------------------------------- 回本点

export type BreakEven = {
  /** 回本的用例序号；还没回本为 null。 */
  index: number | null
  /** 回本之后是否一直低于基线（到目前为止）；没回本为 null。 */
  staysBelow: boolean | null
  /** 两组都完成、参与比较的条数。 */
  paired: number
  total: number
  /** 运行已经结束（或是读回的结果），结论不会再变。 */
  final: boolean
}

export function breakEven(state: EvalState, axis: Axis): BreakEven {
  const paired = curve(state, axis).filter(
    (p): p is { index: number; fast: number; baseline: number } => p.fast !== null && p.baseline !== null,
  )
  const below = paired.map((p) => p.fast < p.baseline)
  const first = below.indexOf(true)
  return {
    index: first >= 0 ? paired[first].index : null,
    staysBelow: first >= 0 ? below.slice(first).every(Boolean) : null,
    paired: paired.length,
    total: state.run?.total ?? 0,
    final: state.status !== "running",
  }
}

export type BreakEvenText = { headline: string; detail: string; reached: boolean }

export function breakEvenText(point: BreakEven): BreakEvenText {
  if (point.index !== null) {
    return {
      reached: true,
      headline: `第 ${point.index} 条回本`,
      detail: point.staysBelow
        ? "从这一条起，快通道组的累计成本一直低于基线组。"
        : "这一条首次低于基线组，之后又回到了基线组之上。",
    }
  }
  if (point.paired === 0) {
    return { reached: false, headline: "尚未回本", detail: "两组都完成第 1 条后开始对比。" }
  }
  if (!point.final) {
    return {
      reached: false,
      headline: "尚未回本",
      detail: `已对比 ${point.paired} / ${point.total} 条，快通道组的累计成本仍高于基线组。`,
    }
  }
  return {
    reached: false,
    headline: "尚未回本",
    detail: `${point.paired} 条内快通道组的累计成本一直高于基线组：学习花掉的成本还没有被命中省下来的追回。`,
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
  | "mean_ms"
  | "total_cny"
  | "total_ms"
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
    {
      key: "mean_ms",
      title: "单次成本：平均耗时",
      target: null,
      fast: ratio(fast, (s) => (s.mean_ms === null ? "—" : formatDuration(s.mean_ms))),
      baseline: ratio(base, (s) => (s.mean_ms === null ? "—" : formatDuration(s.mean_ms))),
      verdict: null,
    },
    {
      key: "total_cny",
      title: "总账：费用（元，其中学习）",
      target: null,
      fast: fastTotal ? `${formatCny(fastTotal.cny)}（${formatCny(fastTotal.learning_cny)}）` : "—",
      baseline: baseTotal ? `${formatCny(baseTotal.cny)}（${formatCny(baseTotal.learning_cny)}）` : "—",
      verdict: null,
    },
    {
      key: "total_ms",
      title: "总账：耗时（其中学习）",
      target: null,
      fast: fastTotal ? `${formatDuration(fastTotal.ms)}（${formatDuration(fastTotal.learning_ms)}）` : "—",
      baseline: baseTotal ? `${formatDuration(baseTotal.ms)}（${formatDuration(baseTotal.learning_ms)}）` : "—",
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
  const done = EVAL_LANES.map((lane) => `${lane === "fast" ? "快通道组" : "基线组"} ${laneDone(state, lane)}/${run.total}`).join(" · ")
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
