/**
 * 结论横幅：每个回合（一条请求处理完）之后的一句话，加上"把握 94%"和收进详情的决策细节。
 *
 * 一句话和对比数字来自 `conclusion`（demo-view）：只用计量事件（metrics_updated 的单次成本），
 * 对照是同类请求最近一次完整走慢通道的那条请求；没有这样的对照就不出对比数字。
 * 决策编号（D1…D4）不进正文，只出现在详情里。
 */

import type { DecisionView, DemoState, RequestView } from "@/lib/demo-state"
import {
  conclusion,
  currentRequest,
  formatPercent,
  pendingEnvChange,
  savings,
  slowReference,
  visiblePreconditions,
  type Conclusion,
} from "@/lib/demo-view"

export type Verdict = Conclusion & {
  /** 命中时技能匹配的把握；其余情况不显示。 */
  confidence: { prob: number; threshold: number } | null
  /** 详情：对比口径和每个决策（带编号）。 */
  details: string[]
}

export function verdict(state: DemoState): Verdict {
  const base = conclusion(state)
  const request = currentRequest(state)
  // 环境变化不经过 Jev：不能把上一条请求的把握和决策细节挂到环境变化的结论上
  if (!request || base.tone !== "result" || request.phase !== "done" || request.error || pendingEnvChange(state)) {
    return { ...base, confidence: null, details: [] }
  }
  const details: string[] = []
  if (request.path === "fast_hit") details.push(basisLine(state, request))
  details.push(...decisionLines(request))
  const match = request.fast?.match
  const confidence = request.path === "fast_hit" && match ? { prob: match.prob, threshold: match.threshold } : null
  return { ...base, confidence, details }
}

function basisLine(state: DemoState, request: RequestView): string {
  const reference = slowReference(state, request)
  if (!reference || !savings(request, reference)) {
    return "对比口径：没有同类请求从头想一遍的计量，不出对比数字。"
  }
  return (
    `对比口径：本次与第 ${reference.number} 条请求的计量比较（同类请求最近一次从头想一遍）；` +
    "token = 大模型输入 + 输出 + Jev 输入，耗时为端到端。"
  )
}

function decisionLines(request: RequestView): string[] {
  const fast = request.fast
  if (!fast) return []
  const lines: string[] = []
  if (fast.match) lines.push(line("D1 技能匹配", fast.match))
  visiblePreconditions(request).forEach((d, i) => lines.push(line(`D2 前置条件 ${i + 1}`, d)))
  for (const d of fast.paramDecisions) {
    lines.push(line(`D3 参数 ${d.questionId.replace(/^D3\./, "")}`, d))
  }
  if (fast.verify) lines.push(line("D4 结果确认", fast.verify))
  return lines
}

function line(label: string, decision: DecisionView): string {
  const text = `${label}：把握 ${formatPercent(decision.prob)}（阈值 ${formatPercent(decision.threshold)}）`
  return decision.passed ? text : `${text}，没通过`
}
