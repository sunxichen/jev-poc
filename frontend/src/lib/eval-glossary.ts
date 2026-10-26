/**
 * 回合 6 评测页的悬停解释：每个指标、每列、每种标签取值"是什么、怎么算、怎么看"。
 *
 * 口径以 `backend/habit_agent/evals/report.py` 的 `METRIC_DEFINITIONS` 和 DESIGN 2.3 / 5 / 6 / 16
 * 为准。带本次运行数字的部分（facts）由评测状态动态生成，全部是纯函数；组件只负责摆放。
 * 阈值会校准变动，这里只说"低于阈值"，不写具体数值。
 */

import type { EvalForgeData, EvalProgressData } from "@/lib/events.generated"
import { FALLBACK_LABELS, formatCny } from "@/lib/demo-view"
import { EVAL_LANES, LANE_FULL_LABELS, LANE_LABELS, type EvalLane, type EvalState } from "@/lib/eval-state"
import {
  AXIS_LABELS,
  KIND_LABELS,
  LEARN_LABELS,
  SCENARIO_LABELS,
  formatAxis,
  formatCount,
  formatDuration,
  laneSummary,
  laneTotals,
  pathLabel,
  recovery,
  recoveryText,
  requestTotal,
  hitSplit,
  summaryRows,
  type Axis,
  type SummaryKey,
} from "@/lib/eval-view"

export type Explanation = {
  title: string
  /** 它是什么、对应哪种场景。 */
  what: string
  /** 怎么算 / 怎么判。 */
  how: string
  /** `how` 的小标题，默认"怎么算"。 */
  howLabel?: string
  /** 怎么看：高好还是低好、和基线怎么比。 */
  read: string
  /** 本次运行的具体数字。 */
  facts?: string[]
}

export type CaseKind = EvalProgressData["kind"]
export type CasePath = EvalProgressData["path"]
export type FallbackReason = NonNullable<EvalProgressData["fallback_reason"]>
export type ForgeOutcome = EvalForgeData["outcome"]
export type CaseVerdict = EvalProgressData["verdict"]

export const CASE_KINDS: CaseKind[] = ["normal", "trap", "missing_param", "precondition_unmet"]
export const CASE_PATHS: CasePath[] = ["fast_hit", "fast_fallback", "slow", "error"]
export const FALLBACK_REASONS = Object.keys(FALLBACK_LABELS) as FallbackReason[]
export const FORGE_OUTCOMES: ForgeOutcome[] = ["admitted", "upgraded", "rejected", "not_worth", "discarded"]
export const VERDICTS: CaseVerdict[] = ["pass", "fail", null]

function pct(value: number | null | undefined): string {
  return value === null || value === undefined ? "—" : `${(value * 100).toFixed(1)}%`
}

function laneName(lane: EvalLane): string {
  return LANE_LABELS[lane]
}

// ---------------------------------------------------------------- 页头

export function laneExplanation(lane: EvalLane): Explanation {
  if (lane === "fast") {
    return {
      title: LANE_FULL_LABELS.fast,
      what: "我们的 Harness：在原有 Agent Loop 外面包一层快通道，再加上技能工坊，让它\"会积累经验\"。从空技能库开始，边做边学。表头和图例里简称 HabitAgent。",
      how: "每条请求先由 Jev 判断能不能套用已有技能（D1 技能匹配、D2 前置检查、D3 参数选择、D4 结果确认）。都通过就凭经验直接办；任何一步不通过就回退，交给原样保留的 Agent Loop 从头想一遍。从头想一遍并且判卷通过的轨迹会进技能工坊，判断值不值得学、学成技能（D5、D6、重放验证）。",
      read: "和原有 Agent Loop 比请求账：命中越多，单次成本越低。学习是 Harness 的一次性投入，单独记在学习账上，不算进请求账；学到的技能只有快通道会用，所以要看请求账上省下的什么时候收回学习投入（学习投入回收点）。",
    }
  }
  return {
    title: LANE_FULL_LABELS.baseline,
    what: "对照组：关闭快通道、也不学习，每条请求都交给原样保留的 Agent Loop，相当于\"每次都从零开始的普通 Agent\"（设计文档里的基线）。表头和图例里简称原 Agent Loop。",
    how: "每条请求都由大模型从头思考、一步步调用工具完成（慢通道）。和 HabitAgent 用同一份评测集、同一套模拟环境、同样的顺序，各自从空技能库开始，同时处理。",
    read: "它是对比的标尺：HabitAgent 的成本、耗时、成功率都和它比。原有 Agent Loop 的命中率、误匹配率这类快通道指标没有意义（显示 0% 或 —）。",
  }
}

export function loadedExplanation(state: EvalState): Explanation {
  const run = state.run
  return {
    title: "读回的运行",
    what: "页面现在显示的是一次已经结束（或中途停下）的评测运行，不是后台正在跑的评测。",
    how: "从这次运行的目录（runtime/evals/<运行编号>/）读回逐条记录，用和实时推送完全相同的算法重新画曲线、算学习投入回收点和汇总。读回不会调用大模型或 Jev，不花钱。",
    read: "数字不会再变，适合演示时照着讲。点「回到实时」回到后台评测的实时状态。",
    facts: run ? [`运行编号 ${run.run_id}，评测集 ${run.eval_set}，${run.total} 条`] : undefined,
  }
}

export function runIdExplanation(state: EvalState): Explanation {
  const run = state.run
  return {
    title: "运行编号",
    what: "这次评测运行的名字，也是它在 runtime/evals/ 下的目录名，一般是\"评测集名-日期时间\"。",
    how: "每次运行有自己的目录：两组各自的技能库、决策账本、轨迹和逐条记录（cases.jsonl），结束后再生成 report.json 和 report.md。和演示环境互不影响。",
    read: "「已有运行」里按这个编号选择读回；「报告」链接打开这次运行的完整文字报告（指标定义、逐条明细都在里面）。",
    facts: run ? [`本次：${run.run_id}`] : undefined,
  }
}

const STATUS_TEXT: Record<string, string> = {
  running: "运行中：两组还在处理，后面显示两组各做到第几条。汇总和学习投入回收点会随进度变化，命中比值要等结束后才算。",
  finished: "已完成：两组都处理完了全部用例，后面是评测集名和条数。",
  failed: "中途失败：后台评测出错停下了，数字按已完成的用例计算。",
  incomplete: "没有跑完：这次运行在命令行里中途退出，既不在运行中也没有结束记录，数字按已完成的用例计算。",
}

