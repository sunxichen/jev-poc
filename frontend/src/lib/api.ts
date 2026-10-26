import type { EvalSnapshot } from "@/lib/eval-state"

export type SubmitResult = { ok: true } | { ok: false; message: string }
export type ApiResult<T> = { ok: true; data: T } | { ok: false; message: string }

export type ScriptStepKind = "request" | "answer" | "env"

/** 剧本的一步（后端 GET /api/script）。判卷用的 truth 不会发到前端。 */
export type ScriptStep = {
  index: number
  kind: ScriptStepKind
  note: string | null
  text?: string
  scenario?: string | null
  change?: string
  /** 请求步骤结束后是否判卷（判 pass 才学习）。 */
  checked?: boolean
}

export type ScriptRound = { id: number; title: string; goal: string; steps: ScriptStep[] }

export type ScriptState = {
  title: string | null
  rounds: ScriptRound[]
  cursor: number
  total: number
  done: boolean
}

export type Switches = { fast_path: boolean; pruning: boolean }

export async function call<T>(method: string, path: string, body?: unknown): Promise<ApiResult<T>> {
  let response: Response
  try {
    response = await fetch(path, {
      method,
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    return { ok: false, message: "连不上后端服务" }
  }
  const payload = (await response.json().catch(() => null)) as unknown
  if (response.ok) return { ok: true, data: payload as T }
  const message = (payload as { message?: unknown } | null)?.message
  if (typeof message === "string") return { ok: false, message }
  return { ok: false, message: response.status === 422 ? "内容不能为空" : `操作失败（${response.status}）` }
}

function done<T>(result: ApiResult<T>): SubmitResult {
  return result.ok ? { ok: true } : result
}

/** 提交一条自由请求。忙碌（409）或服务不可用（503）时返回后端给出的说明。 */
export async function submitRequest(text: string): Promise<SubmitResult> {
  return done(await call("POST", "/api/requests", { text }))
}

export function fetchScript(): Promise<ApiResult<ScriptState>> {
  return call("GET", "/api/script")
}

/** 执行剧本下一步；`text` 是演示者改过的请求或回答，不给就用剧本预填的。 */
export function runNextStep(text?: string): Promise<ApiResult<ScriptState>> {
  return call("POST", "/api/script/next", { text: text ?? null })
}

export function skipStep(): Promise<ApiResult<ScriptState>> {
  return call("POST", "/api/script/skip")
}

export function resetDemo(): Promise<ApiResult<ScriptState>> {
  return call("POST", "/api/reset")
}

export async function answerClarification(text: string): Promise<SubmitResult> {
  return done(await call("POST", "/api/clarification", { text }))
}

export async function cancelClarification(): Promise<SubmitResult> {
  return done(await call("POST", "/api/clarification/cancel"))
}

export function fetchSwitches(): Promise<ApiResult<Switches>> {
  return call("GET", "/api/switches")
}

export function updateSwitches(switches: Partial<Switches>): Promise<ApiResult<Switches>> {
  return call("PUT", "/api/switches", switches)
}

// ---------------------------------------------------------------- 后台评测（回合 6）

export type EvalSetInfo = {
  name: string
  total: number
  kinds: Record<string, number>
  mix: Record<string, number>
  env_changes: number
  default: boolean
}

/** 一次运行的列表项（`GET /api/evals/runs`）。 */
export type EvalRunInfo = {
  run_id: string
  eval_set: string
  total: number
  lanes: string[]
  status: EvalSnapshot["status"]
  done: Record<string, number>
  /** 默认展示的那次运行（后端配置 `featured_eval_run`）。 */
  featured: boolean
}

export function fetchEvalSets(): Promise<ApiResult<EvalSetInfo[]>> {
  return call("GET", "/api/evals/sets")
}

export function fetchEvalRuns(): Promise<ApiResult<EvalRunInfo[]>> {
  return call("GET", "/api/evals/runs")
}

/** 读回一次运行的完整记录（进度记录与实时推送的 eval_progress 相同）。 */
export function fetchEvalRun(runId: string): Promise<ApiResult<EvalSnapshot>> {
  return call("GET", `/api/evals/runs/${encodeURIComponent(runId)}`)
}

/** 启动后台评测；已经有一次在跑（409）时返回后端的说明。进度经事件流推送。 */
export async function startEval(set: string | null, limit: number | null): Promise<SubmitResult> {
  return done(await call("POST", "/api/evals", { set, limit }))
}

export function evalReportUrl(runId: string): string {
  return `/api/evals/runs/${encodeURIComponent(runId)}/report.md`
}
