/**
 * 界面状态 → 屏幕内容的纯函数：两条通道按阶段对齐、每条通道的耗时与 token、
 * 对照的慢通道记录、结论条文案、本次计量。全部只依赖 `DemoState`，便于 vitest 覆盖。
 */

import type {
  ClarificationView,
  DecisionView,
  DemoState,
  EffectsView,
  EnvChangeView,
  ParamView,
  RequestView,
  ScriptView,
  SlowRound,
  StageId,
} from "@/lib/demo-state"
import type { ContextPrunedData, CostData, FallbackData, ForgeFinishedData } from "@/lib/events.generated"

export const STAGES: { id: StageId; label: string }[] = [
  { id: "understand", label: "理解请求" },
  { id: "explore", label: "摸清数据" },
  { id: "fetch", label: "取数" },
  { id: "produce", label: "产出结果" },
  { id: "verify", label: "核对" },
]

export const FALLBACK_LABELS: Record<FallbackData["reason"], string> = {
  no_match: "没有合适的技能",
  low_confidence: "把握不够",
  precondition_failed: "前提不满足",
  param_missing: "缺少必要信息",
  param_invalid: "参数不合规",
  exec_error: "技能脚本出错",
  verify_failed: "结果没通过核对",
}

const FORGE_STAGE_LABELS: Record<string, string> = {
  decide: "判断要不要学",
  generate: "写技能",
  validate: "检查草稿",
  ast_check: "安全检查",
  replay: "重放验证",
  regression: "回归验证",
}

const FORGE_OUTCOMES: Record<ForgeFinishedData["outcome"], string> = {
  admitted: "",
  upgraded: "",
  rejected: "没有通过回归验证，保持原版本不变（棘轮）。",
  not_worth: "判断这次不值得学，只做了记录。",
  discarded: "已有技能能覆盖，这次不再新学。",
}

// ---------------------------------------------------------------- 数字

export function formatSeconds(ms: number): string {
  return `${(ms / 1000).toFixed(1)} 秒`
}

export function formatTokens(tokens: number): string {
  return tokens.toLocaleString("en-US")
}

export function formatPercent(ratio: number): string {
  return `${Math.round(ratio * 100)}%`
}

/**
 * 费用（元）：金额很小（一条慢通道请求约 0.02 元，一次 Jev 调用不到 0.001 元），不足 1 元保留
 * 4 位小数，更小的取 2 位有效数字，不会显示成 ¥0.00。与后端 `pricing.format_cny` 同一规则。
 */
export function formatCny(value: number): string {
  if (value === 0) return "¥0"
  const abs = Math.abs(value)
  if (abs >= 1) return `¥${value.toFixed(2)}`
  if (abs >= 0.0001) return `¥${value.toFixed(4)}`
  return `¥${value.toFixed(Math.ceil(-Math.log10(abs)) + 1)}`
}

export function formatSpeedup(ratio: number): string {
  return ratio >= 10 ? `${Math.round(ratio)}` : ratio.toFixed(1)
}

/** 本次 token：大模型输入 + 输出，加上 Jev 的输入（DESIGN 16 单列 Jev，界面合计展示）。 */
export function totalTokens(cost: CostData): number {
  return cost.llm_tokens.input_tokens + cost.llm_tokens.output_tokens + cost.jev_input_tokens
}

// ---------------------------------------------------------------- 通道合计

export type LaneTotals = { ms: number; tokens: number | null }

export function slowTotals(rounds: SlowRound[]): LaneTotals {
  let ms = 0
  let tokens = 0
  for (const round of rounds) {
    ms += round.latencyMs + round.calls.reduce((sum, call) => sum + (call.latencyMs ?? 0), 0)
    tokens += round.inputTokens + round.outputTokens
  }
  return { ms, tokens }
}

export function fastTotals(request: RequestView): LaneTotals | null {
  if (!request.fast) return null
  const cost = request.cost
  if (cost && request.path === "fast_hit") return { ms: cost.total_ms, tokens: totalTokens(cost) }
  if (cost && request.path === "fast_fallback") {
    const slow = slowTotals(request.slow)
    return {
      ms: Math.max(0, cost.total_ms - slow.ms),
      tokens: Math.max(0, totalTokens(cost) - (slow.tokens ?? 0)),
    }
  }
  return { ms: request.fast.jevMs + (request.fast.script?.latencyMs ?? 0), tokens: null }
}

// ---------------------------------------------------------------- 对照

