import { AnimatePresence, motion } from "framer-motion"
import { ChevronLeft, ChevronRight, Pause, Play, RotateCcw, X } from "lucide-react"
import { useEffect, useRef, useState } from "react"

import { BrainIcon, BRAIN_STYLES, Diagram } from "@/components/architecture/Diagram"
import { useViewportFitsRem } from "@/hooks/useViewportFitsRem"
import { ConfidenceBar, SectionTitle } from "@/components/demo/primitives"
import {
  BRAINS,
  DECISIONS,
  REPORT,
  ROUTES,
  SUMMARY,
  type Brain,
  type CostRow,
  type Route,
} from "@/lib/architecture"
import { cn } from "@/lib/utils"

/** 自动播放时每一步停留的时间。 */
const STEP_MS = 2600

/** 右栏取最小宽度时，图至少还要 50rem 节点才不挤；不够就把右栏放到图下面，图上方显示当前一步的解说。 */
const SIDE_BY_SIDE_REM = 68

export function ArchitectureView() {
  const [routeId, setRouteId] = useState<string | null>(null)
  const [step, setStep] = useState(0)
  const [playing, setPlaying] = useState(false)
  const route = ROUTES.find((r) => r.id === routeId) ?? null
  const last = route ? route.steps.length - 1 : 0
  const wide = useViewportFitsRem(SIDE_BY_SIDE_REM)
  const current = route?.steps[step] ?? null

  useEffect(() => {
    if (!playing || !route) return
    if (step >= last) {
      setPlaying(false)
      return
    }
    const timer = window.setTimeout(() => setStep((s) => Math.min(s + 1, last)), STEP_MS)
    return () => window.clearTimeout(timer)
  }, [playing, route, step, last])

  const select = (id: string) => {
    setRouteId(id)
    setStep(0)
    setPlaying(true)
  }
  const go = (next: number) => {
    setPlaying(false)
    setStep(Math.max(0, Math.min(last, next)))
  }

  return (
    <div className={cn("flex min-h-0 flex-1", !wide && "flex-col overflow-y-auto")}>
      <section className={cn("flex min-w-0 flex-col gap-3 px-5 pt-3 pb-4", wide && "flex-1 overflow-y-auto")}>
        <header className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
          <h1 className="text-title text-ink">HabitAgent Harness：慢思考沉淀为快直觉</h1>
          <Legend />
        </header>

        <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
          <span className="text-small text-stone">按演示回合走一遍</span>
          {ROUTES.map((r) => (
            <button
              key={r.id}
              type="button"
              onClick={() => select(r.id)}
              aria-pressed={r.id === routeId}
              className={cn(
                "rounded-sm border px-2 py-0.5 text-small transition-colors",
                r.id === routeId ? "border-brand bg-brand text-ivory" : "border-line bg-ivory text-warm hover:bg-sand",
              )}
            >
              <span className={cn("mr-1 text-tiny", r.id === routeId ? "text-tag" : "text-stone")}>{r.round}</span>
              {r.title}
            </button>
          ))}
          {route ? (
            <span className="ml-auto inline-flex items-center gap-1">
              <IconButton label="上一步" onClick={() => go(step - 1)} disabled={step === 0}>
                <ChevronLeft className="size-4" />
              </IconButton>
              {playing ? (
                <IconButton label="暂停" onClick={() => setPlaying(false)}>
                  <Pause className="size-4" />
                </IconButton>
              ) : step >= last ? (
                <IconButton label="重播" onClick={() => select(route.id)}>
                  <RotateCcw className="size-4" />
                </IconButton>
              ) : (
                <IconButton label="播放" onClick={() => setPlaying(true)}>
                  <Play className="size-4" />
                </IconButton>
              )}
              <IconButton label="下一步" onClick={() => go(step + 1)} disabled={step >= last}>
                <ChevronRight className="size-4" />
              </IconButton>
              <span className="w-14 text-center text-tiny text-stone">
                {step + 1} / {route.steps.length}
              </span>
              <IconButton
                label="清除路线"
                onClick={() => {
                  setRouteId(null)
                  setPlaying(false)
                }}
              >
                <X className="size-4" />
              </IconButton>
            </span>
          ) : (
            <span className="ml-auto text-tiny text-stone">悬停或点开节点看细节</span>
          )}
        </div>

        {!wide && route && current ? (
          <div className="flex gap-2 rounded-md bg-tint px-3 py-2 text-small leading-relaxed text-warm">
            <span className="mt-0.5 inline-flex size-4 shrink-0 items-center justify-center rounded-full bg-brand text-[0.625rem] text-ivory">
              {step + 1}
            </span>
            <span className="min-w-0">
              {current.text}
              {current.outcome ? (
                <span className={cn("ml-2 text-tiny", current.outcome.tone === "pass" ? "text-brand" : "text-ink")}>
                  {current.outcome.tone === "pass" ? "✓" : "✕"} {current.outcome.decision} {current.outcome.label}
                </span>
              ) : null}
            </span>
          </div>
        ) : null}

        <Diagram route={route} step={step} />
      </section>

      <aside
        className={cn(
          "px-4 py-3",
          wide ? "w-[clamp(15rem,23vw,25rem)] shrink-0 overflow-y-auto border-l border-line" : "border-t border-line px-5",
        )}
      >
        <AnimatePresence mode="wait">
          <motion.div
            key={route?.id ?? "intro"}
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, transition: { duration: 0.1 } }}
            transition={{ duration: 0.25 }}
          >
            {route ? <Narration route={route} step={step} onStep={go} follow={wide} /> : <Intro />}
          </motion.div>
        </AnimatePresence>
        <Summary />
      </aside>
    </div>
  )
}

