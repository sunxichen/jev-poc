import { useEffect, useState } from "react"

import type { ApiResult } from "@/lib/api"
import type { DemoState } from "@/lib/demo-state"
import {
  fetchSkillDiff,
  fetchSkillHistory,
  fetchSkills,
  type SkillDiff,
  type SkillHistory,
  type SkillSummary,
} from "@/lib/skills-api"

/**
 * 技能库的内容不在事件流里：连上、重置、忙碌状态变化（请求结束、学习结束都会改统计或
 * 版本）时重新拉一次。返回 null 表示还没拉到。
 */
export function useSkills(state: DemoState): SkillSummary[] | null {
  const [skills, setSkills] = useState<SkillSummary[] | null>(null)
  const revision = libraryRevision(state)
  useEffect(() => {
    if (!state.connected) return
    return load(fetchSkills, setSkills)
  }, [state.connected, revision])
  return skills
}

/** 某个技能的版本时间线和 diff（默认上一个版本 → 当前版本）。没有技能时为 null。 */
export function useSkillEvolution(
  state: DemoState,
  name: string | null,
  versions?: { from: number; to: number },
): { history: SkillHistory | null; diff: SkillDiff | null } {
  const [history, setHistory] = useState<SkillHistory | null>(null)
  const [diff, setDiff] = useState<SkillDiff | null>(null)
  const revision = libraryRevision(state)
  const from = versions?.from
  const to = versions?.to
  useEffect(() => {
    if (!state.connected || !name) return
    const stopHistory = load(() => fetchSkillHistory(name), setHistory)
    const stopDiff = load(() => fetchSkillDiff(name, from, to), setDiff)
    return () => {
      stopHistory()
      stopDiff()
    }
  }, [state.connected, name, from, to, revision])
  // 换了技能时，上一次拉到的是别的技能，不展示
  return {
    history: history?.name === name ? history : null,
    diff: diff?.name === name && (from === undefined || diff.from_version === from) ? diff : null,
  }
}

function libraryRevision(state: DemoState): string {
  const runs = state.evolution.runs
  return `${state.resets}:${state.busy.busy}:${runs.length}:${runs.at(-1)?.status ?? ""}`
}

function load<T>(fetcher: () => Promise<ApiResult<T>>, set: (value: T | null) => void): () => void {
  let live = true
  void fetcher().then((result) => {
    // 拉取失败（例如运行时还不可用、学习中途读到一半）时保留上一次的内容
    if (live && result.ok) set(result.data)
  })
  return () => {
    live = false
  }
}
