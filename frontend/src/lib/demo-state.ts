/**
 * 事件流 → 界面状态的纯函数归约（PRD 测试 seam 6）。
 *
 * 输入是演示服务 SSE 上的事件外层（`HabitEvent`，类型由后端生成），输出是与渲染无关的
 * 界面状态：每条请求的快通道决策、慢通道各轮、路径与计量、技能工坊进度、服务的
 * 忙碌状态、正在等待回答的反问和环境变化记录。怎样摆到屏幕上（阶段对齐、结论文案、节省比例）见 `demo-view.ts`。
 */

import { evalReducer, initialEvalState, type EvalState } from "@/lib/eval-state"
import {
  EVENT_TYPES,
  type BusyChangedData,
  type CheckData,
  type ClarificationAskedData,
  type ContextPrunedData,
  type CostData,
  type DecisionMadeData,
  type EffectsDiscardedData,
  type EnvChangedData,
  type EventType,
  type FallbackData,
  type ForgeFinishedData,
  type HabitEvent,
  type ParamFilledData,
  type ScriptErrorData,
  type StagedEffectData,
} from "@/lib/events.generated"
import { initialEvolution, reduceEvolution, type EvolutionState } from "@/lib/evolution"

export type StageId = "understand" | "explore" | "fetch" | "produce" | "verify"

export type DecisionView = {
  decisionId: string
  questionId: string
  question: string
  picked: string | null
  /** 与阈值比较的概率：choice 为胜出项，noul 为 yes。 */
  prob: number
  probs: Record<string, number>
  threshold: number
  passed: boolean
  mode: DecisionMadeData["mode"]
  modelVersion: string
  latencyMs: number
  /** 主决策后端不可用，这次判定由降级后端（大模型模拟打分）给出。 */
  degraded: boolean
}

export type ParamView = {
  name: string
  value: unknown
  source: ParamFilledData["source"]
  prob: number | null
}

export type ScriptView = {
  skill: string
  version: number
  params: Record<string, unknown>
  status: "running" | "ok" | "error"
  latencyMs: number | null
  toolCalls: number | null
  summary: string | null
  error: ScriptErrorData | null
}

/** 一次反问：问题和回答（还没回答或拿不到回答时为 null）。 */
export type ClarificationView = {
  source: ClarificationAskedData["source"]
  question: string
  /** 快通道反问缺的参数；慢通道模型自己提的问题没有。 */
  params: string[]
  answer: string | null
  superfluous: boolean | null
}

/** 暂存清单：脚本"打算做什么"，D4 通过后提交，执行异常或 D4 不通过时丢弃。 */
export type EffectsView = {
  status: "staged" | "committed" | "discarded"
  items: StagedEffectData[]
  /** 提交时每一项是否都执行成功；没提交时为 null。 */
  ok: boolean | null
  reason: EffectsDiscardedData["reason"] | null
}

export type FastLane = {
  match: DecisionView | null
  /** 所有技能的 D2；界面只展示选中技能的那几条。 */
  preconditions: DecisionView[]
  params: ParamView[]
  paramDecisions: DecisionView[]
  script: ScriptView | null
  verify: DecisionView | null
  effects: EffectsView | null
  fallback: Pick<FallbackData, "reason" | "detail"> | null
  /** 已完成的 Jev 调用耗时之和；同一次调用里的问题共享耗时，只计一次。 */
  jevMs: number
}

export type SlowCall = {
  name: string
  args: Record<string, unknown>
  ok: boolean | null
  error: string | null
  latencyMs: number | null
}

export type SlowRound = {
  step: number
  model: string
  thought: string | null
  calls: SlowCall[]
  /** 没有工具调用的一轮就是最终回答。 */
  answer: string | null
  inputTokens: number
  outputTokens: number
  cachedTokens: number
  latencyMs: number
  stage: StageId
}

export type ForgeView = {
  status: "running" | "done"
  attempt: number
  stage: string | null
  outcome: ForgeFinishedData["outcome"] | null
  operation: ForgeFinishedData["operation"] | null
  skill: { name: string; version: number } | null
  mergeTarget: string | null
  learnMs: number | null
  /** 学习的费用（元，后端按 forge 模型估算），学完才有。 */
  learnCny: number | null
}

