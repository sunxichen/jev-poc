import { motion, useReducedMotion } from "framer-motion"
import { Cog, Scale, Sparkles, User } from "lucide-react"
import { useLayoutEffect, useRef, useState, type ReactNode } from "react"

import {
  BRAINS,
  EDGES,
  NODES,
  SAMPLE_SOURCE,
  ZONES,
  decisionsOf,
  thresholdText,
  type Anchor,
  type ArchEdge,
  type ArchNode,
  type Brain,
  type DecisionPoint,
  type Route,
  type StepOutcome,
  visitedUpTo,
} from "@/lib/architecture"
import { cn } from "@/lib/utils"

type Rect = { x: number; y: number; w: number; h: number }

const ZONE_TITLE_BG: Record<string, string> = { fast: "bg-tint", loop: "bg-ivory", forge: "bg-code" }
type Layout = { w: number; h: number; rects: Map<string, Rect> }
type Point = [number, number]

export const BRAIN_STYLES: Record<Brain, { node: string; icon: string; chip: string }> = {
  jev: { node: "border-brand/45 bg-tag", icon: "text-brand", chip: "bg-tag text-brand" },
  code: { node: "border-pale bg-code", icon: "text-olive", chip: "bg-code text-olive" },
  llm: { node: "border-mist bg-sand", icon: "text-warm", chip: "bg-sand text-warm" },
}

export function BrainIcon({ brain, className }: { brain: Brain | null; className?: string }) {
  const Icon = brain === "jev" ? Scale : brain === "llm" ? Sparkles : brain === "code" ? Cog : User
  return (
    <Icon
      aria-hidden
      className={cn("size-3.5 shrink-0", brain ? BRAIN_STYLES[brain].icon : "text-stone", className)}
      strokeWidth={1.75}
    />
  )
}

// ---------------------------------------------------------------- 几何

function anchorPoint(rect: Rect, anchor: Anchor): Point {
  const at = anchor.at ?? 0.5
  switch (anchor.side) {
    case "t":
      return [rect.x + rect.w * at, rect.y]
    case "b":
      return [rect.x + rect.w * at, rect.y + rect.h]
    case "l":
      return [rect.x, rect.y + rect.h * at]
    case "r":
      return [rect.x + rect.w, rect.y + rect.h * at]
  }
}

const horizontal = (anchor: Anchor) => anchor.side === "l" || anchor.side === "r"
/** 两端只差几个像素时拉直，避免折线上出现难看的小台阶。 */
const SNAP = 5

function edgePoints(edge: ArchEdge, layout: Layout): Point[] | null {
  const from = layout.rects.get(edge.from.node)
  const to = layout.rects.get(edge.to.node)
  if (!from || !to) return null
  const a = anchorPoint(from, edge.from)
  let b = anchorPoint(to, edge.to)
  const hA = horizontal(edge.from)
  const hB = horizontal(edge.to)
  if (hA && hB) {
    if (Math.abs(a[1] - b[1]) < SNAP) b = [b[0], a[1]]
    const mx = edge.mid !== undefined ? (edge.mid / 100) * layout.w : (a[0] + b[0]) / 2
    return [a, [mx, a[1]], [mx, b[1]], b]
  }
  if (!hA && !hB) {
    if (Math.abs(a[0] - b[0]) < SNAP) b = [a[0], b[1]]
    const my = edge.mid !== undefined ? (edge.mid / 100) * layout.h : (a[1] + b[1]) / 2
    return [a, [a[0], my], [b[0], my], b]
  }
  return hA ? [a, [b[0], a[1]], b] : [a, [a[0], b[1]], b]
}