/**
 * `comparable`：可以拿来算"省了多少"的对照，即同类请求（学进了同一个技能）最近一次
 * 完整走慢通道的那条。它的计量就是从头想一遍的代价；先试经验又回退的请求，计量里混着
 * 快通道那部分，所以只用来展示步骤，不用来算节省。
 */
export type Reference = { request: RequestView; number: number; own: boolean; comparable: boolean }

/**
 * 慢通道一栏展示谁的步骤：这条请求自己走了慢通道就展示自己；凭经验直接办时，优先展示
 * 同类请求最近一次从头想一遍（通常是归纳出这个技能的冷启动），其次是修复过这个技能的
 * 那次，最后才是最近任意一次从头想。
 */
export function slowReference(state: DemoState, request: RequestView): Reference | null {
  const index = state.requests.indexOf(request)
  if (request.slow.length > 0 || request.phase === "slow") {
    return { request, number: index + 1, own: true, comparable: false }
  }
  if (!request.fast) return null
  const skill = request.fast.script?.skill ?? request.fast.match?.picked ?? null
  const earlier = state.requests.slice(0, Math.max(index, 0))
  const withSlow = (r: RequestView) => r.slow.length > 0 && r.phase === "done"
  const sameKind = (r: RequestView) => withSlow(r) && skill !== null && r.forge?.skill?.name === skill
  const comparable = findLast(earlier, (r) => sameKind(r) && r.path === "slow" && r.cost !== null)
  const latest = comparable ?? findLast(earlier, sameKind) ?? findLast(earlier, withSlow)
  if (!latest) return null
  return {
    request: latest,
    number: state.requests.indexOf(latest) + 1,
    own: false,
    comparable: latest === comparable,
  }
}

function findLast<T>(items: T[], predicate: (item: T) => boolean): T | undefined {
  for (let i = items.length - 1; i >= 0; i -= 1) if (predicate(items[i])) return items[i]
  return undefined
}

// ---------------------------------------------------------------- 阶段对齐

export type FastItem =
  | { kind: "no_skill" }
  | { kind: "match"; decision: DecisionView }
  | { kind: "precondition"; decision: DecisionView }
  | { kind: "known_schema" }
  /** settled：这次反问已经有了结局（没拿到回答时界面不再显示"等待回答"）。 */
  | { kind: "clarification"; clarification: ClarificationView; settled: boolean }
  | { kind: "params"; params: ParamView[] }
  | { kind: "script"; script: ScriptView }
  | { kind: "summary"; text: string }
  | { kind: "effects"; effects: EffectsView }
  | { kind: "verify"; decision: DecisionView }
  | { kind: "fallback"; reason: FallbackData["reason"]; detail: string }

export type StageRow = {
  stage: StageId
  label: string
  fast: FastItem[]
  slow: SlowRound[]
  fastSteps: number
  slowSteps: number
}

const FALLBACK_STAGE: Record<FallbackData["reason"], StageId> = {
  no_match: "understand",
  low_confidence: "understand",
  precondition_failed: "understand",
  param_missing: "fetch",
  param_invalid: "fetch",
  exec_error: "fetch",
  verify_failed: "verify",
}

export const NO_MATCH = "none-of-the-above"

/** 选中技能的前置条件（D2 对所有技能一起问，界面只看选中的那个）。 */
export function visiblePreconditions(request: RequestView): DecisionView[] {
  const picked = request.fast?.match?.picked
  if (!request.fast || !picked || picked === NO_MATCH) return []
  return request.fast.preconditions.filter((d) => d.questionId.startsWith(`D2.${picked}.`))
}

export function stageRows(request: RequestView, reference: Reference | null): StageRow[] {
  const items: Record<StageId, FastItem[]> = {
    understand: [],
    explore: [],
    fetch: [],
    produce: [],
    verify: [],
  }
  const fast = request.fast
  if (!fast) {
    if (request.phase !== "started") items.understand.push({ kind: "no_skill" })
  } else {
    if (fast.match) items.understand.push({ kind: "match", decision: fast.match })
    for (const decision of visiblePreconditions(request)) {
      items.understand.push({ kind: "precondition", decision })
    }
    if (fast.script) items.explore.push({ kind: "known_schema" })
    const settled = request.phase === "done" || fast.fallback !== null
    for (const clarification of request.clarifications) {
      if (clarification.source === "fast_path") {
        items.fetch.push({ kind: "clarification", clarification, settled })
      }
    }
    if (fast.params.length > 0) items.fetch.push({ kind: "params", params: fast.params })
    if (fast.script) items.fetch.push({ kind: "script", script: fast.script })
    if (fast.script?.status === "ok" && fast.script.summary) {
      items.produce.push({ kind: "summary", text: fast.script.summary })
    }
    if (fast.effects) items.produce.push({ kind: "effects", effects: fast.effects })
    if (fast.verify) items.verify.push({ kind: "verify", decision: fast.verify })
    if (fast.fallback) {
      items[FALLBACK_STAGE[fast.fallback.reason]].push({ kind: "fallback", ...fast.fallback })
    }
  }
  const rounds = reference?.request.slow ?? []
  return STAGES.map(({ id, label }) => {
    const slow = rounds.filter((round) => round.stage === id)
    const fastItems = items[id]
    const fastSteps = fastItems.some((i) => i.kind !== "no_skill" && i.kind !== "fallback") ? 1 : 0
    return { stage: id, label, fast: fastItems, slow, fastSteps, slowSteps: slow.length }
  })
}