export type RequestView = {
  id: string
  text: string
  /** started：收到请求，还不知道走哪条通道。 */
  phase: "started" | "fast" | "slow" | "done"
  path: "slow" | "fast_hit" | "fast_fallback" | null
  fallbackReason: FallbackData["reason"] | null
  fast: FastLane | null
  slow: SlowRound[]
  clarifications: ClarificationView[]
  /** 入口裁剪（D7）改动过的工具输出，按发生顺序；开关关闭时始终为空。 */
  pruning: ContextPrunedData[]
  cost: CostData | null
  /** 判卷结论：请求带了场景和真实参数时才有；判 pass 才会学习。 */
  check: CheckData | null
  forge: ForgeView | null
  error: string | null
}

export type BusyView = Pick<BusyChangedData, "busy" | "activity">

/** 系统正在等演示者回答的反问。请求在后端停住，直到回答、取消或超时。 */
export type AwaitingView = {
  requestId: string
  source: ClarificationAskedData["source"]
  question: string
  params: string[]
}

export type EnvChangeView = {
  scenario: string
  changeId: string
  title: string
  description: string
  /** false：这个操作之前已经执行过，这次没有再改。 */
  changed: boolean
  /** 环境变化发生时已经有几条请求，用来在时间线上定位。 */
  afterRequests: number
}

export type DemoState = {
  connected: boolean
  busy: BusyView
  requests: RequestView[]
  awaiting: AwaitingView | null
  envChanges: EnvChangeView[]
  /** 技能进化：每次学习（归纳 / 修复 / 合并）的步骤和结果，见 `lib/evolution.ts`。 */
  evolution: EvolutionState
  /** 收到过几次 demo_reset；界面据此重新拉取剧本位置和开关。 */
  resets: number
  /** 后台评测（回合 6）。与演示环境互不相干，重置演示时保留。 */
  eval: EvalState
  lastSeq: number
  lastType: EventType | null
  streamError: string | null
}

export const initialDemoState: DemoState = {
  connected: false,
  busy: { busy: false, activity: null },
  requests: [],
  awaiting: null,
  envChanges: [],
  evolution: initialEvolution,
  resets: 0,
  eval: initialEvalState,
  lastSeq: 0,
  lastType: null,
  streamError: null,
}

export type DemoAction =
  | { kind: "opened" }
  | { kind: "failed"; message: string }
  | { kind: "event"; event: HabitEvent }
  | { kind: "raw"; raw: string }

export function demoReducer(state: DemoState, action: DemoAction): DemoState {
  switch (action.kind) {
    case "opened":
      // 服务在新连接上会补发全部历史，所以从空状态重新归约
      return { ...initialDemoState, connected: true }
    case "failed":
      return { ...state, connected: false, streamError: action.message }
    case "raw": {
      const event = parseEvent(action.raw)
      return event ? reduceEvent(state, event) : { ...state, streamError: "收到一条无法识别的事件" }
    }
    case "event":
      return reduceEvent(state, action.event)
  }
}

export function reduceEvents(events: HabitEvent[], state: DemoState = initialDemoState): DemoState {
  return events.reduce(reduceEvent, state)
}

const KNOWN_TYPES = new Set<string>(EVENT_TYPES)

/** 解析一条 SSE 载荷；形状不对时返回 null，界面不会因为一条坏消息而崩掉。 */
export function parseEvent(raw: string): HabitEvent | null {
  let value: unknown
  try {
    value = JSON.parse(raw)
  } catch {
    return null
  }
  if (typeof value !== "object" || value === null) return null
  const { seq, ts, type, data } = value as Record<string, unknown>
  if (typeof seq !== "number" || typeof ts !== "string" || typeof type !== "string") return null
  if (!KNOWN_TYPES.has(type) || typeof data !== "object" || data === null) return null
  return value as HabitEvent
}

export function reduceEvent(state: DemoState, event: HabitEvent): DemoState {
  if (event.seq <= state.lastSeq) return state
  const next = applyEvent(settleAwaiting(state, event), event)
  const evolution = reduceEvolution(state.evolution, event)
  return { ...next, evolution, lastSeq: event.seq, lastType: event.type }
}