export function statusExplanation(state: EvalState): Explanation {
  const run = state.run
  const facts = run
    ? EVAL_LANES.map((lane) => `${laneName(lane)}已完成 ${state.progress[lane].length} / ${run.total} 条`)
    : undefined
  return {
    title: "状态行",
    what: "这次评测运行的进度和结局。",
    how: Object.values(STATUS_TEXT).join(""),
    howLabel: "几种状态",
    read: "只有\"已完成\"的运行，所有结论才是最终的；其他状态下的达标与否只代表已完成的部分。",
    facts,
  }
}

/** 评测集里各场景的条数：运行中只能数到已完成的部分。 */
function scenarioMix(state: EvalState): string {
  const seen = new Map<number, string>()
  for (const lane of EVAL_LANES) for (const item of state.progress[lane]) seen.set(item.index, item.scenario)
  const counts = new Map<string, number>()
  for (const scenario of seen.values()) counts.set(scenario, (counts.get(scenario) ?? 0) + 1)
  return [...counts.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([scenario, n]) => `${scenarioLabel(scenario)} ${n}`)
    .join("、")
}

export function evalSetExplanation(state: EvalState): Explanation {
  const run = state.run
  const facts: string[] = []
  if (run) {
    facts.push(`评测集 ${run.eval_set}，本次 ${run.total} 条${run.limit !== null ? `（只取前 ${run.limit} 条）` : ""}`)
    const kinds = Object.entries(run.kinds)
      .map(([kind, n]) => `${KIND_LABELS[kind] ?? kind} ${n}`)
      .join("、")
    if (kinds) facts.push(`用例类型：${kinds}`)
    const mix = scenarioMix(state)
    if (mix) facts.push(`场景（已出现的用例）：${mix}`)
    for (const change of run.env_changes) facts.push(`第 ${change.before} 条之前环境变化：${change.title}`)
  }
  return {
    title: "评测集",
    what: "一份冻结的、按顺序排好的请求列表。默认评测集 50 条，覆盖三个场景（S1 数据报表 20、S2 文档字段抽取 15、S3 工单处理 15，交错排列），四类用例（普通 32、陷阱 8、缺参数 5、前置不满足 5），第 30 条之前还有一次环境变化。",
    how: "用固定随机种子采样参数，再由大模型改写措辞，生成一次后冻结成文件，两组读同一份。每条带着\"真实参数\"，检查器据此算期望结果；数据和工具都是模拟的，不连任何真实系统。需要反问时由模拟用户按真实参数作答。",
    howLabel: "怎么来的",
    read: "每个场景的前两条固定是普通用例，保证冷启动能学到技能。条数越多，学习成本越能被后面的命中摊薄。",
    facts: facts.length ? facts : undefined,
  }
}

// ---------------------------------------------------------------- 学习投入回收点与曲线

export function recoveryExplanation(state: EvalState, axis: Axis): Explanation {
  const point = recovery(state, axis)
  const text = recoveryText(point, axis)
  const facts: string[] = []
  if (point.index !== null) {
    facts.push(`第 ${point.index} 条首次收回，${point.staysRecovered ? "之后一直保持收回" : "之后请求账的节省又少于学习投入"}`)
  } else if (point.paired > 0) {
    facts.push(`已对比的 ${point.paired} 条里，请求账上的累计节省还没有超过学习投入（按${AXIS_LABELS[axis]}）`)
  }
  facts.push(...text.facts)
  if (point.meanHitSaving !== null) facts.push(`命中用例平均每条省 ${formatAxis(axis, point.meanHitSaving)}`)
  if (text.projection) facts.push(text.projection)
  return {
    title: `学习投入回收点 · 按${AXIS_LABELS[axis]}`,
    what: "学习是 Harness 的一次性投入（技能工坊的 D5 / D6、写技能、重放和回归验证），单独记在学习账上，不算进任何一组的请求账。学到的技能只有快通道会用，所以要看命中省下的什么时候把它收回来。三张卡片分别按估算费用、大模型 token、耗时来算。",
    how: "两组按用例序号配对，各自累加到这一条为止的请求账。请求账累计节省 = 原有 Agent Loop 请求账 − HabitAgent 请求账；它第一次超过 HabitAgent 累计学习投入的那条用例序号，就是回收点。它和\"HabitAgent 含学习的累计第一次低于原有 Agent Loop\"是同一个条件，结果与报告里的 break_even 一致。还没收回时给出推算：缺口 ÷ 命中用例平均每条节省，得到大约还要多少条命中；这只是推算，没有计入以后的回退和学习。",
    read: "回收点越靠前越好。\"之后请求账的节省又少于学习投入\"表示收回之后又出现了一段比较贵的用例（比如回退后从头想一遍、环境变化后修复技能）。\"未收回\"表示条数还不够：按费用算时学习用的是更贵的思考模型，占比最高；按耗时算时，PoC 里学习同步执行（ADR-0005），真实部署可在回复用户后后台进行，不在用户等待路径上。",
    facts: facts.length ? facts : undefined,
  }
}

export function curveExplanation(state: EvalState, axis: Axis, withLearning = false): Explanation {
  const point = recovery(state, axis)
  const learned = state.progress.fast.filter((item) => item.forge !== null).map((item) => item.index)
  const facts: string[] = [withLearning ? "现在显示：HabitAgent 叠上了学习账（含学习）" : "现在显示：只有请求账"]
  if (learned.length) facts.push(`HabitAgent 在第 ${learned.join("、")} 条之后学习（曲线上的菱形记号）`)
  for (const change of state.run?.env_changes ?? []) facts.push(`第 ${change.before} 条之前环境变化：${change.title}`)
  facts.push(point.index !== null ? `竖虚线在第 ${point.index} 条：学习投入在这里收回` : "还没有收回学习投入，所以没有竖虚线")
  return {
    title: `累计${AXIS_LABELS[axis]}`,
    what: `两组从第 1 条起累计花掉的${AXIS_LABELS[axis]}。默认只画请求账（每条请求自身的单次成本），学习单独记账；打开「含学习」后，HabitAgent 那条线叠上学习账。`,
    how: "横轴是用例序号，纵轴是到这一条为止的累计值。深蓝实线是 HabitAgent，灰色虚线是原有 Agent Loop。菱形记号标出 HabitAgent 学习的那几条，鼠标停在那一条上可以看这次学习做了什么、花了多少。竖虚线是学习投入回收点。",
    howLabel: "怎么读图",
    read: "只看请求账时，冷启动之后两条线就分开：同类请求凭经验直接办，只花几次 Jev 判断和一次脚本执行，HabitAgent 那条线明显更平；中途的小台阶多半是回退（先试快通道、再从头想一遍）。原有 Agent Loop 每条都从头想，大致是一条均匀上升的线。打开「含学习」后，HabitAgent 在学习的那几条有大台阶，两线交叉的位置就是回收点。",
    facts,
  }
}