/** 慢通道某次 ask_user 调用对应的反问（按问题原文对上）。 */
export function slowClarification(request: RequestView, question: unknown): ClarificationView | null {
  return request.clarifications.find((c) => c.source === "slow_path" && c.question === question) ?? null
}

// ---------------------------------------------------------------- 计量与结论

export type Savings = {
  fast: { ms: number; tokens: number; cny: number }
  slow: { ms: number; tokens: number; cny: number }
  tokenSaved: number
  timeSaved: number
  /** 对照的费用为 0 时（不该发生，费用来自后端单价表）为 null。 */
  cnySaved: number | null
  speedup: number
}

/** 节省比例只用两条请求各自的计量（metrics_updated 的单次成本）计算；没有可比的对照时为 null。
 * 耗时用后端扣除了等待用户之后的 `total_ms`，等演示者回答的时间不参与对比。 */
export function savings(request: RequestView, reference: Reference | null): Savings | null {
  if (request.path !== "fast_hit" || !reference?.comparable || !request.cost) return null
  const metered = reference.request.cost
  if (!metered) return null
  const slow = { ms: metered.total_ms, tokens: totalTokens(metered), cny: metered.cny.total }
  const fast = { ms: request.cost.total_ms, tokens: totalTokens(request.cost), cny: request.cost.cny.total }
  if (slow.tokens <= 0 || slow.ms <= 0 || fast.ms <= 0) return null
  return {
    fast,
    slow,
    tokenSaved: 1 - fast.tokens / slow.tokens,
    timeSaved: 1 - fast.ms / slow.ms,
    cnySaved: slow.cny > 0 ? 1 - fast.cny / slow.cny : null,
    speedup: slow.ms / fast.ms,
  }
}

/** `wide`：独占一行（费用卡片放在最前面）。`note`：副标题下的附注，比如耗时之外另等用户的时间。 */
export type MeterCard = { label: string; value: string; sub: string; note?: string; wide?: boolean }

export function meterCards(request: RequestView): MeterCard[] | null {
  const cost = request.cost
  if (!cost) return null
  const llmTokens = cost.llm_tokens.input_tokens + cost.llm_tokens.output_tokens
  const llmUse =
    cost.llm_calls === 0
      ? "没用到"
      : request.path === "fast_hit"
        ? "补参数"
        : `从头想 ${request.slow.length} 轮`
  return [
    {
      label: "费用",
      value: formatCny(cost.cny.total),
      sub: `大模型 ${formatCny(cost.cny.llm)} · Jev ${formatCny(cost.cny.jev)}`,
      wide: true,
    },
    {
      label: "token",
      value: formatTokens(totalTokens(cost)),
      sub: `大模型 ${formatTokens(llmTokens)} · Jev ${formatTokens(cost.jev_input_tokens)}`,
    },
    {
      label: "耗时",
      value: `${(cost.total_ms / 1000).toFixed(1)}s`,
      sub: `Jev ${(cost.jev_ms / 1000).toFixed(1)}s · 工具 ${(cost.tool_ms / 1000).toFixed(1)}s`,
      ...(cost.wait_ms > 0 ? { note: `另等待用户 ${formatSeconds(cost.wait_ms)}` } : {}),
    },
    { label: "大模型", value: `${cost.llm_calls} 次`, sub: llmUse },
    {
      label: "Jev",
      value: `${cost.jev_calls} 次`,
      sub: cost.jev_calls > 0 ? "认出 / 填参 / 核对" : "没用到",
    },
  ]
}

/** 本场演示的累计费用（元）：全部请求的单次成本 + 技能工坊的学习；重置演示后清零。 */
export type SessionCost = { requests: number; learning: number; total: number }