/**
 * 与后端一致：反问之后，同一条请求上的任何新事件（回答、回退、重新填参数……）或请求结束，
 * 都说明这次反问已经有了结局。
 */
function settleAwaiting(state: DemoState, event: HabitEvent): DemoState {
  const awaiting = state.awaiting
  if (!awaiting || event.type === "clarification_asked") return state
  const requestId = "request_id" in event.data ? event.data.request_id : null
  const ended = event.type === "busy_changed" && !event.data.busy
  return requestId === awaiting.requestId || ended ? { ...state, awaiting: null } : state
}

function applyEvent(state: DemoState, event: HabitEvent): DemoState {
  switch (event.type) {
    case "busy_changed": {
      const { busy, activity, request_id, error } = event.data
      const withBusy = { ...state, busy: { busy, activity } }
      if (!busy && error && request_id) {
        return updateRequest(withBusy, request_id, (r) => ({ ...r, phase: "done", error }))
      }
      return withBusy
    }
    case "request_received":
      return {
        ...state,
        requests: [
          ...state.requests,
          {
            id: event.data.request_id,
            text: event.data.text,
            phase: "started",
            path: null,
            fallbackReason: null,
            fast: null,
            slow: [],
            clarifications: [],
            pruning: [],
            cost: null,
            check: null,
            forge: null,
            error: null,
          },
        ],
      }
    case "decision_made":
      return updateRequest(state, event.data.request_id, (r) =>
        applyDecision(r, event.data, state.lastType === "decision_made"),
      )
    case "param_filled":
      return updateFast(state, event.data.request_id, (fast) => {
        const param: ParamView = {
          name: event.data.name,
          value: event.data.value,
          source: event.data.source,
          prob: event.data.prob,
        }
        // 反问之后会重新填一遍参数，同名参数以后一次为准
        const index = fast.params.findIndex((p) => p.name === param.name)
        const params =
          index < 0 ? [...fast.params, param] : fast.params.map((p, i) => (i === index ? param : p))
        return { ...fast, params }
      })
    case "clarification_asked":
      return updateRequest(
        {
          ...state,
          awaiting: {
            requestId: event.data.request_id,
            source: event.data.source,
            question: event.data.question,
            params: event.data.params ?? [],
          },
        },
        event.data.request_id,
        (r) => ({
        ...r,
        clarifications: [
          ...r.clarifications,
          {
            source: event.data.source,
            question: event.data.question,
            params: event.data.params ?? [],
            answer: null,
            superfluous: null,
          },
        ],
        }),
      )
    case "clarification_answered":
      return updateRequest(state, event.data.request_id, (r) => {
        const data = event.data
        const index = r.clarifications.findIndex(
          (c) => c.answer === null && c.source === data.source && c.question === data.question,
        )
        if (index < 0) return r
        const clarifications = r.clarifications.map((c, i) =>
          i === index ? { ...c, answer: data.answer, superfluous: data.superfluous } : c,
        )
        return { ...r, clarifications }
      })
    case "script_started":
      return updateFast(state, event.data.request_id, (fast) => ({
        ...fast,
        script: {
          skill: event.data.skill,
          version: event.data.version,
          params: event.data.params,
          status: "running",
          latencyMs: null,
          toolCalls: null,
          summary: null,
          error: null,
        },
      }))
    case "script_finished":
      return updateFast(state, event.data.request_id, (fast) => ({
        ...fast,
        script: {
          skill: event.data.skill,
          version: event.data.version,
          params: fast.script?.params ?? {},
          status: event.data.ok ? "ok" : "error",
          latencyMs: event.data.latency_ms,
          toolCalls: event.data.tool_calls,
          summary: event.data.summary,
          error: event.data.error,
        },
      }))
    case "effects_staged":
      return updateFast(state, event.data.request_id, (fast) => ({
        ...fast,
        effects: { status: "staged", items: event.data.effects, ok: null, reason: null },
      }))
    case "effects_committed":
      return updateFast(state, event.data.request_id, (fast) => ({
        ...fast,
        effects: { status: "committed", items: event.data.effects, ok: event.data.ok, reason: null },
      }))
    case "effects_discarded":
      return updateFast(state, event.data.request_id, (fast) => ({
        ...fast,
        effects: { status: "discarded", items: event.data.effects, ok: null, reason: event.data.reason },
      }))
    case "fallback":
      return updateRequest(state, event.data.request_id, (r) => ({
        ...r,
        phase: "slow",
        fallbackReason: event.data.reason,
        fast: {
          ...(r.fast ?? emptyFastLane()),
          fallback: { reason: event.data.reason, detail: event.data.detail },
        },
      }))
    case "llm_step":
      return updateRequest(state, event.data.request_id, (r) => {
        const calls = event.data.tool_calls.map((call) => ({
          name: call.name,
          args: call.args,
          ok: null,
          error: null,
          latencyMs: null,
        }))
        const round: SlowRound = {
          step: event.data.step,
          model: event.data.model,
          thought: calls.length > 0 ? blankToNull(event.data.content) : null,
          calls,
          answer: calls.length === 0 ? (event.data.content ?? "") : null,
          inputTokens: event.data.input_tokens,
          outputTokens: event.data.output_tokens,
          cachedTokens: event.data.cached_tokens,
          latencyMs: event.data.latency_ms,
          stage: classifyRound(
            calls.map((c) => c.name),
            r.slow,
          ),
        }
        return { ...r, phase: "slow", slow: [...r.slow, round] }
      })
    case "tool_step":
      return updateRequest(state, event.data.request_id, (r) => {
        const data = event.data
        const slow = r.slow.map((round) => {
          if (round.step !== data.step) return round
          const index = round.calls.findIndex((c) => c.name === data.tool && c.ok === null)
          if (index < 0) return round
          const calls = round.calls.map((call, i) =>
            i === index
              ? { ...call, ok: data.ok, error: data.error, latencyMs: data.latency_ms }
              : call,
          )
          return { ...round, calls }
        })
        return { ...r, slow }
      })
    case "context_pruned": {
      const { request_id: id, ...pruned } = event.data
      return updateRequest(state, id, (r) => ({ ...r, pruning: [...r.pruning, { request_id: id, ...pruned }] }))
    }
    case "metrics_updated":
      return updateRequest(state, event.data.request_id, (r) => ({
        ...r,
        phase: "done",
        path: event.data.path,
        fallbackReason: event.data.fallback_reason,
        cost: event.data.cost,
        check: event.data.check,
      }))
    case "forge_started":
      return updateRequest(state, event.data.request_id, (r) => ({
        ...r,
        forge: {
          status: "running",
          attempt: 0,
          stage: null,
          outcome: null,
          operation: event.data.operation,
          skill: event.data.skill ? { name: event.data.skill, version: -1 } : null,
          mergeTarget: null,
          learnMs: null,
          learnCny: null,
        },
      }))
    case "forge_step":
      return updateForge(state, event.data.request_id, (forge) => ({
        ...forge,
        attempt: event.data.attempt,
        stage: event.data.stage,
      }))
    case "skill_admitted":
    case "skill_upgraded":
      return updateForge(state, event.data.request_id, (forge) => ({
        ...forge,
        skill: { name: event.data.name, version: event.data.version },
      }))
    case "skill_rejected":
      return state
    case "forge_finished":
      return updateForge(state, event.data.request_id, (forge) => ({
        ...forge,
        status: "done",
        outcome: event.data.outcome,
        operation: event.data.operation,
        skill: event.data.skill ? { name: event.data.skill, version: event.data.version ?? -1 } : forge.skill,
        mergeTarget: event.data.merge_target,
        learnMs: event.data.cost.total_ms,
        learnCny: event.data.cost.cny.total,
      }))
    case "env_changed":
      return { ...state, envChanges: [...state.envChanges, toEnvChange(event.data, state.requests.length)] }
    case "demo_reset":
      // 新的空技能库 + 初始数据：界面回到初始状态，连接保持不变；后台评测照常
      return { ...initialDemoState, connected: state.connected, resets: state.resets + 1, eval: state.eval }
    case "eval_started":
    case "eval_progress":
    case "eval_finished":
      return { ...state, eval: evalReducer(state.eval, event) }
  }
}

