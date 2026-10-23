/**
 * 技能进化：forge_* 与 skill_* 事件 → 每次学习（归纳 / 修复 / 合并）的步骤和结果。
 *
 * `reduceEvolution` 是 `demo-state` 归约的一部分（结果放在 `DemoState.evolution`）；
 * `forgeStages` 把一次学习摆成界面上的几个阶段。版本时间线和版本 diff 不在事件里，
 * 由技能库接口提供（见 `lib/skills-api.ts`）。
 */

import type {
  DecisionMadeData,
  ForgeFinishedData,
  ForgeStepData,
  HabitEvent,
  SkillAdmittedData,
} from "@/lib/events.generated"
import { formatCny, formatPercent, formatSeconds, formatTokens, totalTokens } from "@/lib/demo-view"

export type ForgeOperation = ForgeFinishedData["operation"]

export type ForgeStepView = {
  attempt: number
  stage: ForgeStepData["stage"]
  ok: boolean
  errors: string[]
  latencyMs: number | null
  outputTokens: number | null
  toolCalls: number | null
  passed: number | null
  total: number | null
}

/** 学习前 Jev 的判断：D5 值不值得学、D6 新建 / 合并 / 丢弃。 */
export type ForgeDecisionView = {
  decisionId: string
  label: string
  picked: string | null
  prob: number
  threshold: number
  passed: boolean
}

export type ForgeResult =
  | {
      kind: "admitted"
      name: string
      version: number
      status: SkillAdmittedData["status"]
      needsReview: boolean
      reviewReason: string | null
    }
  | {
      kind: "upgraded"
      name: string
      fromVersion: number
      version: number
      cases: number
      changeSummary: string
      pitfall: string | null
    }
  | { kind: "rejected"; name: string | null; keptVersion: number | null; errors: string[] }

export type ForgeRun = {
  requestId: string
  /** 第几条请求（从 1 开始）。 */
  requestNumber: number
  traceId: string
  operation: ForgeOperation
  /** 修复 / 合并的目标技能。 */
  target: string | null
  status: "running" | "done"
  decisions: ForgeDecisionView[]
  steps: ForgeStepView[]
  result: ForgeResult | null
  outcome: ForgeFinishedData["outcome"] | null
  attempts: number | null
  learnMs: number | null
  learnTokens: number | null
  /** 学习的费用（元，后端按 forge 模型估算）。 */
  learnCny: number | null
}

export type EvolutionState = {
  requestIds: string[]
  runs: ForgeRun[]
}

export const initialEvolution: EvolutionState = { requestIds: [], runs: [] }

export function reduceEvolution(state: EvolutionState, event: HabitEvent): EvolutionState {
  switch (event.type) {
    case "request_received":
      return { ...state, requestIds: [...state.requestIds, event.data.request_id] }
    case "forge_started": {
      const { request_id, operation, trace_id, skill } = event.data
      const run: ForgeRun = {
        requestId: request_id,
        requestNumber: state.requestIds.indexOf(request_id) + 1,
        traceId: trace_id,
        operation,
        target: skill ?? null,
        status: "running",
        decisions: [],
        steps: [],
        result: null,
        outcome: null,
        attempts: null,
        learnMs: null,
        learnTokens: null,
        learnCny: null,
      }
      return { ...state, runs: [...state.runs, run] }
    }
    case "decision_made": {
      const label = FORGE_DECISIONS[event.data.decision_id.split(".", 1)[0]]
      if (!label) return state
      return updateRun(state, event.data.request_id, (run) => ({
        ...run,
        decisions: [...run.decisions, toDecision(event.data, label)],
      }))
    }
    case "forge_step": {
      const data = event.data
      return updateRun(state, data.request_id, (run) => ({
        ...run,
        operation: data.operation,
        target: data.skill ?? run.target,
        steps: [
          ...run.steps,
          {
            attempt: data.attempt,
            stage: data.stage,
            ok: data.ok,
            errors: data.errors,
            latencyMs: data.latency_ms ?? null,
            outputTokens: data.output_tokens ?? null,
            toolCalls: data.tool_calls ?? null,
            passed: data.passed ?? null,
            total: data.total ?? null,
          },
        ],
      }))
    }
    case "skill_admitted": {
      const data = event.data
      return updateRun(state, data.request_id, (run) => ({
        ...run,
        result: {
          kind: "admitted",
          name: data.name,
          version: data.version,
          status: data.status,
          needsReview: data.needs_review,
          reviewReason: data.review_reason,
        },
      }))
    }
    case "skill_upgraded": {
      const data = event.data
      return updateRun(state, data.request_id, (run) => ({
        ...run,
        operation: data.operation,
        target: data.name,
        result: {
          kind: "upgraded",
          name: data.name,
          fromVersion: data.from_version,
          version: data.version,
          cases: data.cases,
          changeSummary: data.change_summary,
          pitfall: data.pitfall,
        },
      }))
    }
    case "skill_rejected": {
      const data = event.data
      return updateRun(state, data.request_id, (run) => ({
        ...run,
        result: {
          kind: "rejected",
          name: data.name ?? null,
          keptVersion: data.kept_version ?? null,
          errors: data.errors,
        },
      }))
    }
    case "forge_finished": {
      const data = event.data
      return updateRun(state, data.request_id, (run) => ({
        ...run,
        status: "done",
        operation: data.operation,
        target: data.merge_target ?? run.target,
        outcome: data.outcome,
        attempts: data.attempts,
        learnMs: data.cost.total_ms,
        learnTokens: totalTokens(data.cost),
        learnCny: data.cost.cny.total,
      }))
    }
    case "demo_reset":
      return initialEvolution
    default:
      return state
  }
}

