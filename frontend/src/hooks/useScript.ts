import { useCallback, useEffect, useState } from "react"

import {
  fetchScript,
  fetchSwitches,
  updateSwitches,
  type ApiResult,
  type ScriptState,
  type Switches,
} from "@/lib/api"
import type { DemoState } from "@/lib/demo-state"

export type ScriptControls = {
  script: ScriptState | null
  switches: Switches | null
  message: string | null
  /** 执行一个剧本操作；成功时用返回的剧本状态替换当前状态，失败时显示后端的说明。 */
  run: (action: () => Promise<ApiResult<ScriptState>>) => Promise<boolean>
  setMessage: (message: string | null) => void
  toggleFastPath: () => Promise<void>
  togglePruning: () => Promise<void>
}

/**
 * 剧本位置和开关是后端的状态，不在事件流里：连上、重置（demo_reset）或忙碌状态变化时
 * 重新拉一次，执行操作后直接用返回值。
 */
export function useScript(state: DemoState): ScriptControls {
  const [script, setScript] = useState<ScriptState | null>(null)
  const [switches, setSwitches] = useState<Switches | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const { connected, resets } = state
  const busy = state.busy.busy

  useEffect(() => {
    if (!connected) return
    let live = true
    void Promise.all([fetchScript(), fetchSwitches()]).then(([s, w]) => {
      if (!live) return
      if (s.ok) setScript(s.data)
      if (w.ok) setSwitches(w.data)
    })
    return () => {
      live = false
    }
  }, [connected, resets, busy])

  const run = useCallback(async (action: () => Promise<ApiResult<ScriptState>>) => {
    const result = await action()
    if (result.ok) {
      setScript(result.data)
      setMessage(null)
      return true
    }
    setMessage(result.message)
    return false
  }, [])

  const toggleFastPath = useCallback(async () => {
    if (!switches) return
    const result = await updateSwitches({ fast_path: !switches.fast_path })
    if (result.ok) setSwitches(result.data)
    else setMessage(result.message)
  }, [switches])

  const togglePruning = useCallback(async () => {
    if (!switches) return
    const result = await updateSwitches({ pruning: !switches.pruning })
    if (result.ok) setSwitches(result.data)
    else setMessage(result.message)
  }, [switches])

  return { script, switches, message, run, setMessage, toggleFastPath, togglePruning }
}
