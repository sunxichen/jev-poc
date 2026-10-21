import { useEffect, useReducer } from "react"

import {
  applyHeartbeat,
  connectionClosed,
  connectionFailed,
  connectionOpened,
  initialHeartbeatState,
  type HeartbeatState,
} from "@/lib/heartbeat"

type Action =
  | { type: "opened" }
  | { type: "closed" }
  | { type: "failed"; message: string }
  | { type: "heartbeat"; raw: string }

function reducer(state: HeartbeatState, action: Action): HeartbeatState {
  switch (action.type) {
    case "opened":
      return connectionOpened(state)
    case "closed":
      return connectionClosed(state)
    case "failed":
      return connectionFailed(state, action.message)
    case "heartbeat":
      return applyHeartbeat(state, action.raw)
  }
}

/** 订阅后端 SSE 心跳，返回归约后的界面状态。 */
export function useHeartbeat(url = "/api/events"): HeartbeatState {
  const [state, dispatch] = useReducer(reducer, initialHeartbeatState)

  useEffect(() => {
    const source = new EventSource(url)
    source.onopen = () => dispatch({ type: "opened" })
    source.onerror = () => dispatch({ type: "failed", message: "连接后端失败，正在重连" })
    source.addEventListener("heartbeat", (event) => {
      dispatch({ type: "heartbeat", raw: (event as MessageEvent<string>).data })
    })
    return () => {
      source.close()
      dispatch({ type: "closed" })
    }
  }, [url])

  return state
}
