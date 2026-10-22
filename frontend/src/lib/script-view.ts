/**
 * 剧本 → 屏幕内容的纯函数：每个回合走到哪了、"下一步"按钮能不能点、点了做什么，
 * 以及反问框里预填什么。剧本位置来自后端（GET /api/script），忙碌与反问来自事件流。
 */

import type { ScriptRound, ScriptState, ScriptStep } from "@/lib/api"
import type { DemoState } from "@/lib/demo-state"

export const STEP_LABELS: Record<ScriptStep["kind"], string> = {
  request: "请求",
  answer: "回答反问",
  env: "环境操作",
}

export type RoundStatus = "done" | "current" | "pending"

export function roundStatus(round: ScriptRound, cursor: number): RoundStatus {
  const first = round.steps[0]?.index ?? 0
  const last = round.steps.at(-1)?.index ?? first
  if (cursor > last) return "done"
  if (cursor >= first) return "current"
  return "pending"
}

export function nextStep(script: ScriptState | null): { round: ScriptRound; step: ScriptStep } | null {
  if (!script || script.done) return null
  for (const round of script.rounds) {
    const step = round.steps.find((s) => s.index === script.cursor)
    if (step) return { round, step }
  }
  return null
}

export type NextAction = {
  step: ScriptStep | null
  round: ScriptRound | null
  enabled: boolean
  label: string
  /** 按钮旁的说明；没有要说的时为 null。 */
  hint: string | null
  canSkip: boolean
}

function busyLabel(state: DemoState): string {
  return state.busy.activity === "forge" ? "正在学习……" : "处理中……"
}

/** "下一步"按钮的状态。回答步骤只有系统正在等回答时才能执行。 */
export function nextAction(script: ScriptState | null, state: DemoState): NextAction {
  if (!script) {
    return { step: null, round: null, enabled: false, label: "下一步", hint: "正在读取剧本……", canSkip: false }
  }
  const next = nextStep(script)
  if (!next) {
    return {
      step: null,
      round: null,
      enabled: false,
      label: "剧本已走完",
      hint: "可以重置演示，从第一回合重新开始。",
      canSkip: false,
    }
  }
  const { step, round } = next
  const busy = state.busy.busy
  const offline = state.connected ? null : "未连接后端"
  if (step.kind === "answer") {
    if (state.awaiting) {
      return { step, round, enabled: true, label: "提交回答", hint: "回答已预填在反问框里，可以先改再提交。", canSkip: false }
    }
    if (busy) {
      return { step, round, enabled: false, label: "等待系统反问……", hint: offline, canSkip: true }
    }
    return {
      step,
      round,
      enabled: false,
      label: "系统没有反问",
      hint: "这次系统没有反问，预填的回答用不上，可以跳过这一步。",
      canSkip: true,
    }
  }
  const enabled = state.connected && !busy
  return {
    step,
    round,
    enabled,
    label: busy ? busyLabel(state) : step.kind === "env" ? "执行环境操作" : "发送",
    hint: offline,
    canSkip: !busy,
  }
}

/** 反问框里预填的回答：剧本下一步正好是回答步骤时用它，否则留空让演示者自己写。 */
export function answerPrefill(script: ScriptState | null, state: DemoState): string {
  if (!state.awaiting) return ""
  const next = nextStep(script)
  return next?.step.kind === "answer" ? (next.step.text ?? "") : ""
}

/** 回答反问时是走剧本（前进一步）还是直接回答（自由提问时的反问）。 */
export function answersScript(script: ScriptState | null): boolean {
  return nextStep(script)?.step.kind === "answer"
}
