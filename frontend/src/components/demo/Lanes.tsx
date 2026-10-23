import { AnimatePresence, motion, type Transition } from "framer-motion"

import { Confidence } from "@/components/demo/primitives"
import { SourceTag } from "@/components/demo/primitives"
import type {
  ClarificationView,
  DecisionView,
  DemoState,
  EffectsView,
  RequestView,
  SlowRound,
} from "@/lib/demo-state"
import {
  FALLBACK_LABELS,
  NO_MATCH,
  fastTotals,
  formatSeconds,
  formatTokens,
  prunedLabel,
  slowClarification,
  slowReference,
  slowTotals,
  stageRows,
  type FastItem,
  type Reference,
  type StageRow,
} from "@/lib/demo-view"
import { MeterPanel } from "@/components/demo/Meter"

/** 快通道干脆利落：短促、几乎同时出现；慢通道一轮一轮缓慢展开。 */
const FAST_IN: Transition = { duration: 0.16, ease: "easeOut" }
const SLOW_IN: Transition = { duration: 0.8, ease: [0.16, 1, 0.3, 1] }

// 按双通道区域自身的宽度（main 是 @container）收放，而不是按视口：两侧栏的宽度也在变
const GRID =
  "grid grid-cols-[4.5rem_minmax(0,1fr)_minmax(0,1fr)] @xl:grid-cols-[7.5rem_minmax(0,1fr)_minmax(0,1fr)]"
const FAST_COL = "min-w-0 pr-3 @xl:pr-6"
const SLOW_COL = "min-w-0 border-l border-line pl-3 @xl:pl-6"

export function Lanes({ state, request }: { state: DemoState; request: RequestView | null }) {
  const reference = request ? slowReference(state, request) : null
  const rows = request ? stageRows(request, reference) : emptyRows()
  const slowRunning = request?.phase === "slow" && reference?.own

  return (
    <div className="flex flex-col px-3 pb-8 @xl:px-6">
      <div className={`${GRID} sticky top-0 z-10 bg-paper pt-5 pb-3`}>
        <div />
        <div className={FAST_COL}>
          <LaneHeader
            title="凭经验直接办"
            totals={request ? fastTotals(request) : null}
            note={request && !request.fast && request.phase !== "started" ? "这次没有可用的经验" : null}
          />
        </div>
        <div className={SLOW_COL}>
          <LaneHeader
            title="从头想一遍"
            totals={reference ? slowTotals(reference.request.slow) : null}
            note={
              reference && !reference.own
                ? `对照：第 ${reference.number} 条请求 · ${reference.request.text}`
                : request?.fast && !reference
                  ? "这次没有从头想，也没有可对照的记录"
                  : null
            }
            thinking={Boolean(slowRunning)}
          />
        </div>
      </div>

      {rows.map((row) => (
        <StageRowView key={row.stage} row={row} requestId={request?.id ?? "none"} reference={reference} />
      ))}

      {request ? <MeterPanel request={request} reference={reference} /> : null}
    </div>
  )
}