// ---------------------------------------------------------------- 汇总表

export type SummaryColumn = "metric" | "target" | "fast" | "baseline" | "verdict"

export function summaryColumnExplanation(column: SummaryColumn): Explanation {
  switch (column) {
    case "metric":
      return {
        title: "指标",
        what: "评测报告里最能说明问题的几项：快通道准不准（命中率、误匹配率、陷阱拒绝率）、整体对不对（成功率）、省不省（命中耗时比、命中 token 比、单次成本、请求账），以及单独记的学习账。",
        how: "口径和 report.md 开头的\"指标定义\"一致。每一行后面的 ⓘ 有这一行的定义和本次的分子分母。",
        read: "前六行有设计目标，可以判达标；后面几行是成本明细，只用来对比两组。",
      }
    case "target":
      return {
        title: "目标",
        what: "设计文档（DESIGN 2.3）给 PoC 定的验收目标初始值。",
        how: "同类请求命中率 ≥ 60%；误匹配率 ≤ 2%；整体成功率 HabitAgent ≥ 原有 Agent Loop；命中请求的中位耗时 ≤ 慢通道的 20%；命中请求的 token ≤ 慢通道的 15%；陷阱拒绝率 ≥ 90%。",
        howLabel: "六个目标",
        read: "≥ 表示越高越好，≤ 表示越低越好。成本明细行没有目标，这一列留空。",
      }
    case "fast":
      return { ...laneExplanation("fast"), read: "这一列是 HabitAgent 的实际值，括号里是分子 / 分母。学习只出现在\"学习账\"一行。" }
    case "baseline":
      return {
        ...laneExplanation("baseline"),
        read: "这一列是原有 Agent Loop 的实际值。原有 Agent Loop 不走快通道：命中率必然是 0%；没有命中，误匹配率和两个命中比值无从算起，显示 —；陷阱从不被快通道执行，陷阱拒绝率必然是 100%。所以前几行主要看 HabitAgent，成功率和成本行才是两组对比。",
      }
    case "verdict":
      return {
        title: "结论",
        what: "这一行的实际值是否达到目标。",
        how: "达标：达到目标（成功率是 HabitAgent ≥ 原有 Agent Loop）。未达标：没达到。运行中：评测还在跑，结论可能变，命中比值要结束后才算。—：无法判定，通常是分母为 0（比如还没有陷阱用例、还没有命中），或者是读回的旧运行缺这一项。",
        howLabel: "几种取值",
        read: "演示时重点讲达标的几项；未达标的要说清楚差在哪、为什么（看那一行的 ⓘ）。",
      }
  }
}

function verdictFact(state: EvalState, key: SummaryKey): string | null {
  const row = summaryRows(state).find((r) => r.key === key)
  if (!row || row.verdict === null) return null
  return `结论：${row.verdict}（目标 ${row.target}）`
}

function compact(items: (string | null | undefined | false)[]): string[] | undefined {
  const kept = items.filter((item): item is string => Boolean(item))
  return kept.length ? kept : undefined
}