function toEnvChange(data: EnvChangedData, afterRequests: number): EnvChangeView {
  return {
    scenario: data.scenario,
    changeId: data.change_id,
    title: data.title,
    description: data.description,
    changed: data.changed,
    afterRequests,
  }
}

function applyDecision(
  request: RequestView,
  data: DecisionMadeData,
  sameCall: boolean,
): RequestView {
  const view = toDecisionView(data)
  const point = data.decision_id.split(".", 1)[0]
  // D5 / D6 属于技能工坊，D7 属于慢通道的入口裁剪（结果见 context_pruned），都不在快通道一栏
  if (point === "D5" || point === "D6" || point === "D7") return request
  const fast = request.fast ?? emptyFastLane()
  const jevMs = sameCall ? fast.jevMs : fast.jevMs + data.latency_ms
  request = request.phase === "started" ? { ...request, phase: "fast" } : request
  switch (point) {
    case "D1":
      return { ...request, fast: { ...fast, jevMs, match: view } }
    case "D2":
      return { ...request, fast: { ...fast, jevMs, preconditions: [...fast.preconditions, view] } }
    case "D3":
      return { ...request, fast: { ...fast, jevMs, paramDecisions: [...fast.paramDecisions, view] } }
    case "D4":
      return { ...request, fast: { ...fast, jevMs, verify: view } }
    default:
      return request
  }
}

