import { useEffect, useReducer } from "react"

import { demoReducer, initialDemoState, type DemoState } from "@/lib/demo-state"
import { EVENT_TYPES } from "@/lib/events.generated"

/** 订阅演示服务的 SSE 事件流，经纯函数归约成界面状态。 */
export function useDemoStream(url = "/api/events"): DemoState {
  const [state, dispatch] = useReducer(demoReducer, initialDemoState)

  useEffect(() => {
    const source = new EventSource(url)
    source.onopen = () => dispatch({ kind: "opened" })
    source.onerror = () => dispatch({ kind: "failed", message: "与后端的连接断开，正在重连" })
    const onEvent = (event: MessageEvent<string>) => dispatch({ kind: "raw", raw: event.data })
    for (const type of EVENT_TYPES) source.addEventListener(type, onEvent)
    return () => source.close()
  }, [url])

  return state
}