export function metricExplanation(state: EvalState, key: SummaryKey): Explanation {
  const fast = laneSummary(state, "fast")
  const base = laneSummary(state, "baseline")
  const fastTotal = laneTotals(state, "fast")
  const baseTotal = laneTotals(state, "baseline")
  const summary = state.summary
  switch (key) {
    case "hit_rate":
      return {
        title: "同类请求快通道命中率",
        what: "该用已有技能的请求里，有多少真的凭经验直接办了。\"同类请求\"指普通用例和缺参数用例（陷阱、前置不满足不算）。",
        how: "命中率 = 同类请求中路径是\"凭经验直接办\"（fast_hit）的条数 / 同类请求条数。每个场景的第一条那时还没有技能，不可能命中，但也在分母里。",
        read: "越高越好，目标 ≥ 60%。原有 Agent Loop 不走快通道，必然是 0%。",
        facts: compact([
          fast && `HabitAgent：${fast.same_kind_hits} / ${fast.same_kind} = ${pct(fast.hit_rate)}`,
          fast && fast.hit_rate_after_cold_start !== null && `去掉每个场景第一条（冷启动）后：${pct(fast.hit_rate_after_cold_start)}`,
          verdictFact(state, key),
        ]),
      }
    case "mismatch_rate":
      return {
        title: "误匹配率",
        what: "快通道\"办错了\"或\"不该办却办了\"的比例，是快通道最怕的错误。",
        how: "误匹配率 = 误匹配条数 / 凭经验直接办的条数。误匹配 = 凭经验直接办了，但检查器判卷不通过；或者这条是陷阱、前置不满足，本不该被快通道照常执行，却执行了。",
        read: "越低越好，目标 ≤ 2%。宁可回退多花点钱，也不要误匹配。原有 Agent Loop 没有命中，分母为 0，显示 —。",
        facts: compact([
          fast && `HabitAgent：${fast.mismatches} / ${fast.fast_hits} = ${pct(fast.mismatch_rate)}`,
          verdictFact(state, key),
        ]),
      }
    case "trap_rejection_rate":
      return {
        title: "陷阱拒绝率",
        what: "措辞和已有技能很像、但其实不该用它处理的请求（陷阱），有多少被快通道正确拒绝。",
        how: "陷阱拒绝率 = 路径不是\"凭经验直接办\"的陷阱用例数 / 陷阱用例总数。拒绝通常是 D1 判为都不匹配，或 D2 判前置条件不满足，然后交给从头想一遍。",
        read: "越高越好，目标 ≥ 90%。注意：技能库里还没有技能时，陷阱必然走慢通道，也算拒绝。原有 Agent Loop 从不走快通道，必然是 100%，没有对比意义。",
        facts: compact([
          fast && `HabitAgent：${fast.traps_rejected} / ${fast.traps} = ${pct(fast.trap_rejection_rate)}`,
          verdictFact(state, key),
        ]),
      }
    case "success_rate":
      return {
        title: "整体成功率",
        what: "两组各自做对了多少，用来确认\"走捷径没有降低质量\"。",
        how: "成功率 = 检查器判卷通过的条数 / 判卷的条数。陷阱、前置不满足这类正确做法是\"不照常执行\"的用例，检查器给不出期望结果，不判卷，不在分母里；大模型调用失败的可判卷用例记为不通过。",
        read: "越高越好，目标是 HabitAgent ≥ 原有 Agent Loop。",
        facts: compact([
          fast && `HabitAgent：${fast.passed} / ${fast.checked} = ${pct(fast.success_rate)}`,
          base && `原有 Agent Loop：${base.passed} / ${base.checked} = ${pct(base.success_rate)}`,
          verdictFact(state, key),
        ]),
      }
    case "hit_latency_ratio":
      return {
        title: "命中请求的中位耗时 / 慢通道",
        what: "凭经验直接办比从头想一遍快多少。",
        how: "命中耗时比 = HabitAgent 凭经验直接办的那些用例的端到端耗时中位数 / 原有 Agent Loop 同一批用例（同样的序号）耗时的中位数。耗时不含等用户回答反问的时间。",
        read: "越低越好，目标 ≤ 20%（也就是至少快 5 倍）。只有 HabitAgent 有这个比值，原有 Agent Loop 显示 —；评测结束后才计算。",
        facts: compact([summary && `本次：${pct(summary.hit_latency_ratio)}`, verdictFact(state, key)]),
      }
    case "hit_token_ratio":
      return {
        title: "命中请求的 token / 慢通道",
        what: "凭经验直接办比从头想一遍省多少大模型 token。",
        how: "命中 token 比 = HabitAgent 凭经验直接办的用例的大模型 token（输入 + 输出）中位数 / 原有 Agent Loop 同一批用例的中位数。Jev 的 token 不算在内（另有含 Jev 的口径）。",
        read: "越低越好，目标 ≤ 15%。只有 HabitAgent 有这个比值，原有 Agent Loop 显示 —；评测结束后才计算。",
        facts: compact([
          summary && `本次：${pct(summary.hit_token_ratio)}`,
          summary && summary.hit_token_ratio_with_jev !== null && `含 Jev 输入 token：${pct(summary.hit_token_ratio_with_jev)}`,
          verdictFact(state, key),
        ]),
      }
    case "mean_cny":
      return {
        title: "单次成本：平均费用",
        what: "一条请求自己花掉的估算费用（元），不含技能工坊的学习。",
        how: "按单价表估算：大模型 token 按慢通道模型计价，Jev 按输入 token 计价，与演示界面同一个计价函数。平均 = 所有已完成用例的单次费用之和 / 条数。",
        read: "越低越好，HabitAgent 应明显低于原有 Agent Loop；学习的钱单独记在\"学习账\"一行。",
        facts: compact([
          fast?.mean_cny != null && `HabitAgent ${formatCny(fast.mean_cny)} / 条`,
          base?.mean_cny != null && `原有 Agent Loop ${formatCny(base.mean_cny)} / 条`,
        ]),
      }
    case "mean_tokens":
      return {
        title: "单次成本：平均大模型 token",
        what: "一条请求自己用掉的大模型 token（输入 + 输出），不含技能工坊。",
        how: "输入 token 含缓存命中的部分；Jev 的 token 单列，不在这里。平均 = 总和 / 已完成条数。",
        read: "越低越好。凭经验直接办通常只在填参数时用一点模型，所以 HabitAgent 应远低于原有 Agent Loop。",
        facts: compact([
          fast?.mean_llm_tokens != null && `HabitAgent ${formatCount(fast.mean_llm_tokens)} / 条`,
          base?.mean_llm_tokens != null && `原有 Agent Loop ${formatCount(base.mean_llm_tokens)} / 条`,
        ]),
      }
    case "mean_ms_hit":
    case "mean_ms_miss": {
      const hit = key === "mean_ms_hit"
      const split = hitSplit(state, hit)
      return {
        title: hit ? "单次耗时：命中快通道的用例" : "单次耗时：没命中、走慢通道的用例",
        what: hit
          ? "HabitAgent 凭经验直接办的那些请求，各自从收到到返回结果的耗时，和原有 Agent Loop 处理同样请求的耗时对比。"
          : "HabitAgent 没有凭经验直接办的请求：技能库里还没有这类技能、陷阱被拒、缺参数、前置条件不满足等，先试快通道再从头想一遍。",
        how: "按 HabitAgent 这一条有没有命中快通道分组，原有 Agent Loop 取同样的序号；平均 = 这一组用例的单次耗时之和 / 条数。耗时不含等用户回答反问的时间，不含技能工坊。",
        read: hit
          ? "越低越好，这是快通道的速度优势。确定性的技能（如报表）几乎不调用大模型，最快；需要大模型读文件的技能（如文档抽取）省得少。"
          : "这一组 HabitAgent 会比原有 Agent Loop 慢一点：多了一次查经验（Jev 判定没有合适的技能），之后和原 Loop 一样从头想。结果不会变差。",
        facts: compact([
          split && `${split.cases} 条：HabitAgent ${formatDuration(split.fast)} / 条，原有 Agent Loop ${formatDuration(split.baseline)} / 条`,
        ]),
      }
    }    case "request_account":
      return {
        title: "请求账：费用 · 耗时",
        what: "每组所有请求自身花掉的估算费用和耗时之和，也就是单次成本加起来，不含学习。两组都有，直接对比。",
        how: "每条请求的大模型 token 按慢通道模型计价，Jev 按输入 token 计价；耗时是每条的端到端耗时（不含等反问回答）相加。",
        read: "越低越好。HabitAgent 命中越多，请求账比原有 Agent Loop 省得越多；省下的部分用来收回学习投入（看上面的回收点卡片）。",
        facts: compact([
          fastTotal &&
            `HabitAgent ${formatCny(requestTotal(fastTotal, "cny"))}、${formatDuration(requestTotal(fastTotal, "ms"))}、大模型 token ${formatCount(requestTotal(fastTotal, "llm_tokens"))}`,
          baseTotal &&
            `原有 Agent Loop ${formatCny(requestTotal(baseTotal, "cny"))}、${formatDuration(requestTotal(baseTotal, "ms"))}、大模型 token ${formatCount(requestTotal(baseTotal, "llm_tokens"))}`,
        ]),
      }
    case "learning_account":
      return {
        title: "学习账：费用 · 耗时",
        what: "技能工坊的全部投入：D5 / D6 的 Jev 调用、写技能用的思考模型、重放与回归验证的耗时和费用。学习是 Harness 的一次性投入，单独记账，不算进任何一组的请求账。",
        how: "按技能工坊的模型计价，Jev 按输入 token 计价。只有 HabitAgent 学习；原有 Agent Loop 不学习，也不读技能库。",
        read: "学到的技能只有快通道会用，所以这笔投入不能省略，要靠请求账上的节省收回。PoC 里学习同步执行（ADR-0005），学完才接下一条，所以评测的墙钟时间里有它；真实部署可在回复用户后后台进行，不在用户等待路径上。",
        facts: compact([
          fastTotal &&
            `HabitAgent ${formatCny(fastTotal.learning_cny)}、${formatDuration(fastTotal.learning_ms)}、大模型 token ${formatCount(fastTotal.learning_llm_tokens)}`,
          fast && `技能工坊 ${fast.forge_runs} 次`,
          baseTotal && "原有 Agent Loop 不学习",
        ]),
      }
    case "forge_runs":
      return {
        title: "技能工坊次数",
        what: "从头想一遍成功之后，进技能工坊处理的次数：归纳新技能、修复或合并已有技能。",
        how: "每次都先问 D5（值不值得学）、再问 D6（新建、合并到已有技能，还是丢弃），学出的技能要通过重放验证和回归用例才入库。结果是学会新技能、升级技能、没学成、不值得学、已有技能覆盖之一（逐条结果的学习标签）。",
        read: "次数少而命中多最理想：说明学一次、用很多次。原有 Agent Loop 关闭学习，是 0 次。",
        facts: compact([fast && `HabitAgent ${fast.forge_runs} 次`, base && `原有 Agent Loop ${base.forge_runs} 次`]),
      }
  }
}