/** 折线转成圆角路径。 */
function roundedPath(points: Point[], radius = 7): string {
  const pts = points.filter((p, i) => i === 0 || p[0] !== points[i - 1][0] || p[1] !== points[i - 1][1])
  if (pts.length < 2) return ""
  let d = `M ${pts[0][0]} ${pts[0][1]}`
  for (let i = 1; i < pts.length - 1; i++) {
    const [px, py] = pts[i - 1]
    const [cx, cy] = pts[i]
    const [nx, ny] = pts[i + 1]
    const inLen = Math.hypot(cx - px, cy - py)
    const outLen = Math.hypot(nx - cx, ny - cy)
    const r = Math.min(radius, inLen / 2, outLen / 2)
    if (r <= 0.5) {
      d += ` L ${cx} ${cy}`
      continue
    }
    const sx = cx - ((cx - px) / inLen) * r
    const sy = cy - ((cy - py) / inLen) * r
    const ex = cx + ((nx - cx) / outLen) * r
    const ey = cy + ((ny - cy) / outLen) * r
    d += ` L ${sx} ${sy} Q ${cx} ${cy} ${ex} ${ey}`
  }
  const last = pts[pts.length - 1]
  return `${d} L ${last[0]} ${last[1]}`
}

// ---------------------------------------------------------------- 画布