function toDecisionView(data: DecisionMadeData): DecisionView {
  const prob =
    data.primitive === "noul"
      ? (data.probs.yes ?? 0)
      : data.picked !== null
        ? (data.probs[data.picked] ?? 0)
        : Math.max(0, ...Object.values(data.probs))
  return {
    decisionId: data.decision_id,
    questionId: data.question_id,
    question: data.question,
    picked: data.picked,
    prob,
    probs: data.probs,
    threshold: data.threshold,
    passed: data.passed,
    mode: data.mode,
    modelVersion: data.model_version,
    latencyMs: data.latency_ms,
    degraded: data.degraded,
  }
}

function emptyFastLane(): FastLane {
  return {
    match: null,
    preconditions: [],
    params: [],
    paramDecisions: [],
    script: null,
    verify: null,
    effects: null,
    fallback: null,
    jevMs: 0,
  }
}

/**
 * 慢通道一轮属于哪个阶段，按这一轮调用的第一个工具判断。这是展示用的映射：
 * 列表 → 理解请求，看表结构 → 摸清数据，查询 → 取数（已经产出过结果之后再查就是核对），
 * 导出或最终回答 → 产出结果。不认识的工具沿用上一轮的阶段。
 */
export function classifyRound(tools: string[], previous: SlowRound[]): StageId {
  const produced = previous.some((round) => round.stage === "produce")
  const first = tools[0]
  if (first === undefined) return "produce"
  const stage = TOOL_STAGES[first]
  if (stage === "fetch" && produced) return "verify"
  return stage ?? previous.at(-1)?.stage ?? "fetch"
}

const TOOL_STAGES: Record<string, StageId> = {
  ask_user: "understand",
  list_tables: "understand",
  describe_table: "explore",
  query_sql: "fetch",
  write_excel: "produce",
  make_chart: "produce",
}

function blankToNull(text: string | null): string | null {
  return text && text.trim() ? text.trim() : null
}

function updateRequest(
  state: DemoState,
  id: string,
  update: (request: RequestView) => RequestView,
): DemoState {
  const index = state.requests.findIndex((r) => r.id === id)
  if (index < 0) return state
  const requests = state.requests.slice()
  requests[index] = update(requests[index])
  return { ...state, requests }
}

function updateFast(state: DemoState, id: string, update: (fast: FastLane) => FastLane): DemoState {
  return updateRequest(state, id, (r) => ({ ...r, fast: update(r.fast ?? emptyFastLane()) }))
}

function updateForge(
  state: DemoState,
  id: string,
  update: (forge: ForgeView) => ForgeView,
): DemoState {
  return updateRequest(state, id, (r) => (r.forge ? { ...r, forge: update(r.forge) } : r))
}