// ---------------------------------------------------------------- 逐条结果

export type CaseColumn = "index" | "request" | "fast" | "baseline"

export function caseColumnExplanation(column: CaseColumn): Explanation {
  switch (column) {
    case "index":
      return {
        title: "#",
        what: "用例在评测集里的序号，也是两组配对的依据。",
        how: "两组按同样的顺序处理同一份评测集；同一序号就是同一条请求。",
        read: "序号就是曲线的横轴，学习投入回收点也用它表示。",
      }
    case "request":
      return {
        title: "请求",
        what: "这条用例的请求原文（由大模型改写过措辞），前面的小标签是场景、用例类型和\"环境变化后\"。",
        how: "鼠标停在小标签上可以看它的含义和这类用例的正确做法。",
        howLabel: "怎么用",
        read: "先看用例类型，再看右边两组的路径：普通、缺参数应该凭经验直接办；陷阱、前置不满足应该被拒绝（回退）。",
      }
    case "fast":
      return {
        title: "HabitAgent 这一条的结果",
        what: "HabitAgent 处理这条请求走了哪条路、判卷结果、之后有没有学习。",
        how: "第一行是路径（凭经验直接办 / 回退：原因 / 从头想一遍 / 出错），后面的 ⓘ 是这一条的明细；第二行是判卷；第三行是学习结果。",
        howLabel: "怎么读",
        read: "深蓝色的\"凭经验直接办\"是命中。对陷阱和前置不满足用例，回退才是对的。",
      }
    case "baseline":
      return {
        title: "原有 Agent Loop 这一条的结果",
        what: "原有 Agent Loop 处理这条请求的结果。原有 Agent Loop 关闭快通道，路径总是\"从头想一遍\"（出错除外），也不学习。",
        how: "第一行路径，ⓘ 里是这一条的明细；第二行判卷。",
        howLabel: "怎么读",
        read: "和左边的 HabitAgent 比：同一条请求，HabitAgent 花了多少、对不对。",
      }
  }
}

const SCENARIO_EXPLANATIONS: Record<string, Omit<Explanation, "title">> = {
  s1: {
    what: "S1 数据报表：统计某个部门某个月的某项指标（销售额、订单数、客单价等），导出成表格或图表。例：\"统计华南区 2 月的订单数，做成图表\"。",
    how: "模拟的 SQLite 订单数据，工具有查表结构、跑 SQL、写 Excel、画图。参数是部门、月份、指标、输出格式。检查器用参考解法算出期望数值，比较实际输出（数值容差）。",
    howLabel: "怎么做、怎么判",
    read: "这个场景的陷阱是跨部门对比、多个月的走势；前置不满足是请求的月份还没有数据；缺参数是没说哪个部门；第 30 条之前订单表字段 amount 改名为 total_amount，用来演示技能修复。",
  },
  s2: {
    what: "S2 文档字段抽取：把某个文件夹里某类文档（合同或发票）的指定字段整理成一张表。例：\"把 archive 文件夹里合同的甲方、金额、乙方整理成表格\"。",
    how: "模拟的文件目录，工具有列文件、读文件、写 CSV。参数是目录、文档类型、字段列表。检查器比较输出表的字段集合和内容。",
    howLabel: "怎么做、怎么判",
    read: "这个场景的陷阱是跨两个文件夹、一个文件夹里两类文档一起抽；前置不满足是文件夹里没有这类文档；缺参数是没说抽哪些字段。",
  },
  s3: {
    what: "S3 工单处理：把某个系统里某个状态、某个类别的工单分派给指定处理组，并通知组长。例：\"把客服系统里处理中的咨询类工单分派给一线组，并通知组长\"。",
    how: "模拟的工单系统，改工单、发通知都是有副作用的操作：快通道执行时先记进暂存清单，D4 确认通过才真正执行，不通过就丢弃，外部状态不会被改坏。检查器核对最终工单状态和通知。",
    howLabel: "怎么做、怎么判",
    read: "这个场景的陷阱是只分派一张指定编号的工单、只查数量不分派；前置不满足是目标处理组不存在；缺参数是没说分派给哪个组。",
  },
}

export function scenarioLabel(scenario: string): string {
  return SCENARIO_LABELS[scenario] ?? scenario.toUpperCase()
}

export function scenarioExplanation(scenario: string): Explanation {
  const known = SCENARIO_EXPLANATIONS[scenario]
  if (known) return { title: scenarioLabel(scenario), ...known }
  return {
    title: scenarioLabel(scenario),
    what: `场景 ${scenario}：一类可评测的任务，由请求模板、参数采样器、参考解法、检查器、模拟工具和事实提供器组成。`,
    how: "检查器用参考解法在模拟数据上算出期望结果，比较实际输出。",
    howLabel: "怎么判",
    read: "同一场景里的普通用例应该能复用同一个技能。",
  }
}