export function Diagram({ route, step }: { route: Route | null; step: number }) {
  const canvas = useRef<HTMLDivElement>(null)
  const nodeEls = useRef(new Map<string, HTMLElement>())
  const [layout, setLayout] = useState<Layout | null>(null)
  const [hover, setHover] = useState<string | null>(null)
  const [pinned, setPinned] = useState<string | null>(null)
  const closeTimer = useRef<number | null>(null)

  useLayoutEffect(() => {
    const el = canvas.current
    if (!el) return
    const measure = () => {
      const box = el.getBoundingClientRect()
      const rects = new Map<string, Rect>()
      nodeEls.current.forEach((node, id) => {
        // 量节点里看得见的那个框（用户节点的胶囊比按钮窄）
        const r = (node.firstElementChild ?? node).getBoundingClientRect()
        rects.set(id, { x: r.left - box.left, y: r.top - box.top, w: r.width, h: r.height })
      })
      for (const zone of ZONES) {
        rects.set(zone.id, {
          x: (zone.x0 / 100) * box.width,
          y: (zone.y0 / 100) * box.height,
          w: ((zone.x1 - zone.x0) / 100) * box.width,
          h: ((zone.y1 - zone.y0) / 100) * box.height,
        })
      }
      setLayout({ w: box.width, h: box.height, rects })
    }
    measure()
    if (typeof ResizeObserver === "undefined") return
    const observer = new ResizeObserver(measure)
    observer.observe(el)
    nodeEls.current.forEach((node) => observer.observe(node))
    void document.fonts?.ready.then(measure)
    return () => observer.disconnect()
  }, [])

  const visited = route ? visitedUpTo(route, step) : null
  const current = route?.steps[step] ?? null
  const currentEdges = new Set(current?.via ?? [])
  const outcomes = route ? latestOutcomes(route, step) : new Map<string, StepOutcome>()

  const open = (id: string) => {
    if (closeTimer.current !== null) window.clearTimeout(closeTimer.current)
    closeTimer.current = null
    setHover(id)
  }
  const close = () => {
    if (closeTimer.current !== null) window.clearTimeout(closeTimer.current)
    closeTimer.current = window.setTimeout(() => setHover(null), 140)
  }
  const shown = pinned ?? hover
  const shownNode = shown ? NODES.find((n) => n.id === shown) : undefined

  return (
    <div
      ref={canvas}
      className="@container relative aspect-[17/10] min-h-[26rem] w-full shrink-0 select-none"
      onClick={() => setPinned(null)}
    >
      {ZONES.map((zone) => (
        <div
          key={zone.id}
          className={cn(
            "absolute rounded-lg border",
            zone.id === "fast" && "border-brand/15 bg-tint/70",
            zone.id === "loop" && "border-dashed border-mist bg-ivory",
            zone.id === "forge" && "border-line bg-code/60",
          )}
          style={{
            left: `${zone.x0}%`,
            top: `${zone.y0}%`,
            width: `${zone.x1 - zone.x0}%`,
            height: `${zone.y1 - zone.y0}%`,
          }}
        >
          {zone.noteAt === "bottom" ? (
            <span className="absolute bottom-0.5 left-2.5 text-tiny whitespace-nowrap text-stone">{zone.note}</span>
          ) : null}
        </div>
      ))}

      {layout ? (
        <svg className="pointer-events-none absolute inset-0 overflow-visible" width={layout.w} height={layout.h} aria-hidden>
          <defs>
            <Marker id="arch-arrow" className="fill-silver" />
            <Marker id="arch-arrow-fallback" className="fill-stone" />
            <Marker id="arch-arrow-active" className="fill-brand" />
          </defs>
          {EDGES.map((edge) => (
            <EdgeView
              key={edge.id}
              edge={edge}
              layout={layout}
              dim={visited !== null && !visited.edges.has(edge.id)}
              visited={visited?.edges.has(edge.id) ?? false}
              current={currentEdges.has(edge.id)}
              order={current?.via?.indexOf(edge.id) ?? 0}
              stepKey={`${route?.id}-${step}`}
            />
          ))}
        </svg>
      ) : null}

      {/* 区域标题画在连线上面并带底色：穿过区域上沿的连线从标题后面走，不会划过文字 */}
      {ZONES.map((zone) => (
        <div
          key={zone.id}
          className="pointer-events-none absolute flex items-baseline gap-1 px-1.5 pt-0.5 whitespace-nowrap"
          style={{ left: `${zone.x0}%`, top: `${zone.y0}%`, maxWidth: `${zone.x1 - zone.x0}%` }}
        >
          <span
            className={cn(
              "rounded-sm px-1 text-label tracking-[0.12em]",
              ZONE_TITLE_BG[zone.id],
              zone.id === "fast" ? "text-brand" : "text-olive",
            )}
          >
            {zone.label}
          </span>
          {zone.noteAt === "inline" ? (
            <span className={cn("truncate rounded-sm px-1 text-tiny text-stone", ZONE_TITLE_BG[zone.id])}>{zone.note}</span>
          ) : null}
        </div>
      ))}

      {EDGES.filter((edge) => edge.label && (!edge.hidden || visited?.edges.has(edge.id))).map((edge) => (
        <span
          key={edge.id}
          className={cn(
            "pointer-events-none absolute -translate-x-1/2 -translate-y-1/2 rounded-sm px-1 text-tiny whitespace-nowrap transition-opacity",
            visited?.edges.has(edge.id) ? "text-brand" : "text-stone",
            visited && !visited.edges.has(edge.id) && "opacity-40",
          )}
          style={{ left: `${edge.label!.x}%`, top: `${edge.label!.y}%` }}
        >
          {edge.label!.text}
        </span>
      ))}

      {NODES.map((node) => (
        <NodeView
          key={node.id}
          node={node}
          ref={(el) => {
            if (el) nodeEls.current.set(node.id, el)
            else nodeEls.current.delete(node.id)
          }}
          state={
            !visited ? "idle" : current?.node === node.id ? "current" : visited.nodes.has(node.id) ? "visited" : "dim"
          }
          outcome={outcomes.get(node.id) ?? null}
          stepKey={`${route?.id}-${step}`}
          onEnter={() => open(node.id)}
          onLeave={close}
          onToggle={() => setPinned((id) => (id === node.id ? null : node.id))}
        />
      ))}

      {shownNode && layout?.rects.get(shownNode.id) ? (
        <NodePopover
          node={shownNode}
          rect={layout.rects.get(shownNode.id)!}
          layout={layout}
          pinned={pinned === shownNode.id}
          onEnter={() => open(shownNode.id)}
          onLeave={close}
        />
      ) : null}
    </div>
  )
}

function Marker({ id, className }: { id: string; className: string }) {
  return (
    <marker id={id} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
      <path d="M 0 1 L 9 5 L 0 9 z" className={className} />
    </marker>
  )
}

