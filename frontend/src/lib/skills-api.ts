/** 技能库接口（后端 `GET /api/skills…`）：数据都来自技能库本身，界面只读。 */

import { call, type ApiResult } from "@/lib/api"

export type SkillStatus = "active" | "candidate" | "disabled"

export type SkillSummary = {
  name: string
  version: number
  status: SkillStatus
  versions: number[]
  when_to_use: string
  /** 被快通道选中的次数（命中）。 */
  matched: number
  succeeded: number
  exec_error: number
  verify_failed: number
  utility: number | null
  last_used: string | null
  needs_review: boolean
  cases: number
}

export type HistoryEntry = {
  kind: "admitted" | "upgraded" | "rejected" | "disabled"
  version: number
  operation: "distill" | "repair" | "merge" | null
  source_trace: string | null
  at: string | null
  summary: string | null
  errors: string[]
}

export type SkillHistory = {
  name: string
  version: number
  status: SkillStatus
  versions: number[]
  history: HistoryEntry[]
}

export type FileDiff = { path: string; changed: boolean; diff: string }

export type SkillDiff = { name: string; from_version: number; to_version: number; files: FileDiff[] }

export type SkillFile = { path: string; content: string }

export type SkillFiles = {
  name: string
  version: number
  current_version: number
  status: SkillStatus
  versions: number[]
  files: SkillFile[]
  changelog: string
}

export async function fetchSkills(): Promise<ApiResult<SkillSummary[]>> {
  const result = await call<{ skills: SkillSummary[] }>("GET", "/api/skills")
  return result.ok ? { ok: true, data: result.data.skills } : result
}

export function fetchSkillHistory(name: string): Promise<ApiResult<SkillHistory>> {
  return call("GET", `/api/skills/${encodeURIComponent(name)}/history`)
}

/** 某个版本快照的文件原文；不给版本号时是当前版本。 */
export function fetchSkillFiles(name: string, version?: number): Promise<ApiResult<SkillFiles>> {
  const suffix = version !== undefined ? `?version=${version}` : ""
  return call("GET", `/api/skills/${encodeURIComponent(name)}/files${suffix}`)
}

/** 不给版本号时比较上一个版本和当前版本。 */
export function fetchSkillDiff(name: string, from?: number, to?: number): Promise<ApiResult<SkillDiff>> {
  const query = new URLSearchParams()
  if (from !== undefined) query.set("from_version", String(from))
  if (to !== undefined) query.set("to_version", String(to))
  const suffix = query.size > 0 ? `?${query}` : ""
  return call("GET", `/api/skills/${encodeURIComponent(name)}/diff${suffix}`)
}