function IconButton({
  label,
  onClick,
  disabled = false,
  children,
}: {
  label: string
  onClick: () => void
  disabled?: boolean
  children: React.ReactNode
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-label={label}
      title={label}
      className="rounded-sm p-1 text-warm hover:bg-sand disabled:text-pale disabled:hover:bg-transparent"
    >
      {children}
    </button>
  )
}

function Legend() {
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-tiny text-warm">
      {(Object.keys(BRAINS) as Brain[]).map((brain) => (
        <span key={brain} className={cn("inline-flex items-center gap-1 rounded-sm px-1.5 py-0.5", BRAIN_STYLES[brain].chip)}>
          <BrainIcon brain={brain} />
          {BRAINS[brain].label}
        </span>
      ))}
      <span className="inline-flex items-center gap-1 text-stone">
        <LineSample /> 主流程
      </span>
      <span className="inline-flex items-center gap-1 text-stone">
        <LineSample dashed /> 回退
      </span>
    </div>
  )
}

function LineSample({ dashed = false }: { dashed?: boolean }) {
  return (
    <svg width="22" height="6" aria-hidden>
      <line
        x1="1"
        y1="3"
        x2="21"
        y2="3"
        strokeWidth="1.5"
        strokeDasharray={dashed ? "3 3" : undefined}
        className={dashed ? "stroke-stone" : "stroke-silver"}
      />
    </svg>
  )
}

function Intro() {
  return (
    <div className="space-y-3">
      <SectionTitle>我们做了什么</SectionTitle>
      <p className="text-small leading-relaxed text-ink">
        在原有 Agent Loop 外面加一层用 Jev 判别的快通道和技能工坊：做过的事沉淀成技能，下次同类请求凭经验直接办。
      </p>
      <SectionTitle>怎么读这张图</SectionTitle>
      <p className="text-small leading-relaxed text-warm">
        请求从左上角进来，先过<span className="text-brand">快通道</span>：Jev 判断有没有现成的技能、能不能用；
        任何一关没把握，就沿虚线<span className="text-ink">回退</span>到中间原有的 Agent Loop 从头想。
        慢通道成功的轨迹交给底部的<span className="text-ink">技能工坊</span>学成技能，技能库再成为下一次快通道的选项。
      </p>
      <div className="space-y-2">
        {(Object.keys(BRAINS) as Brain[]).map((brain) => (
          <div key={brain} className="flex gap-2">
            <span className={cn("mt-0.5 inline-flex h-5 shrink-0 items-center gap-1 rounded-sm px-1.5 text-tiny", BRAIN_STYLES[brain].chip)}>
              <BrainIcon brain={brain} />
              {BRAINS[brain].short}
            </span>
            <span className="text-tiny leading-relaxed text-warm">{BRAINS[brain].text}</span>
          </div>
        ))}
      </div>
      <p className="text-tiny text-stone">
        节点右上角是 Jev 判别点的阈值（decisions.yaml 当前校准值）。选上方一个回合，看一条请求怎么走。
      </p>
    </div>
  )
}