/** 每个节点在走到当前步为止最近一次的判别结果。 */
function latestOutcomes(route: Route, step: number): Map<string, StepOutcome> {
  const map = new Map<string, StepOutcome>()
  route.steps.slice(0, step + 1).forEach((s) => {
    if (s.outcome) map.set(s.node, s.outcome)
  })
  return map
}

// ---------------------------------------------------------------- 连线

function EdgeView({
  edge,
  layout,
  dim,
  visited,
  current,
  order,
  stepKey,
}: {
  edge: ArchEdge
  layout: Layout
  dim: boolean
  visited: boolean
  current: boolean
  order: number
  stepKey: string
}) {
  const reduce = useReducedMotion()
  if (edge.hidden && !visited) return null
  const points = edgePoints(edge, layout)
  if (!points) return null
  const d = roundedPath(points)
  const dashed = edge.kind === "fallback" || edge.kind === "repair"
  const baseMarker = edge.kind === "fallback" ? "url(#arch-arrow-fallback)" : "url(#arch-arrow)"
  const delay = Math.max(0, order) * 0.35
  return (
    <g className="transition-opacity duration-300" opacity={dim ? 0.3 : 1}>
      <path
        d={d}
        fill="none"
        strokeWidth={1.25}
        strokeDasharray={dashed ? "4 4" : undefined}
        className={edge.kind === "fallback" ? "stroke-stone" : "stroke-silver"}
        markerEnd={visited ? undefined : baseMarker}
        markerStart={edge.both && !visited ? baseMarker : undefined}
      />
      {visited ? (
        <motion.path
          key={current ? stepKey : "done"}
          d={d}
          fill="none"
          strokeWidth={2.25}
          strokeLinecap="round"
          strokeDasharray={dashed ? "5 4" : undefined}
          className="stroke-brand"
          markerEnd="url(#arch-arrow-active)"
          markerStart={edge.both ? "url(#arch-arrow-active)" : undefined}
          initial={current && !dashed ? { pathLength: 0 } : false}
          animate={{ pathLength: 1 }}
          transition={{ duration: 0.6, delay, ease: "easeInOut" }}
        />
      ) : null}
      {current && !reduce ? (
        <circle key={stepKey} r={4} className="fill-brand" opacity={0}>
          <animate attributeName="opacity" values="0;1;1;0" dur="0.9s" begin={`${delay}s`} fill="freeze" />
          <animateMotion dur="0.9s" begin={`${delay}s`} fill="freeze" path={d} />
        </circle>
      ) : null}
    </g>
  )
}

// ---------------------------------------------------------------- 节点

type NodeState = "idle" | "current" | "visited" | "dim"

// 节点字号随画布宽度（容器查询单位 cqw）伸缩，窄屏不挤、宽屏不显得空
const LABEL_SIZE = "text-[clamp(0.6875rem,1.15cqw,0.9rem)]"
const SUB_SIZE = "text-[clamp(0.625rem,0.98cqw,0.8rem)]"