export function sessionCost(state: DemoState): SessionCost {
  let requests = 0
  let learning = 0
  for (const request of state.requests) {
    requests += request.cost?.cny.total ?? 0
    learning += request.forge?.learnCny ?? 0
  }
  return { requests, learning, total: requests + learning }
}

/** 一次工具输出被入口裁剪改动后的简述，挂在慢通道那次工具调用下面。 */
export function prunedLabel(pruned: ContextPrunedData): string {
  if (pruned.archived.length === 0 && pruned.folded_lines === 0) {
    return `入口裁剪：Jev 看了 ${pruned.asked} 块，都和任务有关，原样保留`
  }
  const parts = [`少 ≈${formatTokens(pruned.saved_tokens)} token`]
  if (pruned.archived.length > 0) parts.push(`存档 ${pruned.archived.length} 段`)
  if (pruned.folded_lines > 0) parts.push(`折叠重复 ${pruned.folded_lines} 行`)
  if (pruned.forced_lines > 0) parts.push(`保留报错 ${pruned.forced_lines} 行`)
  return `入口裁剪：${parts.join(" · ")}`
}

export type PruningSummary = {
  outputs: number
  /** 问了 D7 的块数。 */
  asked: number
  savedTokens: number
  archived: number
  folded: number
  expanded: number
}

/** 本次请求入口裁剪的合计；没有裁剪过任何输出时为 null（开关关闭时一定是 null）。 */
export function pruningSummary(request: RequestView): PruningSummary | null {
  if (request.pruning.length === 0) return null
  const expanded = request.slow
    .flatMap((round) => round.calls)
    .filter((call) => call.name === "expand" && call.ok === true).length
  return {
    outputs: request.pruning.length,
    asked: request.pruning.reduce((sum, p) => sum + p.asked, 0),
    savedTokens: request.pruning.reduce((sum, p) => sum + p.saved_tokens, 0),
    archived: request.pruning.reduce((sum, p) => sum + p.archived.length, 0),
    folded: request.pruning.reduce((sum, p) => sum + p.folded_lines, 0),
    expanded,
  }
}

export function pruningSentence(summary: PruningSummary): string {
  if (summary.archived === 0 && summary.folded === 0) {
    return `入口裁剪：Jev 看了 ${summary.asked} 块，都和任务有关，原样保留，这次没有省下 token`
  }
  const parts = [`存档 ${summary.archived} 段`]
  if (summary.folded > 0) parts.push(`折叠重复 ${summary.folded} 行`)
  parts.push(summary.expanded > 0 ? `取回 ${summary.expanded} 次` : "没有取回")
  return `入口裁剪：${summary.outputs} 次工具输出少进上下文 ≈${formatTokens(summary.savedTokens)} token（${parts.join(" · ")}）`
}

export type Conclusion = { headline: string; detail: string; tone: "idle" | "running" | "result" }

export function currentRequest(state: DemoState): RequestView | null {
  return state.requests.at(-1) ?? null
}

/** 最近一次环境变化之后还没有新请求时，结论条说的是这次环境变化。 */
export function pendingEnvChange(state: DemoState): EnvChangeView | null {
  const env = state.envChanges.at(-1)
  return env && env.afterRequests === state.requests.length && !state.busy.busy ? env : null
}

