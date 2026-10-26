/// <reference types="node" />
import { readFileSync } from "node:fs"
import path from "node:path"

import { describe, expect, it } from "vitest"

import {
  BRAINS,
  DECISIONS,
  DECISION_IDS,
  EDGES,
  NODES,
  REPORT,
  ROUTES,
  SUMMARY,
  ZONES,
  anchorIds,
  decisionsOf,
  thresholdText,
  visitedUpTo,
} from "@/lib/architecture"

// Vite 不允许 import 前端目录以外的文件（?raw 会被 fs.allow 拒绝），所以直接读文件；
// vitest 在 frontend/ 下运行，jsdom 环境里 import.meta.url 不是 file: 地址
const decisionsYaml = readFileSync(
  path.resolve(process.cwd(), "../backend/habit_agent/decision/decisions.yaml"),
  "utf-8",
)

/** decisions.yaml 里每个决策点的 threshold（只认顶层 `Dn:` 块下的那一行）。 */
function yamlThresholds(source: string): Record<string, number> {
  const out: Record<string, number> = {}
  for (const block of source.split(/^(?=D\d+:)/m)) {
    const id = block.match(/^(D\d+):/)?.[1]
    const threshold = block.match(/^\s+threshold:\s*([\d.]+)/m)?.[1]
    if (id && threshold) out[id] = Number(threshold)
  }
  return out
}

describe("架构页数据：判别点", () => {
  it("D1–D7 齐全，每个都有问题样例（英文 + 中文）、题型、输入、阈值和不通过去向", () => {
    expect(DECISION_IDS).toEqual(["D1", "D2", "D3", "D4", "D5", "D6", "D7"])
    for (const id of DECISION_IDS) {
      const d = DECISIONS[id]
      expect(d.id).toBe(id)
      expect(d.question.en).toMatch(/[A-Za-z]/)
      expect(d.question.en).not.toMatch(/[\u4e00-\u9fff]{4,}/)
      expect(d.question.zh).toMatch(/[\u4e00-\u9fff]/)
      expect(["Choice", "Noul", "Choice / Noul"]).toContain(d.primitive)
      expect(d.inputs.length).toBeGreaterThan(0)
      expect(d.threshold).toBeGreaterThan(0)
      expect(d.threshold).toBeLessThan(1)
      expect(d.onFail.trim()).not.toBe("")
      expect(d.where.trim()).not.toBe("")
      expect(thresholdText(d)).toContain(`${Math.round(d.threshold * 100)}%`)
    }
  })

  it("阈值与 backend/habit_agent/decision/decisions.yaml 当前的校准值一致", () => {
    const fromYaml = yamlThresholds(decisionsYaml)
    expect(Object.keys(fromYaml).sort()).toEqual([...DECISION_IDS])
    for (const id of DECISION_IDS) expect(DECISIONS[id].threshold).toBe(fromYaml[id])
  })

  it("每个判别点挂在一个 Jev 节点上，不通过的去向是图里存在的节点", () => {
    const nodeIds = new Set(NODES.map((n) => n.id))
    for (const id of DECISION_IDS) {
      const d = DECISIONS[id]
      const node = NODES.find((n) => n.id === d.node)
      expect(node, `${id} 的节点 ${d.node}`).toBeDefined()
      expect(node?.brain).toBe("jev")
      expect(decisionsOf(node!)).toContain(d)
      if (d.failTo !== null) expect(nodeIds.has(d.failTo) || anchorIds().has(d.failTo)).toBe(true)
    }
  })
})

describe("架构页数据：节点与连线", () => {
  it("节点 id 唯一，每个节点标了脑子（用户节点除外）且坐标落在画布内", () => {
    const ids = NODES.map((n) => n.id)
    expect(new Set(ids).size).toBe(ids.length)
    for (const node of NODES) {
      if (node.kind !== "user") expect(Object.keys(BRAINS)).toContain(node.brain)
      expect(node.x - node.w / 2).toBeGreaterThanOrEqual(0)
      expect(node.x + node.w / 2).toBeLessThanOrEqual(100)
      expect(node.y).toBeGreaterThan(0)
      expect(node.y).toBeLessThan(100)
    }
  })

  it("三种脑子都出现在图里", () => {
    const brains = new Set(NODES.map((n) => n.brain))
    for (const brain of Object.keys(BRAINS)) expect(brains.has(brain as keyof typeof BRAINS)).toBe(true)
  })

  it("连线两端都是存在的节点或区域", () => {
    const anchors = anchorIds()
    const edgeIds = EDGES.map((e) => e.id)
    expect(new Set(edgeIds).size).toBe(edgeIds.length)
    for (const edge of EDGES) {
      expect(anchors.has(edge.from.node), `${edge.id}.from`).toBe(true)
      expect(anchors.has(edge.to.node), `${edge.id}.to`).toBe(true)
    }
    expect(ZONES.map((z) => z.id)).toEqual(expect.arrayContaining(["fast", "loop", "forge"]))
  })
})