function emptyRows(): StageRow[] {
  return stageRows(
    {
      id: "none",
      text: "",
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
    null,
  )
}

function LaneHeader({
  title,
  totals,
  note,
  thinking = false,
}: {
  title: string
  totals: { ms: number; tokens: number | null } | null
  note: string | null
  thinking?: boolean
}) {
  return (
    <div className="min-w-0">
      <div className="flex flex-wrap items-baseline gap-x-3">
        <span className="text-body text-ink @xl:text-title">{title}</span>
        {totals ? (
          <span className="text-small whitespace-nowrap text-ink-light">
            {formatSeconds(totals.ms)}
            {totals.tokens !== null ? ` · ${formatTokens(totals.tokens)} token` : ""}
          </span>
        ) : null}
        {thinking ? (
          <motion.span
            className="text-small text-stone"
            animate={{ opacity: [0.3, 1, 0.3] }}
            transition={{ duration: 1.6, repeat: Infinity }}
          >
            思考中……
          </motion.span>
        ) : null}
      </div>
      {note ? <div className="mt-0.5 truncate text-tiny text-stone">{note}</div> : null}
    </div>
  )
}

function StageRowView({
  row,
  requestId,
  reference,
}: {
  row: StageRow
  requestId: string
  reference: Reference | null
}) {
  const fastMs = stageFastMs(row)
  return (
    <div className={`${GRID} border-t border-line py-4`}>
      <div>
        <div className="text-body text-ink">{row.label}</div>
        <div className="mt-0.5 text-tiny text-stone">
          {row.fastSteps} 步 对 {row.slowSteps} 步
        </div>
      </div>
      <div className={FAST_COL}>
        <AnimatePresence initial={false}>
          {row.fast.map((item, index) => (
            <motion.div
              key={`${requestId}-${row.stage}-${item.kind}-${index}`}
              initial={{ opacity: 0, x: -8 }}
              animate={{ opacity: 1, x: 0 }}
              transition={FAST_IN}
              className="mb-1.5"
            >
              <FastItemView item={item} />
            </motion.div>
          ))}
        </AnimatePresence>
        {fastMs !== null ? <div className="mt-1 text-tiny text-stone">{formatSeconds(fastMs)}</div> : null}
        {row.fast.length === 0 ? <div className="text-small text-pale">—</div> : null}
      </div>
      <div className={SLOW_COL}>
        <AnimatePresence initial={false}>
          {row.slow.map((round) => (
            <motion.div
              key={`${reference?.request.id}-${round.step}`}
              initial={{ opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              transition={SLOW_IN}
              className="mb-3"
            >
              <SlowRoundView round={round} request={reference?.request ?? null} />
            </motion.div>
          ))}
        </AnimatePresence>
        {row.slow.length === 0 ? <div className="text-small text-pale">—</div> : null}
      </div>
    </div>
  )
}

function stageFastMs(row: StageRow): number | null {
  for (const item of row.fast) {
    if (item.kind === "match" || item.kind === "verify") return item.decision.latencyMs
    if (item.kind === "script" && item.script.latencyMs !== null) return item.script.latencyMs
    if (item.kind === "known_schema") return 0
  }
  return null
}

function decisionInfo(decision: DecisionView): string {
  const probs = Object.entries(decision.probs)
    .map(([label, p]) => `  ${label}: ${Math.round(p * 100)}%`)
    .join("\n")
  return [
    `${decision.decisionId}（${decision.mode}）${decision.degraded ? "· 降级后端" : ""}`,
    `阈值 ${Math.round(decision.threshold * 100)}% · ${decision.passed ? "通过" : "未通过"}`,
    `${decision.modelVersion} · ${decision.latencyMs} ms`,
    decision.question,
    probs,
  ].join("\n")
}

function FastItemView({ item }: { item: FastItem }) {
  switch (item.kind) {
    case "no_skill":
      return <div className="text-small text-stone">没有可用的经验（技能库为空或快通道关闭），直接交给从头想一遍</div>
    case "match": {
      const d = item.decision
      const label = d.picked === NO_MATCH || !d.picked ? "没有合适的技能" : `认出是「${d.picked}」`
      return (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="text-body text-ink">{label}</span>
          <Confidence prob={d.prob} threshold={d.threshold} info={decisionInfo(d)} />
        </div>
      )
    }
    case "precondition": {
      const d = item.decision
      return (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="text-small text-warm">
            <span className={d.passed ? "text-brand" : "text-ink"}>{d.passed ? "✓" : "✕"}</span>{" "}
            {d.question}
          </span>
          <Confidence prob={d.prob} threshold={d.threshold} info={decisionInfo(d)} />
        </div>
      )
    }
    case "known_schema":
      return <div className="text-small text-stone">不用摸，技能里记着表结构</div>
    case "clarification":
      return <ClarificationBubble clarification={item.clarification} settled={item.settled} />
    case "params":
      return (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5">
          {item.params.map((param) => (
            <span key={param.name} className="inline-flex items-center gap-1.5 text-small whitespace-nowrap text-warm">
              {param.name}
              <span className="text-ink">{formatValue(param.value)}</span>
              <SourceTag param={param} />
            </span>
          ))}
        </div>
      )
    case "script": {
      const s = item.script
      return (
        <div className="font-mono text-tiny break-all text-olive">
          技能脚本 {s.skill} v{s.version}
          {s.status === "running" ? (
            <motion.span
              className="ml-2"
              animate={{ opacity: [0.3, 1, 0.3] }}
              transition={{ duration: 1, repeat: Infinity }}
            >
              执行中……
            </motion.span>
          ) : s.toolCalls !== null ? (
            <span> · {s.toolCalls} 次工具调用</span>
          ) : null}
          {s.error ? (
            <div className="mt-0.5 text-warm">
              ✕ 出错（{s.error.kind}）：{truncate(s.error.message, 120)}
            </div>
          ) : null}
        </div>
      )
    }
    case "summary":
      return <div className="text-small text-warm">{truncate(item.text, 160)}</div>
    case "effects":
      return <EffectsList effects={item.effects} />
    case "verify":
      return (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="text-body text-ink">结果完整满足请求吗？</span>
          <Confidence prob={item.decision.prob} threshold={item.decision.threshold} info={decisionInfo(item.decision)} />
        </div>
      )
    case "fallback":
      return (
        <div className="mt-1 rounded-sm bg-tint px-2.5 py-1.5">
          <div className="text-small text-brand">
            交给从头想一遍：{FALLBACK_LABELS[item.reason]}
          </div>
          <div className="mt-0.5 text-tiny text-stone">{truncate(item.detail, 160)}</div>
        </div>
      )
  }
}

const EFFECTS_STATUS: Record<EffectsView["status"], string> = {
  staged: "打算做的事，等核对通过后执行",
  committed: "核对通过，已执行",
  discarded: "已丢弃，没有执行",
}

const DISCARD_REASONS: Record<NonNullable<EffectsView["reason"]>, string> = {
  exec_error: "脚本出错",
  verify_failed: "结果没通过核对",
}

/** 暂存清单："打算做什么"的列表，以及提交 / 丢弃的结局。 */
function EffectsList({ effects }: { effects: EffectsView }) {
  const discarded = effects.status === "discarded"
  const mark = effects.status === "committed" ? (effects.ok === false ? "✕" : "✓") : discarded ? "✕" : "·"
  return (
    <div className="mt-1 rounded-sm border border-line px-2.5 py-1.5">
      <div className={`text-small ${discarded ? "text-stone" : "text-brand"}`}>
        {EFFECTS_STATUS[effects.status]}
        {effects.reason ? `（${DISCARD_REASONS[effects.reason]}）` : ""}
        {effects.ok === false ? "（有操作执行失败）" : ""}
      </div>
      <ul className="mt-0.5">
        {effects.items.map((effect, index) => (
          <li key={index} className={`text-tiny ${discarded ? "text-pale line-through" : "text-warm"}`}>
            <span className="mr-1.5">{mark}</span>
            {truncate(effect.summary, 120)}
          </li>
        ))}
      </ul>
    </div>
  )
}

/** 反问气泡：问题，下面是回答（多余反问单独标出）。 */
function ClarificationBubble({
  clarification,
  settled,
}: {
  clarification: ClarificationView
  settled: boolean
}) {
  return (
    <div className="mt-1 rounded-sm bg-tint px-2.5 py-1.5">
      <div className="text-small text-brand">反问：{truncate(clarification.question, 120)}</div>
      <div className="mt-0.5 text-tiny text-warm">
        {clarification.answer !== null ? (
          <>
            回答：<span className="text-ink">{truncate(clarification.answer, 80)}</span>
            {clarification.superfluous ? <span className="ml-2 text-stone">多余反问</span> : null}
          </>
        ) : (
          <span className="text-stone">{settled ? "没有拿到回答" : "等待回答……"}</span>
        )}
      </div>
    </div>
  )
}

function SlowRoundView({ round, request }: { round: SlowRound; request: RequestView | null }) {
  if (round.answer !== null) {
    return (
      <div>
        <div className="text-small text-warm">
          <span className="text-stone">第 {round.step} 轮</span> 整理回答
        </div>
        <div className="mt-0.5 text-tiny text-olive">{truncate(round.answer, 140)}</div>
      </div>
    )
  }
  return (
    <div>
      <div className="text-small text-warm">
        <span className="text-stone">第 {round.step} 轮</span>
        {round.thought ? ` ${truncate(round.thought, 80)}` : ""}
      </div>
      {round.calls.map((call, index) => {
        const clarification =
          call.name === "ask_user" && request ? slowClarification(request, call.args.question) : null
        if (clarification) {
          return <ClarificationBubble key={index} clarification={clarification} settled={call.ok !== null} />
        }
        const pruned = request ? prunedFor(request, round, index) : null
        return (
        <div key={index} className="mt-0.5">
          <div className="truncate font-mono text-tiny text-olive">
            {call.name}({formatArgs(call.args)})
          </div>
          {call.ok === false ? (
            <div className="text-tiny text-warm">✕ 报错：{truncate(call.error ?? "", 100)}</div>
          ) : null}
          {pruned ? <div className="text-tiny text-brand">{prunedLabel(pruned)}</div> : null}
        </div>
        )
      })}
    </div>
  )
}

/** 这一轮第 `index` 个工具调用对应的入口裁剪记录（同一轮里同名工具按出现顺序对应）。 */
function prunedFor(request: RequestView, round: SlowRound, index: number) {
  const name = round.calls[index].name
  const nth = round.calls.slice(0, index).filter((call) => call.name === name).length
  return request.pruning.filter((p) => p.step === round.step && p.tool === name)[nth] ?? null
}

function formatValue(value: unknown): string {
  return typeof value === "string" ? value : JSON.stringify(value)
}

function formatArgs(args: Record<string, unknown>): string {
  const values = Object.values(args)
  if (values.length === 0) return ""
  const text = values.length === 1 ? JSON.stringify(values[0]) : JSON.stringify(args)
  return truncate(text, 90)
}

function truncate(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max)}…` : text
}