/** 学完后的学习成本：耗时、token、费用（不计入单次成本，计入本场累计）。还没学完时为空。 */
export function learnSentence(run: ForgeRun): string | null {
  if (run.status !== "done" || run.learnMs === null) return null
  const cny = run.learnCny !== null ? `、${formatCny(run.learnCny)}` : ""
  return `学习用了 ${formatSeconds(run.learnMs)}、${formatTokens(run.learnTokens ?? 0)} token${cny}（不计入单次成本）`
}

const FORGE_DECISIONS: Record<string, string> = { D5: "值得学", D6: "新建 / 合并 / 丢弃" }

function toDecision(data: DecisionMadeData, label: string): ForgeDecisionView {
  const prob = data.primitive === "noul" ? (data.probs.yes ?? 0) : data.picked ? (data.probs[data.picked] ?? 0) : 0
  return {
    decisionId: data.decision_id,
    label,
    picked: data.picked,
    prob,
    threshold: data.threshold,
    passed: data.passed,
  }
}

function updateRun(state: EvolutionState, requestId: string, update: (run: ForgeRun) => ForgeRun): EvolutionState {
  // 同一条请求只会有一次学习；倒着找，取最近开始的那次
  for (let i = state.runs.length - 1; i >= 0; i -= 1) {
    if (state.runs[i].requestId === requestId) {
      const runs = state.runs.slice()
      runs[i] = update(runs[i])
      return { ...state, runs }
    }
  }
  return state
}

// ---------------------------------------------------------------- 视图

export type StageStatus = "pending" | "running" | "ok" | "failed" | "skipped"

export type ForgeStageView = {
  id: string
  label: string
  status: StageStatus
  detail: string
  /** 这一阶段最近一次所在的尝试（第几次生成）；还没有步骤时为 null。 */
  attempt: number | null
}

type Group = { id: string; label: string; stages: ForgeStepData["stage"][]; running: string }

const WRITE: ForgeStepData["stage"][] = ["generate", "validate", "ast_check"]

/** 归纳：判断 → 写技能 → 重放验证 → 入库；修复 / 合并：写新版本 → 回归验证 → 升级。 */
export function forgeStages(run: ForgeRun): ForgeStageView[] {
  const upgrade = run.operation !== "distill"
  const groups: Group[] = upgrade
    ? [
        { id: "write", label: run.operation === "merge" ? "合并" : "修复", stages: WRITE, running: "根据失败上下文和新轨迹写新版本" },
        { id: "regression", label: "回归验证", stages: ["regression"], running: "新版本重跑全部旧回归用例和新轨迹用例" },
      ]
    : [
        { id: "write", label: "归纳", stages: WRITE, running: "强模型根据轨迹写技能说明、参数和脚本" },
        { id: "replay", label: "重放验证", stages: ["replay"], running: "用原参数在沙箱里重跑，交给检查器判卷" },
      ]
  const views: ForgeStageView[] = []
  const decided = run.decisions.length > 0 || run.steps.some((s) => s.stage === "decide") || run.outcome !== null
  // 合并的判断发生在 forge_started（distill）之后，所以合并也展示这一段
  if (run.operation === "distill" || run.operation === "merge") {
    views.push(decideStage(run, decided))
  }
  const stopped = run.outcome === "not_worth" || run.outcome === "discarded"
  const attempt = Math.max(0, ...run.steps.filter((s) => s.stage !== "decide").map((s) => s.attempt))
  for (const group of groups) {
    if (stopped) {
      views.push({ id: group.id, label: group.label, status: "skipped", detail: "", attempt: null })
      continue
    }
    const steps = run.steps.filter((s) => s.attempt === attempt && group.stages.includes(s.stage))
    const failed = steps.find((s) => !s.ok)
    const complete = group.stages.every((stage) => steps.some((s) => s.stage === stage && s.ok))
    const prefix = attempt > 1 ? `第 ${attempt} 次 · ` : ""
    let status: StageStatus
    let detail = ""
    if (failed) {
      status = "failed"
      detail = prefix + failedDetail(failed)
    } else if (complete) {
      status = "ok"
      detail = prefix + okDetail(steps)
    } else {
      status = "pending"
    }
    views.push({ id: group.id, label: group.label, status, detail, attempt: steps.length > 0 ? attempt : null })
  }
  views.push(resultStage(run, upgrade, stopped))
  return markRunning(run, views, groups)
}