/** `follow`：解说在右栏时跟着当前一步滚动；放在图下面时不滚，否则整页会被拽离图。 */
function Narration({
  route,
  step,
  onStep,
  follow,
}: {
  route: Route
  step: number
  onStep: (index: number) => void
  follow: boolean
}) {
  const list = useRef<HTMLOListElement>(null)
  useEffect(() => {
    if (!follow) return
    const item = list.current?.children[step] as HTMLElement | undefined
    item?.scrollIntoView?.({ block: "nearest", behavior: "smooth" })
  }, [step, follow])
  return (
    <div className="space-y-3">
      <div>
        <SectionTitle>
          回合 {route.round} · {route.title}
        </SectionTitle>
        <div className="mt-1 text-small text-warm">{route.goal}</div>
        <div className="mt-1.5 rounded-sm bg-code px-2 py-1 text-small text-ink">「{route.request}」</div>
      </div>
      <CostCard rows={route.cost.rows} note={route.cost.note} />
      <ol ref={list} className="space-y-1">
        {route.steps.map((s, index) => {
          const state = index === step ? "current" : index < step ? "done" : "todo"
          return (
            <li key={index}>
              <button
                type="button"
                onClick={() => onStep(index)}
                className={cn(
                  "flex w-full gap-2 rounded-sm px-1.5 py-1 text-left transition-colors",
                  state === "current" ? "bg-tint" : "hover:bg-sand/60",
                )}
              >
                <span
                  className={cn(
                    "mt-0.5 inline-flex size-4 shrink-0 items-center justify-center rounded-full text-[0.625rem]",
                    state === "todo" ? "border border-pale text-silver" : "bg-brand text-ivory",
                  )}
                >
                  {index + 1}
                </span>
                <span className={cn("min-w-0 text-small leading-relaxed", state === "todo" ? "text-silver" : "text-warm")}>
                  {s.text}
                  {s.outcome && state !== "todo" ? (
                    <span className="mt-0.5 flex flex-wrap items-center gap-2">
                      <span className={cn("text-tiny", s.outcome.tone === "pass" ? "text-brand" : "text-ink")}>
                        {s.outcome.tone === "pass" ? "✓" : "✕"} {s.outcome.decision} {s.outcome.label}
                      </span>
                      {s.outcome.prob !== undefined ? (
                        <ConfidenceBar prob={s.outcome.prob} threshold={DECISIONS[s.outcome.decision].threshold} />
                      ) : null}
                    </span>
                  ) : null}
                </span>
              </button>
            </li>
          )
        })}
      </ol>
    </div>
  )
}

const COST_FILL: Record<CostRow["kind"], string> = {
  fast: "bg-brand",
  slow: "bg-stone",
  forge: "bg-mist",
}

function CostCard({ rows, note }: { rows: CostRow[]; note: string }) {
  const maxTokens = Math.max(...rows.map((r) => r.tokens), 1)
  const maxMs = Math.max(...rows.map((r) => r.ms), 1)
  return (
    <div className="rounded-md border border-line bg-ivory p-2.5">
      <div className="mb-1.5 flex items-baseline justify-between">
        <span className="text-label tracking-[0.12em] text-stone">成本对比</span>
        <span className="text-[0.625rem] text-silver">大模型 token · 耗时</span>
      </div>
      <div className="space-y-1.5">
        {rows.map((row) => (
          <div key={row.label}>
            <div className="flex items-baseline justify-between gap-2 text-tiny">
              <span className="min-w-0 leading-snug text-warm">{row.label}</span>
              <span className="shrink-0 font-mono text-ink">
                {row.tokens.toLocaleString("en-US")} · {formatMs(row.ms)}
              </span>
            </div>
            <div className="mt-0.5 grid grid-cols-2 gap-1">
              <Bar ratio={row.tokens / maxTokens} className={COST_FILL[row.kind]} />
              <Bar ratio={row.ms / maxMs} className={cn(COST_FILL[row.kind], "opacity-50")} />
            </div>
          </div>
        ))}
      </div>
      <p className="mt-2 text-tiny leading-relaxed text-warm">{note}</p>
      <p className="mt-1 text-[0.625rem] leading-snug text-silver">数字出处：{REPORT.source}</p>
    </div>
  )
}

function Bar({ ratio, className }: { ratio: number; className: string }) {
  return (
    <span className="relative block h-1.5 overflow-hidden rounded-full bg-sand">
      <motion.span
        className={cn("absolute inset-y-0 left-0 rounded-full", className)}
        initial={{ width: 0 }}
        animate={{ width: `${Math.max(1.5, ratio * 100)}%` }}
        transition={{ duration: 0.5, ease: "easeOut" }}
      />
    </span>
  )
}

function formatMs(ms: number): string {
  return ms >= 60_000 ? `${(ms / 60_000).toFixed(1)} 分钟` : `${(ms / 1000).toFixed(1)} 秒`
}

function Summary() {
  return (
    <div className="mt-5 border-t border-line pt-3">
      <SectionTitle>我们实现了什么</SectionTitle>
      <ol className="mt-2 space-y-2">
        {SUMMARY.map((item, index) => (
          <li key={item.title} className="flex gap-2">
            <span className="mt-0.5 font-mono text-tiny text-brand">{index + 1}</span>
            <span className="min-w-0">
              <span className="block text-small text-ink">{item.title}</span>
              <span className="block text-tiny leading-relaxed text-warm">{item.text}</span>
            </span>
          </li>
        ))}
      </ol>
    </div>
  )
}
