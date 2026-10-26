import { useCallback, useEffect, useRef, useState } from "react"

import { fetchEvalRun, fetchEvalRuns, fetchEvalSets, startEval, type EvalRunInfo, type EvalSetInfo } from "@/lib/api"
import type { DemoState } from "@/lib/demo-state"
import { evalFromSnapshot, type EvalState } from "@/lib/eval-state"

export type EvalControls = {
  /** 正在展示的评测：读回的运行，或者事件流里的实时运行。 */
  view: EvalState
  /** 展示的是读回的运行（不是事件流里的实时运行）。 */
  loaded: boolean
  /** 读回的那次运行的编号；展示实时运行时为 null。 */
  loadedId: string | null
  /** 事件流里那次实时运行的编号；本进程还没跑过评测时为 null。 */
  liveId: string | null
  sets: EvalSetInfo[]
  runs: EvalRunInfo[]
  message: string | null
  pending: boolean
  start: (set: string | null, limit: number | null) => Promise<void>
  load: (runId: string) => Promise<void>
  showLive: () => void
}

/**
 * 实时运行的进度在事件流里（`state.eval`）；评测集和已有运行的列表在连上和运行状态变化时
 * 重新拉一次。读回一次已完成的运行时，用同一套归约得到展示状态；有新的运行开始时切回实时。
 *
 * 演示时通常展示已有结果：没有评测在跑时，自动读回一次后端标为 `featured` 的运行（正式报告
 * 那次）。只自动读回一次，演示者切回实时之后不再自动切走。
 */
export function useEval(state: DemoState): EvalControls {
  const [sets, setSets] = useState<EvalSetInfo[]>([])
  const [runs, setRuns] = useState<EvalRunInfo[]>([])
  const [loaded, setLoaded] = useState<{ id: string; state: EvalState } | null>(null)
  const autoLoad = useRef(true)
  const [message, setMessage] = useState<string | null>(null)
  const [pending, setPending] = useState(false)
  const { connected } = state
  const liveId = state.eval.run?.run_id ?? null
  const liveStatus = state.eval.status

  useEffect(() => {
    if (!connected) return
    let live = true
    void Promise.all([fetchEvalSets(), fetchEvalRuns()]).then(([s, r]) => {
      if (!live) return
      if (s.ok) setSets(s.data)
      if (r.ok) setRuns(r.data)
    })
    return () => {
      live = false
    }
  }, [connected, liveId, liveStatus])

  useEffect(() => {
    if (liveStatus !== "running") return
    autoLoad.current = false
    setLoaded(null)
  }, [liveId, liveStatus])

  const start = useCallback(async (set: string | null, limit: number | null) => {
    setPending(true)
    const result = await startEval(set, limit)
    setPending(false)
    setMessage(result.ok ? null : result.message)
    if (result.ok) setLoaded(null)
  }, [])

  const load = useCallback(
    async (runId: string) => {
      if (runId === liveId) {
        setLoaded(null)
        return
      }
      setPending(true)
      const result = await fetchEvalRun(runId)
      setPending(false)
      if (result.ok) {
        setLoaded({ id: runId, state: evalFromSnapshot(result.data) })
        setMessage(null)
      } else {
        setMessage(result.message)
      }
    },
    [liveId],
  )

  useEffect(() => {
    if (!autoLoad.current || liveStatus === "running") return
    const featured = runs.find((run) => run.featured && run.status === "finished")
    if (!featured) return
    autoLoad.current = false
    void load(featured.run_id)
  }, [runs, liveStatus, load])

  const showLive = useCallback(() => {
    autoLoad.current = false
    setLoaded(null)
  }, [])

  return {
    view: loaded?.state ?? state.eval,
    loaded: loaded !== null,
    loadedId: loaded?.id ?? null,
    liveId,
    sets,
    runs,
    message,
    pending,
    start,
    load,
    showLive,
  }
}
