import { describe, expect, it } from "vitest"

import type { ScriptState } from "@/lib/api"
import { initialDemoState, reduceEvents, type DemoState } from "@/lib/demo-state"
import { answerPrefill, answersScript, nextAction, roundStatus } from "@/lib/script-view"
import { EventScript, clarifiedHit } from "@/test/fixtures"

function scriptAt(cursor: number): ScriptState {
  return {
    title: "HabitAgent 演示",
    cursor,
    total: 4,
    done: cursor >= 4,
    rounds: [
      { id: 1, title: "冷启动", goal: "", steps: [{ index: 0, kind: "request", note: null, text: "统计华东区9月的销售额，做成表格", scenario: "s1", checked: true }] },
      {
        id: 4,
        title: "缺参数",
        goal: "",
        steps: [
          { index: 1, kind: "request", note: null, text: "统计一下 9 月的销售额", scenario: "s1", checked: true },
          { index: 2, kind: "answer", note: null, text: "华东区，做成表格" },
        ],
      },
      { id: 5, title: "进化", goal: "", steps: [{ index: 3, kind: "env", note: null, scenario: "s1", change: "rename_amount" }] },
    ],
  }
}

const idle: DemoState = { ...initialDemoState, connected: true }
const busy = (activity: "request" | "forge"): DemoState => reduceEvents(new EventScript().busy(activity).events, idle)

describe("剧本的下一步", () => {
  it("请求步骤空闲时可以发送，忙碌时按钮显示处理中或正在学习", () => {
    expect(nextAction(scriptAt(0), idle)).toMatchObject({ enabled: true, label: "发送", canSkip: true })
    expect(nextAction(scriptAt(0), busy("request"))).toMatchObject({ enabled: false, label: "处理中……", canSkip: false })
    expect(nextAction(scriptAt(0), busy("forge"))).toMatchObject({ enabled: false, label: "正在学习……" })
    expect(nextAction(scriptAt(0), initialDemoState)).toMatchObject({ enabled: false, hint: "未连接后端" })
  })

  it("回答步骤要等系统反问；反问到来后预填剧本里的回答", () => {
    const { script, asking } = clarifiedHit(new EventScript(), "req_0002")
    const before = reduceEvents(script.events.slice(0, asking - 1), idle)
    expect(nextAction(scriptAt(2), before)).toMatchObject({ enabled: false, label: "等待系统反问……", canSkip: true })
    expect(answerPrefill(scriptAt(2), before)).toBe("")

    const waiting = reduceEvents(script.events.slice(0, asking), idle)
    expect(nextAction(scriptAt(2), waiting)).toMatchObject({ enabled: true, label: "提交回答", canSkip: false })
    expect(answerPrefill(scriptAt(2), waiting)).toBe("华东区，做成表格")
    expect(answersScript(scriptAt(2))).toBe(true)
  })

  it("系统没有反问就结束了：回答步骤提示可以跳过", () => {
    expect(nextAction(scriptAt(2), idle)).toMatchObject({ enabled: false, label: "系统没有反问", canSkip: true })
  })

  it("自由提问时的反问不预填，回答不走剧本", () => {
    const { script, asking } = clarifiedHit(new EventScript(), "req_0002")
    const waiting = reduceEvents(script.events.slice(0, asking), idle)
    expect(answerPrefill(scriptAt(3), waiting)).toBe("")
    expect(answersScript(scriptAt(3))).toBe(false)
  })

  it("环境步骤和走完的剧本", () => {
    expect(nextAction(scriptAt(3), idle)).toMatchObject({ enabled: true, label: "执行环境操作" })
    expect(nextAction(scriptAt(4), idle)).toMatchObject({ enabled: false, label: "剧本已走完", step: null })
  })

  it("回合按剧本位置标为已完成、进行中、未开始", () => {
    const rounds = scriptAt(2).rounds
    expect(rounds.map((r) => roundStatus(r, 2))).toEqual(["done", "current", "pending"])
    expect(rounds.map((r) => roundStatus(r, 4))).toEqual(["done", "done", "done"])
  })
})
