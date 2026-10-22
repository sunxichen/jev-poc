import { useCallback, useEffect, useState } from "react"

import { fetchEvalRun, fetchEvalRuns, fetchEvalSets, startEval, type EvalRunInfo, type EvalSetInfo } from "@/lib/api"
import type { DemoState } from "@/lib/demo-state"
import { evalFromSnapshot, type EvalState } from "@/lib/eval-state"

export type EvalControls = {
  /** 正在展示的评测：读回的运行，或者事件流里的实时运行。 */
  view: EvalState
  /** 展示的是读回的运行（不是事件流里的实时运行）。 */
  loaded: boolean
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
 */
export function useEval(state: DemoState): EvalControls {
  const [sets, setSets] = useState<EvalSetInfo[]>([])
  const [runs, setRuns] = useState<EvalRunInfo[]>([])
  const [loaded, setLoaded] = useState<EvalState | null>(null)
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
    if (liveStatus === "running") setLoaded(null)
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
        setLoaded(evalFromSnapshot(result.data))
        setMessage(null)
      } else {
        setMessage(result.message)
      }
    },
    [liveId],
  )

  return {
    view: loaded ?? state.eval,
    loaded: loaded !== null,
    sets,
    runs,
    message,
    pending,
    start,
    load,
    showLive: () => setLoaded(null),
  }
}
