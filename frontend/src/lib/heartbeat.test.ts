import { describe, expect, it } from "vitest"

import {
  applyHeartbeat,
  connectionClosed,
  connectionOpened,
  initialHeartbeatState,
} from "@/lib/heartbeat"

const beat = (seq: number, ts: string) => JSON.stringify({ seq, ts })

describe("心跳事件归约", () => {
  it("按顺序累计心跳并记录最新序号与时间", () => {
    const first = applyHeartbeat(initialHeartbeatState, beat(1, "2026-10-21T10:00:00.000Z"))
    const second = applyHeartbeat(first, beat(2, "2026-10-21T10:00:01.000Z"))

    expect(second.count).toBe(2)
    expect(second.lastSeq).toBe(2)
    expect(second.lastTs).toBe("2026-10-21T10:00:01.000Z")
    expect(second.lastError).toBeNull()
  })

  it("连接状态随打开和关闭变化", () => {
    expect(connectionOpened(initialHeartbeatState).connected).toBe(true)
    expect(connectionClosed(connectionOpened(initialHeartbeatState)).connected).toBe(false)
  })

  it("坏报文被忽略并给出错误说明", () => {
    const state = applyHeartbeat(initialHeartbeatState, "not json")

    expect(state.count).toBe(0)
    expect(state.lastSeq).toBeNull()
    expect(state.lastError).not.toBeNull()
  })

  it("缺字段的报文同样被忽略", () => {
    const state = applyHeartbeat(initialHeartbeatState, JSON.stringify({ seq: 1 }))

    expect(state.count).toBe(0)
    expect(state.lastError).not.toBeNull()
  })
})