function NodeView({
  node,
  ref,
  state,
  outcome,
  stepKey,
  onEnter,
  onLeave,
  onToggle,
}: {
  node: ArchNode
  ref: (el: HTMLButtonElement | null) => void
  state: NodeState
  outcome: StepOutcome | null
  stepKey: string
  onEnter: () => void
  onLeave: () => void
  onToggle: () => void
}) {
  const decisions = decisionsOf(node)
  const thresholds = decisions.map((d) => `${Math.round(d.threshold * 100)}%`).join("·")
  const user = node.kind === "user"
  const chip = node.kind === "chip"
  const below = node.y < 70
  return (
    <button
      type="button"
      ref={ref}
      title={user ? node.sub : undefined}
      className="absolute -translate-x-1/2 -translate-y-1/2 rounded-md text-left outline-none focus-visible:ring-2 focus-visible:ring-ring"
      style={{ left: `${node.x}%`, top: `${node.y}%`, width: user ? "max-content" : `${node.w}%` }}
      onMouseEnter={onEnter}
      onMouseLeave={onLeave}
      onFocus={onEnter}
      onBlur={onLeave}
      onClick={(event) => {
        event.stopPropagation()
        onToggle()
      }}
      aria-label={`${node.label}：${node.sub}`}
    >
      <motion.div
        key={state === "current" ? stepKey : "still"}
        initial={state === "current" ? { scale: 0.94 } : false}
        animate={{ scale: 1 }}
        transition={{ type: "spring", stiffness: 380, damping: 16 }}
        className={cn(
          "relative border transition-[opacity,box-shadow] duration-300",
          user
            ? "mx-auto flex w-fit max-w-full items-center gap-1 rounded-full border-dashed border-mist bg-ivory px-2.5 py-1"
            : "rounded-md px-1.5 pt-2 pb-1.5",
          node.brain && BRAIN_STYLES[node.brain].node,
          state === "dim" && "opacity-35",
          state === "visited" && "border-brand/70",
          state === "current" && "border-brand shadow-[0_0_0_3px_rgba(27,54,93,0.18),0_6px_18px_rgba(20,20,19,0.12)]",
          "hover:shadow-[0_2px_10px_rgba(20,20,19,0.10)]",
        )}
      >
        {user ? (
          <>
            <BrainIcon brain={null} />
            <span className={cn(LABEL_SIZE, "whitespace-nowrap text-ink")}>{node.label}</span>
          </>
        ) : (
          <>
            <span
              className={cn(
                "absolute -top-2 left-1 inline-flex items-center gap-0.5 rounded-sm border bg-ivory px-1 leading-4",
                node.brain === "jev" ? "border-brand/30" : "border-pale",
              )}
            >
              <BrainIcon brain={node.brain} className="size-3" />
              {chip ? null : (
                <span
                  className={cn(
                    "text-[0.625rem]",
                    node.brain ? BRAIN_STYLES[node.brain].icon : "text-stone",
                    // 窄画布上节点只有 6rem 左右，判别点的文字标签会和右上角的阈值撞在一起，只留图标
                    thresholds && "hidden @[60rem]:inline",
                  )}
                >
                  {node.brain ? BRAINS[node.brain].short : ""}
                </span>
              )}
            </span>
            {thresholds ? (
              <span className="absolute -top-2 right-1 rounded-sm border border-brand/30 bg-ivory px-1 font-mono text-[0.625rem] leading-4 text-brand">
                ≥{thresholds}
              </span>
            ) : null}
            <div className={cn(chip ? SUB_SIZE : LABEL_SIZE, "leading-tight text-ink")}>{node.label}</div>
            <div className={cn(chip ? "text-[0.625rem]" : SUB_SIZE, "mt-0.5 leading-snug text-stone")}>{node.sub}</div>
          </>
        )}
      </motion.div>
      {outcome ? (
        <motion.span
          key={`${outcome.decision}-${outcome.label}`}
          initial={{ opacity: 0, y: below ? -4 : 4 }}
          animate={{ opacity: 1, y: 0 }}
          className={cn(
            "absolute left-1/2 z-10 -translate-x-1/2 rounded-full border px-1.5 text-tiny leading-5 whitespace-nowrap shadow-sm",
            below ? "top-full mt-1" : "bottom-full mb-1",
            outcome.tone === "pass" ? "border-brand/40 bg-ivory text-brand" : "border-ink bg-ink text-ivory",
          )}
        >
          {outcome.tone === "pass" ? "✓" : "✕"} {outcome.decision} {outcome.label}
        </motion.span>
      ) : null}
    </button>
  )
}

// ---------------------------------------------------------------- 详情

const POPOVER_MAX = 420