describe("架构页数据：演示路线", () => {
  it("至少 5 条路线，覆盖回合 1–5", () => {
    expect(ROUTES.length).toBeGreaterThanOrEqual(5)
    expect(ROUTES.map((r) => r.round)).toEqual(expect.arrayContaining([1, 2, 3, 4, 5]))
  })

  it("路线引用的节点、连线和判别点都存在，每步都有解说", () => {
    const nodeIds = new Set(NODES.map((n) => n.id))
    const edgeIds = new Set(EDGES.map((e) => e.id))
    for (const route of ROUTES) {
      expect(route.steps.length, route.id).toBeGreaterThan(2)
      for (const step of route.steps) {
        expect(nodeIds.has(step.node), `${route.id} → ${step.node}`).toBe(true)
        for (const edge of step.via ?? []) expect(edgeIds.has(edge), `${route.id} → ${edge}`).toBe(true)
        expect(step.text.trim()).not.toBe("")
        if (step.outcome) expect(DECISION_IDS).toContain(step.outcome.decision)
      }
    }
  })

  it("每段连线从上一步走过的节点出发，到这一步的节点", () => {
    const byId = new Map(EDGES.map((e) => [e.id, e]))
    for (const route of ROUTES) {
      route.steps.forEach((step, index) => {
        if (index === 0 || !step.via?.length) return
        const before = new Set(route.steps.slice(0, index).map((s) => s.node))
        const ends = new Set<string>([step.node])
        for (const id of step.via) {
          const edge = byId.get(id)!
          // 进出区域（慢通道整体）的连线：区域内的节点都算到达
          expect(before.has(edge.from.node) || ends.has(edge.from.node) || edge.from.node === "loop", `${route.id}/${index} ${id}`).toBe(true)
          ends.add(edge.to.node)
        }
      })
    }
  })

  it("每条路线有成本对比，数字注明出处", () => {
    expect(REPORT.source).toContain("default-20261022.json")
    for (const route of ROUTES) {
      expect(route.cost.rows.length, route.id).toBeGreaterThan(1)
      for (const row of route.cost.rows) {
        expect(row.tokens).toBeGreaterThanOrEqual(0)
        expect(row.ms).toBeGreaterThan(0)
      }
    }
  })

  it("命中路线写出命中 token 比（约 3%）", () => {
    const hit = ROUTES.find((r) => r.round === 2)!
    expect(hit.cost.note).toContain(`${(REPORT.hitTokenRatio * 100).toFixed(1)}%`)
    expect(REPORT.hitTokenRatio).toBeCloseTo(0.0292, 3)
  })

  it("学习在成本对比里记作一次性投入，回收点与报告一致", () => {
    const forgeRows = ROUTES.flatMap((r) => r.cost.rows).filter((row) => row.kind === "forge")
    expect(forgeRows.length).toBeGreaterThan(0)
    for (const row of forgeRows) expect(row.label).toContain("一次性投入")
    const cold = ROUTES.find((r) => r.round === 1)!
    expect(cold.cost.note).toContain(`第 ${REPORT.breakEvenTokens} 条`)
    expect(cold.cost.note).toContain("学习投入")
  })

  it("技能工坊区域说明 PoC 同步执行、真实部署可后台异步", () => {
    const forge = ZONES.find((z) => z.id === "forge")!
    expect(forge.note).toContain("PoC 同步执行")
    expect(forge.note).toContain("真实部署可后台异步，不在用户等待路径上")
  })

  it("用户可见文案不再用旧组名和回本", () => {
    const all = JSON.stringify({ REPORT, ROUTES, ZONES })
    expect(all).not.toMatch(/快通道组|基线组|回本/)
  })

  it("走到第 n 步时，经过的节点和连线是前 n 步的并集", () => {
    const route = ROUTES[0]
    const first = visitedUpTo(route, 0)
    expect([...first.nodes]).toEqual([route.steps[0].node])
    const all = visitedUpTo(route, route.steps.length - 1)
    for (const step of route.steps) {
      expect(all.nodes.has(step.node)).toBe(true)
      for (const edge of step.via ?? []) expect(all.edges.has(edge)).toBe(true)
    }
    expect(visitedUpTo(route, -1).nodes.size).toBe(0)
  })
})

describe("架构页数据：总结", () => {
  it("3–5 条要点", () => {
    expect(SUMMARY.length).toBeGreaterThanOrEqual(3)
    expect(SUMMARY.length).toBeLessThanOrEqual(5)
    for (const item of SUMMARY) {
      expect(item.title.trim()).not.toBe("")
      expect(item.text.trim()).not.toBe("")
    }
  })
})