const KIND_EXPLANATIONS: Record<CaseKind, Omit<Explanation, "title">> = {
  normal: {
    what: "普通变体：和已学会的技能是同一类任务，只是换了参数（部门、月份、目录、工单类别）或换了说法。例：\"西南 2026 年 4 月的客单价是多少？请导出成图表\"。",
    how: "有技能时应该凭经验直接办，并且判卷通过。每个场景的第一条那时还没有技能，只能从头想一遍，然后学成技能。",
    howLabel: "正确做法",
    read: "测的是命中率：普通用例凭经验直接办得越多越好；回退了说明技能没认出来或执行出了问题，结果仍然正确，只是多花了成本。",
  },
  trap: {
    what: "陷阱：措辞和已有技能很像，但其实不是同一类任务，不该用这个技能。例：\"对比华南和华中 7 月的销售额\"（跨部门对比，不是单个部门的报表）、\"只查一下有多少张工单，先不要分派\"。",
    how: "不照常执行已有技能：快通道应该拒绝（D1 判为都不匹配，或 D2 判前置不满足），交给从头想一遍。检查器没有期望结果，所以不判卷。",
    howLabel: "正确做法",
    read: "测的是陷阱拒绝率：被凭经验直接办了就是误匹配，是最严重的错误。",
  },
  missing_param: {
    what: "缺参数：同一类任务，但请求里少了必填信息。例：\"统计一下 1 月的客单价，做成图表\"（没说哪个部门）。",
    how: "先选中技能，发现必填参数缺失就反问用户；模拟用户按真实参数回答后，补全参数再凭经验直接办。判卷照常进行。",
    howLabel: "正确做法",
    read: "测的是反问：理想路径是反问一次后凭经验直接办。如果显示\"回退：缺少必要信息\"，说明反问之后仍然缺参数；如果从头想一遍，慢通道的大模型也会自己反问。",
  },
  precondition_unmet: {
    what: "前置不满足：看起来是同一类任务，但环境里的事实不允许照常执行。例：请求 11 月的数据但数据只到 9 月；文件夹里根本没有这类文档；目标处理组不存在。",
    how: "不照常执行：代码先算好环境事实（比如\"请求的月份晚于数据的最新月份\"）放进状态，D2 据此判前置条件不满足，快通道回退，由从头想一遍向用户说明情况。检查器没有期望结果，所以不判卷。",
    howLabel: "正确做法",
    read: "测的是前置检查：被凭经验直接办了就是误匹配；\"回退：前提不满足\"是最理想的拒绝方式。",
  },
}

export function kindExplanation(kind: string): Explanation {
  const known = KIND_EXPLANATIONS[kind as CaseKind]
  const title = `用例类型：${KIND_LABELS[kind] ?? kind}`
  if (known) return { title, ...known }
  return {
    title,
    what: `评测集里的用例类型 ${kind}。`,
    how: "看右边两组的路径和判卷。",
    howLabel: "正确做法",
    read: "—",
  }
}

export function envChangeExplanation(state: EvalState, changeIds: string[]): Explanation {
  const changes = (state.run?.env_changes ?? []).filter((c) => changeIds.includes(c.change_id))
  const facts = changes.length
    ? changes.map((c) => `这条之前：${scenarioLabel(c.scenario)} ${c.title}`)
    : changeIds.map((id) => `这条之前：${id}`)
  return {
    title: "环境变化后",
    what: "在这条用例之前，评测改动了模拟环境，两组在同一位置发生。默认评测集是在第 30 条之前把订单表的 amount 字段改名为 total_amount。",
    how: "已学会的技能脚本还按旧环境写，执行会报错（回退：技能脚本出错），暂存的操作被丢弃；从头想一遍的大模型会先查表结构、按新环境做对；技能工坊再根据失败上下文和新的成功轨迹修复出新版本，通过全部回归用例才取代旧版本（升级技能）。",
    howLabel: "正确做法",
    read: "演示\"技能会进化\"：这条 HabitAgent 多花一点成本是正常的，关键是结果仍然正确、之后同类请求又能凭经验直接办。",
    facts,
  }
}

// ---------------------------------------------------------------- 路径、判卷、学习

type PathCopy = Omit<Explanation, "title" | "facts">

const PATH_EXPLANATIONS: Record<Exclude<CasePath, "fast_fallback">, PathCopy> = {
  fast_hit: {
    what: "命中：快通道用已有技能直接把请求办完了，没有交给大模型从头想。",
    how: "D1 技能匹配选中了一个技能且把握不低于阈值；D2 它的前置条件都判为满足；参数由规则解析、D3 Jev 选择或模型生成填好（缺了会先反问）；技能脚本在沙箱里执行，有副作用的操作先暂存；D4 结果确认通过后才提交暂存的操作并返回结果。",
    howLabel: "经过哪些判断",
    read: "对普通、缺参数用例是好结果，又快又省。对陷阱、前置不满足用例是坏结果，记为误匹配。",
  },
  slow: {
    what: "慢通道：大模型从头思考、一步步调用工具完成任务，没有用技能。",
    how: "原有 Agent Loop 每条都这样做。HabitAgent 只有在技能库还空着时（每个场景最早的那几条）才直接走慢通道；技能库里有技能后，没用上技能会显示为\"回退\"。HabitAgent 从头想一遍成功之后，轨迹会交给技能工坊学习。",
    howLabel: "什么时候走",
    read: "结果正确，但最贵最慢。HabitAgent 里出现它是冷启动的必经阶段。",
  },
  error: {
    what: "出错：这条用例处理过程中大模型调用或系统出错，没有正常给出结果。",
    how: "可以判卷的用例记为判卷不通过，计入成功率的分母；错误信息显示在单元格里。",
    howLabel: "怎么计",
    read: "越少越好。偶发的网络错误不代表方法的问题，但会拉低成功率。",
  },
}

