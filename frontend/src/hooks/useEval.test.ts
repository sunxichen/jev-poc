import { act, renderHook, waitFor } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { useEval } from "@/hooks/useEval"
import type { EvalRunInfo } from "@/lib/api"
import { initialDemoState } from "@/lib/demo-state"
import type { EvalSnapshot } from "@/lib/eval-state"

const api = vi.hoisted(() => ({
  fetchEvalSets: vi.fn(),
  fetchEvalRuns: vi.fn(),
  fetchEvalRun: vi.fn(),
  startEval: vi.fn(),
}))
vi.mock("@/lib/api", () => api)

function run(run_id: string, featured: boolean): EvalRunInfo {
  return { run_id, eval_set: "default", total: 50, lanes: ["fast", "baseline"], status: "finished", done: {}, featured }
}

function snapshot(run_id: string): EvalSnapshot {
  return {
    started: { run_id, eval_set: "default", total: 50, lanes: ["fast", "baseline"], kinds: {}, env_changes: [], limit: null },
    progress: [],
    status: "finished",
    error: null,
    summary: null,
  } as unknown as EvalSnapshot
}

const connected = { ...initialDemoState, connected: true }

describe("useEval：回合 6 默认展示已有运行", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    api.fetchEvalSets.mockResolvedValue({ ok: true, data: [] })
    api.fetchEvalRuns.mockResolvedValue({ ok: true, data: [run("small-run", false), run("formal-run", true)] })
    api.fetchEvalRun.mockImplementation(async (id: string) => ({ ok: true, data: snapshot(id) }))
  })

  it("没有评测在跑时自动读回标为 featured 的运行", async () => {
    const { result } = renderHook(() => useEval(connected))
    await waitFor(() => expect(result.current.loadedId).toBe("formal-run"))
    expect(result.current.loaded).toBe(true)
    expect(result.current.view.run?.run_id).toBe("formal-run")
    expect(api.fetchEvalRun).toHaveBeenCalledTimes(1)
  })

  it("切回实时后不再自动切走；选另一次运行就读回那次", async () => {
    const { result, rerender } = renderHook(() => useEval(connected))
    await waitFor(() => expect(result.current.loadedId).toBe("formal-run"))
    act(() => result.current.showLive())
    rerender()
    expect(result.current.loadedId).toBeNull()
    await act(async () => result.current.load("small-run"))
    expect(result.current.loadedId).toBe("small-run")
    expect(api.fetchEvalRun).toHaveBeenCalledTimes(2)
  })
})
