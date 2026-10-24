import { describe, expect, it } from "vitest"

import { reduceEvents } from "@/lib/demo-state"
import { verdict } from "@/lib/verdict"
import { SKILL, distill, hit, repairRound, slowRequest, trap } from "@/test/evolution-fixtures"
import { EventScript } from "@/test/fixtures"

/** 冷启动的计量故意和逐轮的 token / 耗时之和不同：横幅只认计量事件。 */
function coldStart(script = new EventScript()) {
  slowRequest(script, "req_0001", "统计华东区9月的销售额，做成表格", { llm_in: 30000, llm_out: 1000, total_ms: 62000 })
  return distill(script, "req_0001")
}

describe("结论横幅：数字来自计量事件", () => {
  it("命中：与同类请求最近一次从头想一遍的计量对比，把握取技能匹配", () => {
    const state = reduceEvents(hit(coldStart(), "req_0002").events)
    const result = verdict(state)
    // token：1 - 1,240 / 31,000 = 96%；耗时：62.0 / 3.1 = 20 倍
    expect(result.headline).toBe("这次省了 96% 的 token，快了 20 倍")
    expect(result.detail).toBe(
      "凭经验直接办用了 3.1 秒、1,240 token；对照第 1 条请求（同类请求最近一次从头想一遍）用了 62.0 秒、31,000 token。",
    )
    expect(result.confidence).toEqual({ prob: 0.94, threshold: 0.8 })
    expect(result.details).toEqual([
      "对比口径：本次与第 1 条请求的计量比较（同类请求最近一次从头想一遍）；token = 大模型输入 + 输出 + Jev 输入，耗时为端到端。",
      "D1 技能匹配：把握 94%（阈值 80%）",
      "D2 前置条件 1：把握 97%（阈值 70%）",
      "D2 前置条件 2：把握 99%（阈值 70%）",
      "D3 参数 dept：把握 97%（阈值 75%）",
      "D4 结果确认：把握 88%（阈值 60%）",
    ])
  })

  it("修复之后命中 v2：对照的仍是从头想一遍的那条，不用先试经验又回退的那条", () => {
    const script = coldStart()
    repairRound(script, "req_0002")
    const state = reduceEvents(hit(script, "req_0003", 2).events)
    const result = verdict(state)
    expect(result.headline).toBe("这次省了 96% 的 token，快了 20 倍")
    expect(result.details[0]).toContain("第 1 条请求")
  })

  it("没有同类请求的从头想一遍：不出对比数字", () => {
    const script = new EventScript()
    trap(script, "req_0001")
    const state = reduceEvents(hit(script, "req_0002").events)
    const result = verdict(state)
    expect(result.headline).toBe("凭经验直接办完成")
    expect(result.detail).toBe("凭经验直接办用了 3.1 秒、1,240 token。还没有同类请求从头想一遍的计量，不做对比。")
    expect(result.confidence).toEqual({ prob: 0.94, threshold: 0.8 })
    expect(result.details[0]).toBe("对比口径：没有同类请求从头想一遍的计量，不出对比数字。")
  })

  it("回退：决策细节收进详情，横幅不显示把握", () => {
    const state = reduceEvents(trap(coldStart(), "req_0002").events)
    const result = verdict(state)
    expect(result.headline).toBe("经验不适用（前提不满足），改为从头想一遍")
    expect(result.confidence).toBeNull()
    expect(result.details).toEqual([
      "D1 技能匹配：把握 94%（阈值 80%）",
      "D2 前置条件 1：把握 2%（阈值 70%），没通过",
      "D2 前置条件 2：把握 99%（阈值 70%）",
    ])
  })

  it("命中之后改了环境：结论说环境变了，不带上一条请求的把握和决策细节", () => {
    const script = hit(coldStart(), "req_0002")
    script.emit("env_changed", {
      scenario: "s1",
      change_id: "rename_amount",
      title: "把订单表的 amount 字段改名为 total_amount",
      description: "orders 表的金额字段 amount 改名为 total_amount，指标口径同步更新；数据本身不变。",
      changed: true,
    })
    const result = verdict(reduceEvents(script.events))
    expect(result.headline).toBe("环境变了：把订单表的 amount 字段改名为 total_amount")
    expect(result.confidence).toBeNull()
    expect(result.details).toEqual([])
  })

  it("冷启动：没有决策，也没有把握", () => {
    const result = verdict(reduceEvents(coldStart().events))
    expect(result.headline).toBe("第一次遇到，从头想了一遍")
    expect(result.confidence).toBeNull()
    expect(result.details).toEqual([])
    expect(result.detail).toContain(`已学会新技能 ${SKILL} v1`)
  })
})