function NodePopover({
  node,
  rect,
  layout,
  pinned,
  onEnter,
  onLeave,
}: {
  node: ArchNode
  rect: Rect
  layout: Layout
  pinned: boolean
  onEnter: () => void
  onLeave: () => void
}) {
  const width = Math.min(POPOVER_MAX, layout.w - 16)
  const left = Math.min(Math.max(8, rect.x + rect.w / 2 - width / 2), layout.w - width - 8)
  const below = rect.y + rect.h / 2 < layout.h * 0.55
  const gap = 10
  const style = below
    ? { left, width, top: rect.y + rect.h + gap, maxHeight: Math.max(160, layout.h - rect.y - rect.h - gap + 40) }
    : { left, width, bottom: layout.h - rect.y + gap, maxHeight: Math.max(160, rect.y - gap + 40) }
  const decisions = decisionsOf(node)
  return (
    <motion.div
      initial={{ opacity: 0, y: below ? -4 : 4 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.15 }}
      className="absolute z-40 overflow-y-auto rounded-md border border-line bg-ivory p-3 text-tiny leading-relaxed text-warm shadow-[0_8px_28px_rgba(20,20,19,0.14)]"
      style={style}
      onMouseEnter={onEnter}
      onMouseLeave={onLeave}
      onClick={(event) => event.stopPropagation()}
      role="dialog"
      aria-label={`${node.label} 详情`}
    >
      <div className="flex items-center gap-2">
        <BrainIcon brain={node.brain} />
        <span className="text-body text-ink">{node.label}</span>
        {node.brain ? (
          <span className={cn("rounded-sm px-1.5 py-px text-tiny", BRAIN_STYLES[node.brain].chip)}>
            {BRAINS[node.brain].short}
          </span>
        ) : (
          <span className="rounded-sm bg-paper px-1.5 py-px text-tiny text-stone">用户</span>
        )}
        <span className="ml-auto text-[0.625rem] text-silver">{pinned ? "已固定 · 点空白处关闭" : "点击可固定"}</span>
      </div>
      <div className="mt-0.5 text-stone">{node.sub}</div>
      <ul className="mt-1.5 list-disc space-y-0.5 pl-4">
        {node.detail.map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
      {decisions.map((d) => (
        <DecisionDetail key={d.id} decision={d} />
      ))}
      {decisions.length ? <div className="mt-2 text-[0.625rem] leading-snug text-silver">{SAMPLE_SOURCE}</div> : null}
    </motion.div>
  )
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[3.5rem_minmax(0,1fr)] gap-x-2">
      <span className="text-stone">{label}</span>
      <div className="min-w-0">{children}</div>
    </div>
  )
}

export function DecisionDetail({ decision: d }: { decision: DecisionPoint }) {
  return (
    <div className="mt-2.5 space-y-1 border-t border-line pt-2">
      <div className="flex flex-wrap items-baseline gap-x-2">
        <span className="font-mono text-small text-brand">{d.id}</span>
        <span className="text-small text-ink">{d.title}</span>
        <span className="font-mono text-[0.625rem] text-stone">{d.name}</span>
        <span className="ml-auto rounded-sm bg-tag px-1.5 text-[0.625rem] text-brand">{d.primitive}</span>
      </div>
      <Row label="位置">{d.where}</Row>
      <Row label="问题">
        <div className="font-mono text-[0.6875rem] leading-snug text-olive">{d.question.en}</div>
        <div className="text-ink">{d.question.zh}</div>
      </Row>
      {d.options ? <Row label="选项">{d.options}</Row> : null}
      <Row label="输入">{d.inputs.join("；")}</Row>
      {d.ignores.length ? <Row label="故意不看">{d.ignores.join("；")}</Row> : null}
      <Row label="阈值">
        <span className="text-brand">{thresholdText(d)}</span>
        {d.calibration ? <span className="block text-stone">{d.calibration}</span> : null}
      </Row>
      <Row label="不通过">{d.onFail}</Row>
      <Row label="实例">
        {d.samples.map((s) => (
          <div key={s.case}>
            {s.case}：<span className="text-ink">{s.result}</span>
          </div>
        ))}
      </Row>
    </div>
  )
}
