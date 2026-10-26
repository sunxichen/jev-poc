/**
 * 后台评测（回合 6）的事件 → 界面状态，纯函数。
 *
 * 输入是事件流里的 eval_started / eval_progress / eval_finished，或者读回的已完成运行
 * （`GET /api/evals/runs/<id>`，进度记录与实时推送的 eval_progress 完全相同）。两种来源用
 * 同一个归约，曲线和学习投入回收点的算法只有一份（见 `eval-view.ts`）。
 */

import type {
  EvalProgressData,
  EvalStartedData,
  EvalSummaryData,
  HabitEvent,
} from "@/lib/events.generated"

export type EvalLane = EvalProgressData["lane"]
export const EVAL_LANES: EvalLane[] = ["fast", "baseline"]
/** 表头、图例等窄处用的组名；内部键 fast / baseline 不变。 */
export const LANE_LABELS: Record<EvalLane, string> = { fast: "HabitAgent", baseline: "原 Agent Loop" }
/** 页头和悬停解释里用的全称。 */
export const LANE_FULL_LABELS: Record<EvalLane, string> = {
  fast: "HabitAgent（快通道 + 自进化）",
  baseline: "原有 Agent Loop",
}

/** incomplete：读回的运行没有跑完（命令行中途退出），也不在运行中。 */
export type EvalStatus = "idle" | "running" | "finished" | "failed" | "incomplete"

export type EvalState = {
  run: EvalStartedData | null
  status: EvalStatus
  /** 每组的进度记录，按用例序号排列，同一序号只留一条。 */
  progress: Record<EvalLane, EvalProgressData[]>
  summary: EvalSummaryData | null
  error: string | null
}

export const initialEvalState: EvalState = {
  run: null,
  status: "idle",
  progress: { fast: [], baseline: [] },
  summary: null,
  error: null,
}

export type EvalEvent = Extract<HabitEvent, { type: "eval_started" | "eval_progress" | "eval_finished" }>

export function isEvalEvent(event: HabitEvent): event is EvalEvent {
  return event.type === "eval_started" || event.type === "eval_progress" || event.type === "eval_finished"
}

export function evalReducer(state: EvalState, event: EvalEvent): EvalState {
  switch (event.type) {
    case "eval_started":
      return { ...initialEvalState, run: event.data, status: "running" }
    case "eval_progress": {
      const data = event.data
      if (state.run?.run_id !== data.run_id) return state
      return { ...state, progress: { ...state.progress, [data.lane]: upsert(state.progress[data.lane], data) } }
    }
    case "eval_finished":
      if (state.run?.run_id !== event.data.run_id) return state
      return { ...state, status: event.data.status, summary: event.data.summary, error: event.data.error }
  }
}

function upsert(items: EvalProgressData[], item: EvalProgressData): EvalProgressData[] {
  const rest = items.filter((p) => p.index !== item.index)
  return [...rest, item].sort((a, b) => a.index - b.index)
}

/** `GET /api/evals/runs/<id>` 的返回。 */
export type EvalSnapshot = {
  started: EvalStartedData
  progress: EvalProgressData[]
  status: Exclude<EvalStatus, "idle">
  error: string | null
  summary: EvalSummaryData | null
}

/** 已完成（或中断）的运行 → 与实时归约同样的状态。 */
export function evalFromSnapshot(snapshot: EvalSnapshot): EvalState {
  let state = evalReducer(initialEvalState, wrap("eval_started", snapshot.started))
  for (const item of snapshot.progress) state = evalReducer(state, wrap("eval_progress", item))
  return { ...state, status: snapshot.status, summary: snapshot.summary, error: snapshot.error }
}

function wrap<K extends EvalEvent["type"]>(type: K, data: Extract<EvalEvent, { type: K }>["data"]): EvalEvent {
  return { seq: 0, ts: "", type, data } as EvalEvent
}