export function conclusion(state: DemoState): Conclusion {
  const request = currentRequest(state)
  const env = pendingEnvChange(state)
  if (env) {
    return {
      tone: "result",
      headline: `环境变了：${env.title}`,
      detail: env.changed
        ? env.description
        : `${env.description}（之前已经改过，这次没有再改。）`,
    }
  }
  if (!request) {
    return {
      tone: "idle",
      headline: "发一条请求，看看两条通道怎么走",
      detail: "第一次遇到的任务会从头想一遍；做对了，系统就学会它，下次凭经验直接办。",
    }
  }
  if (request.error) {
    return { tone: "result", headline: "这次处理出错了", detail: request.error }
  }
  if (request.phase !== "done") {
    const headline =
      request.phase === "slow"
        ? "正在从头想一遍……"
        : request.phase === "fast"
          ? "正在凭经验判断……"
          : "收到请求……"
    const pending = request.clarifications.find((c) => c.answer === null)
    if (pending) return { tone: "running", headline: "等待回答反问……", detail: pending.question }
    const detail = request.fast?.fallback
      ? `经验不适用：${FALLBACK_LABELS[request.fast.fallback.reason]}，改为从头想一遍。`
      : request.text
    return { tone: "running", headline, detail }
  }

  const reference = slowReference(state, request)
  const asked = clarificationSentence(request) + checkSentence(request)
  const learning = asked + forgeSentence(request)
  if (request.path === "fast_hit") {
    const saved = savings(request, reference)
    const totals = fastTotals(request)
    const own = totals
      ? `凭经验直接办用了 ${formatSeconds(totals.ms)}、${formatTokens(totals.tokens ?? 0)} token`
      : "凭经验直接办完成"
    const done = asked + effectsSentence(request)
    if (!saved) {
      const none = reference?.comparable ? "" : "还没有同类请求从头想一遍的计量，不做对比。"
      return { tone: "result", headline: "凭经验直接办完成", detail: `${own}。${none}${done}` }
    }
    const parts = [] as string[]
    if (saved.tokenSaved > 0) parts.push(`省了 ${formatPercent(saved.tokenSaved)} 的 token`)
    if (saved.speedup >= 1.1) parts.push(`快了 ${formatSpeedup(saved.speedup)} 倍`)
    return {
      tone: "result",
      headline: parts.length > 0 ? `这次${parts.join("，")}` : "凭经验直接办完成",
      detail:
        `${own}；对照第 ${reference!.number} 条请求（同类请求最近一次从头想一遍）用了 ` +
        `${formatSeconds(saved.slow.ms)}、${formatTokens(saved.slow.tokens)} token。${done}`,
    }
  }
  const metered = request.cost
    ? `用了 ${formatSeconds(request.cost.total_ms)}、${formatTokens(totalTokens(request.cost))} token`
    : ""
  const effort =
    request.path === "fast_fallback"
      ? `从头想了 ${request.slow.length} 轮${metered ? `，这次一共${metered}` : ""}。`
      : `从头想了 ${request.slow.length} 轮${metered ? `，${metered}` : ""}。`
  if (request.path === "fast_fallback" && request.fallbackReason) {
    return {
      tone: "result",
      headline: `经验不适用（${FALLBACK_LABELS[request.fallbackReason]}），改为从头想一遍`,
      detail: `${effort}${learning}`,
    }
  }
  return { tone: "result", headline: "第一次遇到，从头想了一遍", detail: `${effort}${learning}` }
}

/** 判卷结论：没判卷时为空；没通过时说明理由（这次不会学习）。 */
export function checkSentence(request: RequestView): string {
  const check = request.check
  if (!check) return ""
  if (check.verdict === "pass") return "判卷：通过。"
  const reason = check.reasons[0] ? `：${check.reasons[0]}` : ""
  return `判卷：没通过${reason}${request.path === "fast_hit" ? "。" : "，这次不学习。"}`
}

/** 命中时按暂存清单真正执行了几项操作。 */
export function effectsSentence(request: RequestView): string {
  const effects = request.fast?.effects
  if (!effects || effects.status !== "committed") return ""
  const failed = effects.ok === false ? "，其中有执行失败的" : ""
  return `D4 核对通过后执行了 ${effects.items.length} 项操作${failed}。`
}

/** 途中反问了几次（拿到回答的才算，与计量一致）。 */
export function clarificationSentence(request: RequestView): string {
  const answered = request.clarifications.filter((c) => c.answer !== null)
  if (answered.length === 0) return ""
  const superfluous = answered.filter((c) => c.superfluous).length
  return `途中反问了 ${answered.length} 次${superfluous > 0 ? `（其中 ${superfluous} 次多余）` : ""}。`
}

export function forgeSentence(request: RequestView): string {
  const forge = request.forge
  if (!forge) return ""
  if (forge.status === "running") {
    const stage = forge.stage ? FORGE_STAGE_LABELS[forge.stage] ?? forge.stage : "准备"
    const attempt = forge.attempt > 0 ? `（第 ${forge.attempt} 次）` : ""
    return `正在学习：${stage}${attempt}……`
  }
  if (forge.outcome === "admitted" && forge.skill) {
    return `已学会新技能 ${forge.skill.name} v${forge.skill.version}，下次同类请求凭经验直接办。`
  }
  if (forge.outcome === "upgraded" && forge.skill) {
    const op = forge.operation === "merge" ? "合并" : "修复"
    return `已${op}技能 ${forge.skill.name}，升级到 v${forge.skill.version}。`
  }
  if (forge.outcome === "rejected" && forge.operation && forge.operation !== "distill") {
    return FORGE_OUTCOMES.rejected
  }
  return forge.outcome ? FORGE_OUTCOMES[forge.outcome] : ""
}
