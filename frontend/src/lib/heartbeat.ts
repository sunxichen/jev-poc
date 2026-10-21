/**
 * SSE 事件流 → 界面状态的纯函数归约（PRD 测试 seam 6）。
 * ticket 01 只处理 `heartbeat` 事件；后续 ticket 在这里接入完整事件类型。
 */

export type HeartbeatState = {
  connected: boolean
  count: number
  lastSeq: number | null
  lastTs: string | null
  lastError: string | null
}

export const initialHeartbeatState: HeartbeatState = {
  connected: false,
  count: 0,
  lastSeq: null,
  lastTs: null,
  lastError: null,
}

type HeartbeatPayload = { seq?: unknown; ts?: unknown }

/** 连接建立：清掉上一次的错误，但保留计数。 */
export function connectionOpened(state: HeartbeatState): HeartbeatState {
  return { ...state, connected: true, lastError: null }
}

/** 连接断开。 */
export function connectionClosed(state: HeartbeatState): HeartbeatState {
  return { ...state, connected: false }
}

/** 连接出错。 */
export function connectionFailed(state: HeartbeatState, message: string): HeartbeatState {
  return { ...state, connected: false, lastError: message }
}

/**
 * 归约一条 `heartbeat` 事件。报文无法解析或缺字段时原样返回，
 * 界面不会因为一条坏消息而崩掉。
 */
export function applyHeartbeat(state: HeartbeatState, raw: string): HeartbeatState {
  let payload: HeartbeatPayload
  try {
    payload = JSON.parse(raw) as HeartbeatPayload
  } catch {
    return { ...state, lastError: "心跳报文不是合法 JSON" }
  }
  if (typeof payload.seq !== "number" || typeof payload.ts !== "string") {
    return { ...state, lastError: "心跳报文缺少 seq 或 ts" }
  }
  return {
    ...state,
    count: state.count + 1,
    lastSeq: payload.seq,
    lastTs: payload.ts,
    lastError: null,
  }
}