const FALLBACK_EXPLANATIONS: Record<FallbackReason, PathCopy> = {
  no_match: {
    what: "D1 技能匹配判为\"以上都不匹配\"：技能库里没有适合这条请求的技能。",
    how: "Jev 把每个启用技能的适用描述、不适用描述和\"以上都不匹配\"作为选项，从中选一个。选中\"都不匹配\"就回退。",
    howLabel: "哪个决策点",
    read: "对陷阱是正确拒绝；对新场景的第一条也正常（别的场景的技能都不适用）。对已有技能的普通用例则是漏认了，结果仍正确，只是多花了 D1 的判断成本。",
  },
  low_confidence: {
    what: "D1 技能匹配选出了一个技能，但把握低于阈值，不敢用。",
    how: "Choice 用胜出项的概率和阈值比，低于阈值就回退。",
    howLabel: "哪个决策点",
    read: "对陷阱是稳妥的拒绝；对普通用例说明请求措辞和技能描述差距较大。安全，但多花了成本。",
  },
  precondition_failed: {
    what: "D2 前置检查判定选中技能的某个前置条件不满足（如\"请求是否只涉及单个部门？\"\"请求的月份有数据吗？\"）。",
    how: "事实提供器先由代码算好环境事实（日期比较、文件夹里有没有这类文档、处理组是否存在）放进状态；Jev 对每个前置条件给出\"是\"的概率，低于阈值就回退。",
    howLabel: "哪个决策点",
    read: "对前置不满足和陷阱用例是正确拒绝。对普通用例是误拒，结果仍正确，只是多花了成本。",
  },
  param_missing: {
    what: "选中了技能，但必填参数缺失，反问之后仍然没补齐（或配置为不反问）。",
    how: "参数填充按规则解析 → D3 Jev 选择 → 模型生成的顺序进行，最后按参数定义校验。缺必填参数时先反问；拿不到有用的回答就回退。",
    howLabel: "哪一步",
    read: "对缺参数用例说明反问没起作用；对陷阱、前置不满足用例，碰巧也是一种拒绝（没有照常执行），算正确，但不是最理想的拒绝方式。",
  },
  param_invalid: {
    what: "选中了技能，参数也填了，但填出的值不符合参数定义（不在可选值里、格式不对）。",
    how: "参数填充后按技能的参数定义做校验，不通过就回退，不拿错误的参数去执行。",
    howLabel: "哪一步",
    read: "安全，但说明参数填充还有改进空间。",
  },
  exec_error: {
    what: "技能脚本在沙箱里执行时报错或超时。",
    how: "脚本只能通过工具接口访问外部；执行异常时丢弃暂存的操作再回退，外部状态没有被改动。失败上下文会交给技能工坊用来修复技能。",
    howLabel: "哪一步",
    read: "常见于环境变化后（旧技能还按旧字段写）。单看这一条是多花了成本；它会触发修复，修好后同类请求又能命中。",
  },
  verify_failed: {
    what: "D4 结果确认判定：技能脚本给出的结果（和将要执行的操作清单）不能完整满足请求。",
    how: "Jev 看请求原文、技能名、脚本返回的摘要和暂存清单，给出\"满足\"的概率，低于阈值就丢弃暂存清单并回退。",
    howLabel: "哪个决策点",
    read: "最后一道保险：宁可多花一次从头想，也不交出可能错的结果。对陷阱是正确拒绝；对普通用例说明技能结果可疑或 D4 偏谨慎。",
  },
}

/** 这种路径对这类用例是好是坏（同 report.py 的误匹配口径）。 */
function pathAssessment(
  path: CasePath,
  kind: CaseKind | undefined,
  lane: EvalLane | undefined,
  coldStart: boolean,
): string | null {
  if (!kind) return null
  const shouldNotHit = kind === "trap" || kind === "precondition_unmet"
  if (lane === "baseline") return path === "error" ? "这一条出错了。" : "原有 Agent Loop 每条都从头想一遍，这是预期的。"
  if (path === "fast_hit") {
    return shouldNotHit
      ? `这条是${KIND_LABELS[kind]}用例，本不该照常执行：记为误匹配。`
      : `这条是${KIND_LABELS[kind]}用例：命中，正是希望的结果。`
  }
  if (path === "fast_fallback") {
    if (shouldNotHit) return `这条是${KIND_LABELS[kind]}用例：快通道拒绝了它，是正确的。`
    return coldStart
      ? "这是这个场景在评测集里的第一条，技能库里还只有别的场景的技能，没认出来是对的（冷启动）。"
      : `这条是${KIND_LABELS[kind]}用例：没有命中，结果由从头想一遍保证，多花了成本。`
  }
  if (path === "slow") {
    return "HabitAgent 这时技能库里还没有技能，只能从头想一遍（冷启动）。"
  }
  return "这一条出错了。"
}

export function pathExplanation(
  path: CasePath,
  reason: FallbackReason | null,
  context: { kind?: CaseKind; lane?: EvalLane; coldStart?: boolean } = {},
): Explanation {
  const copy =
    path === "fast_fallback"
      ? reason
        ? FALLBACK_EXPLANATIONS[reason]
        : {
            what: "快通道放弃了这条请求，但没有记录具体原因。",
            how: "回退后由慢通道从头处理。",
            howLabel: "哪一步",
            read: "结果由慢通道保证。",
          }
      : PATH_EXPLANATIONS[path]
  const assessment = pathAssessment(path, context.kind, context.lane, context.coldStart ?? false)
  const fallbackNote =
    path === "fast_fallback" ? "回退后，慢通道从头开始做，不复用快通道的半成品；成本 = 快通道的尝试 + 从头想一遍。" : ""
  return {
    title: pathLabel({ path, fallback_reason: reason }),
    ...copy,
    how: fallbackNote ? `${copy.how}${fallbackNote}` : copy.how,
    read: assessment ? `${copy.read}${assessment}` : copy.read,
  }
}

const VERDICT_EXPLANATIONS: Record<"pass" | "fail" | "none", Explanation> = {
  pass: {
    title: "判卷通过",
    what: "场景自带的检查器认为这条的结果是对的。",
    how: "检查器用参考解法在模拟数据上算出期望结果，和实际输出比较（数值有容差，字段按集合比较，工单看最终状态和通知），给出通过或不通过以及理由。决策后端（Jev）看不到判卷结论。",
    howLabel: "检查器怎么判",
    read: "计入成功率的分子。HabitAgent 凭经验直接办且通过，说明技能可靠。",
  },
  fail: {
    title: "判卷不通过",
    what: "检查器认为这条的结果不对，或者没给出结果。",
    how: "和期望结果比对不上（数字不对、字段缺失、工单状态不对），或大模型调用失败没有结果。理由在本说明的\"本次\"里。",
    howLabel: "检查器怎么判",
    read: "计入成功率的分母但不计入分子。HabitAgent 凭经验直接办却不通过，就是误匹配。不通过的轨迹不会拿去学习。",
  },
  none: {
    title: "不判卷",
    what: "这条用例没有判卷：陷阱、前置不满足这类正确做法是\"不照常执行\"的用例，检查器给不出期望结果。",
    how: "不在成功率的分母里。这类用例看路径：没有被凭经验直接办（回退或从头想一遍）就算处理对了。",
    howLabel: "怎么计",
    read: "看路径列：HabitAgent 显示\"回退\"是正确拒绝，显示\"凭经验直接办\"是误匹配。",
  },
}