function markRunning(run: ForgeRun, views: ForgeStageView[], groups: Group[]): ForgeStageView[] {
  if (run.status !== "running") return views
  const index = views.findIndex((v) => v.status === "pending")
  if (index < 0) return views
  // 某一阶段刚失败、下一次尝试还没开始时，不把后面的阶段标成进行中
  if (views.slice(0, index).some((v) => v.status === "failed")) return views
  const group = groups.find((g) => g.id === views[index].id)
  const running = { ...views[index], status: "running" as const, detail: group?.running ?? views[index].detail }
  return views.map((v, i) => (i === index ? running : v))
}

function decideStage(run: ForgeRun, decided: boolean): ForgeStageView {
  const base = { id: "decide", label: "判断要不要学", attempt: null }
  const errors = run.steps.filter((s) => s.stage === "decide").flatMap((s) => s.errors)
  const parts = run.decisions.map((d) => `${decisionText(d)} · 把握 ${formatPercent(d.prob)}`)
  if (errors.length > 0) parts.push("决策后端不可用，按值得学处理")
  if (!decided) return { ...base, status: "pending", detail: "" }
  const status: StageStatus = run.outcome === "not_worth" ? "failed" : "ok"
  return { ...base, status, detail: parts.join("；") }
}

function decisionText(decision: ForgeDecisionView): string {
  if (decision.label === "值得学") return decision.picked === "no" || !decision.passed ? "不值得学" : "值得学"
  const picked = decision.picked ?? ""
  if (picked.startsWith("merge:")) return `合并到 ${picked.slice("merge:".length)}`
  if (picked === "discard") return "已有技能覆盖"
  return "新建技能"
}

function failedDetail(step: ForgeStepView): string {
  if (step.stage === "regression" && step.passed !== null && step.total !== null) {
    return `回归用例通过 ${step.passed}/${step.total} 条`
  }
  return step.errors[0] ?? "没有通过"
}

function okDetail(steps: ForgeStepView[]): string {
  const generate = steps.find((s) => s.stage === "generate")
  if (generate) {
    const parts = []
    if (generate.outputTokens !== null) parts.push(`写了 ${formatTokens(generate.outputTokens)} token`)
    if (generate.latencyMs !== null) parts.push(formatSeconds(generate.latencyMs))
    return parts.join(" · ")
  }
  const regression = steps.find((s) => s.stage === "regression")
  if (regression) return `全部 ${regression.total ?? regression.passed ?? 0} 条回归用例通过`
  const replay = steps.find((s) => s.stage === "replay")
  if (replay) {
    const parts = ["检查器判 pass"]
    if (replay.toolCalls !== null) parts.push(`调用工具 ${replay.toolCalls} 次`)
    if (replay.latencyMs !== null) parts.push(formatSeconds(replay.latencyMs))
    return parts.join(" · ")
  }
  return ""
}

function resultStage(run: ForgeRun, upgrade: boolean, stopped: boolean): ForgeStageView {
  const base = { id: "result", label: upgrade ? "升级" : "入库", attempt: null }
  if (stopped) {
    const detail = run.outcome === "discarded" ? "已有技能能覆盖，不再新学" : "这次只做记录，不学"
    return { ...base, status: "skipped", detail }
  }
  const result = run.result
  if (!result) return { ...base, status: "pending", detail: "" }
  switch (result.kind) {
    case "admitted":
      return {
        ...base,
        status: "ok",
        detail: `${result.name} v${result.version} 入库` + (result.needsReview ? "（待复核）" : ""),
      }
    case "upgraded":
      return { ...base, label: "升级", status: "ok", detail: `v${result.fromVersion} → v${result.version}` }
    case "rejected":
      return {
        ...base,
        status: "failed",
        detail:
          result.keptVersion !== null
            ? `没通过，保持 v${result.keptVersion} 不变（棘轮）`
            : "没通过验证，没有入库",
      }
  }
}

/** 最近一次升级（修复 / 合并成功）：技能进化区域默认展示它的 diff。 */
export function latestUpgrade(
  state: EvolutionState,
): { name: string; fromVersion: number; toVersion: number; requestNumber: number } | null {
  for (let i = state.runs.length - 1; i >= 0; i -= 1) {
    const result = state.runs[i].result
    if (result?.kind === "upgraded") {
      return {
        name: result.name,
        fromVersion: result.fromVersion,
        toVersion: result.version,
        requestNumber: state.runs[i].requestNumber,
      }
    }
  }
  return null
}

// ---------------------------------------------------------------- diff

export type DiffLine = { kind: "file" | "hunk" | "add" | "del" | "context"; text: string }

/** 把技能库给出的 unified diff 拆成带类型的行，便于着色。 */
export function parseUnifiedDiff(text: string): DiffLine[] {
  const lines = text.split("\n")
  if (lines.at(-1) === "") lines.pop()
  return lines.map((line) => {
    if (line.startsWith("--- ") || line.startsWith("+++ ")) return { kind: "file", text: line }
    if (line.startsWith("@@")) return { kind: "hunk", text: line }
    if (line.startsWith("+")) return { kind: "add", text: line }
    if (line.startsWith("-")) return { kind: "del", text: line }
    return { kind: "context", text: line }
  })
}