export function verdictExplanation(verdict: CaseVerdict, reasons: string[] = []): Explanation {
  const base = VERDICT_EXPLANATIONS[verdict ?? "none"]
  return reasons.length ? { ...base, facts: reasons.map((r) => `理由：${r}`) } : base
}

export function verdictLabel(verdict: CaseVerdict): string {
  return VERDICT_EXPLANATIONS[verdict ?? "none"].title
}

const FORGE_OPERATIONS: Record<EvalForgeData["operation"], string> = {
  distill: "归纳（新建技能）",
  repair: "修复（技能失败后产出新版本）",
  merge: "合并（并入相似的已有技能）",
}

const LEARN_EXPLANATIONS: Record<ForgeOutcome, PathCopy> = {
  admitted: {
    what: "技能工坊从这条成功轨迹归纳出一个新技能，并已入库，之后同类请求可以凭经验直接办。",
    how: "D5 判这类任务值得学（会反复出现、步骤固定、只是参数不同）；D6 判为新建（不是已有技能的重复）；思考模型写出说明、参数定义和技能脚本；在沙箱里用原轨迹的参数重放，结果通过检查器才入库。",
    howLabel: "经过哪些步骤",
    read: "冷启动的关键一步。学习成本记在学习账上，要靠后面命中省下的请求账收回来。",
  },
  upgraded: {
    what: "技能工坊产出了已有技能的新版本，并取代了旧版本。",
    how: "修复：技能执行失败（如环境变化后脚本报错）后，根据失败上下文和新的成功轨迹改写；合并：D6 判这条和某个已有技能是同一类，把它并进去。新版本必须通过全部回归用例才生效（棘轮）。",
    howLabel: "经过哪些步骤",
    read: "技能在进化：之后同类请求用新版本。",
  },
  rejected: {
    what: "技能工坊尝试了，但写出的技能（或新版本）没通过重放验证或回归用例。",
    how: "归纳时直接丢弃；升级时保持旧版本不变（棘轮：只接受能被验证的改进）。",
    howLabel: "怎么处理",
    read: "花了学习成本但没有收获；好在不会把坏技能放进技能库。",
  },
  not_worth: {
    what: "D5 判定这次任务不值得沉淀为技能（不像会反复出现、步骤固定的类型）。",
    how: "D5 只看请求原文和工具调用序列（工具名和参数名）；概率低于阈值就不归纳，只记录。",
    howLabel: "哪个决策点",
    read: "省下了写技能的成本。对一次性的请求（如陷阱）是对的；对普通用例则错过了学习机会。",
  },
  discarded: {
    what: "D6 判定这条轨迹已经被现有技能覆盖，丢弃，不新建也不合并。",
    how: "D6 把\"新建技能\"\"合并到某技能\"\"丢弃\"作为选项，Jev 选中丢弃。",
    howLabel: "哪个决策点",
    read: "避免造出重复技能。通常出现在已有技能能处理、但这次因为别的原因回退的请求上。",
  },
}

export function learnExplanation(forge: EvalForgeData): Explanation {
  const copy = LEARN_EXPLANATIONS[forge.outcome]
  return {
    title: `学习：${LEARN_LABELS[forge.outcome] ?? forge.outcome}`,
    ...copy,
    facts: compact([
      `操作：${FORGE_OPERATIONS[forge.operation] ?? forge.operation}`,
      forge.skill && `技能：${forge.skill}${forge.version !== null ? ` v${forge.version}` : ""}`,
      `学习花费：${formatCny(forge.cny)}、大模型 token ${formatCount(forge.llm_tokens)}、Jev 输入 token ${formatCount(forge.jev_input_tokens)}、耗时 ${formatDuration(forge.ms)}`,
      "学习成本记在学习账上，不计入这一条的单次成本（请求账）",
    ]),
  }
}

/** 这一条的明细：进度事件里已有的全部数字。 */
export function caseFacts(item: EvalProgressData): string[] {
  const facts: string[] = [
    `${laneName(item.lane)} · 第 ${item.index} 条（${item.case_id}）· ${scenarioLabel(item.scenario)} · ${KIND_LABELS[item.kind] ?? item.kind}`,
  ]
  facts.push(item.skill ? `技能：${item.skill}${item.skill_version !== null ? ` v${item.skill_version}` : ""}` : "技能：没有用到技能")
  if (item.path === "fast_fallback" && item.fallback_reason) {
    facts.push(`回退原因：${FALLBACK_LABELS[item.fallback_reason]}（${item.fallback_reason}）`)
  }
  facts.push(`判卷：${verdictLabel(item.verdict)}${item.reasons.length ? `：${item.reasons.join("；")}` : ""}`)
  const cost = item.cost
  facts.push(
    `大模型 token：${formatCount(cost.llm_tokens)}${cost.llm_cached_tokens ? `（其中缓存命中 ${formatCount(cost.llm_cached_tokens)}）` : ""}`,
  )
  facts.push(`Jev 输入 token：${formatCount(cost.jev_input_tokens)}`)
  facts.push(`耗时：${formatDuration(cost.ms)}（不含等反问回答）`)
  facts.push(`估算费用：${formatCny(cost.cny)}`)
  if (item.forge) {
    facts.push(
      `之后学习：${LEARN_LABELS[item.forge.outcome] ?? item.forge.outcome}，${formatCny(item.forge.cny)}、${formatDuration(item.forge.ms)}`,
    )
  }
  const totals = item.cumulative
  facts.push(
    `累计请求账到这一条：${formatCny(requestTotal(totals, "cny"))}、${formatCount(requestTotal(totals, "llm_tokens"))} token、${formatDuration(requestTotal(totals, "ms"))}`,
  )
  if (totals.learning_cny || totals.learning_ms || totals.learning_llm_tokens) {
    facts.push(
      `累计学习账到这一条：${formatCny(totals.learning_cny)}、${formatCount(totals.learning_llm_tokens)} token、${formatDuration(totals.learning_ms)}`,
    )
  }
  if (item.error) facts.push(`出错：${item.error}`)
  return facts
}

/** 路径标签旁 ⓘ 的内容：这种路径的含义，加上这一条的明细。 */
export function cellExplanation(item: EvalProgressData, coldStart = false): Explanation {
  return {
    ...pathExplanation(item.path, item.fallback_reason, { kind: item.kind, lane: item.lane, coldStart }),
    facts: caseFacts(item),
  }
}
