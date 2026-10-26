import { useEffect, useState, type ReactNode } from "react"
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"

import { InfoTip, SectionTitle } from "@/components/demo/primitives"
import type { EvalControls } from "@/hooks/useEval"
import { evalReportUrl, type EvalRunInfo } from "@/lib/api"
import {
  breakEvenExplanation,
  caseColumnExplanation,
  cellExplanation,
  curveExplanation,
  envChangeExplanation,
  evalSetExplanation,
  kindExplanation,
  laneExplanation,
  learnExplanation,
  loadedExplanation,
  metricExplanation,
  runIdExplanation,
  scenarioExplanation,
  statusExplanation,
  summaryColumnExplanation,
  verdictExplanation,
  verdictLabel,
  type Explanation,
} from "@/lib/eval-glossary"
import { LANE_LABELS, type EvalState } from "@/lib/eval-state"
import {
  AXIS_LABELS,
  breakEven,
  breakEvenText,
  caseRows,
  curve,
  formatAxis,
  formatTick,
  statusLine,
  summaryRows,
  type Axis,
  type CaseCell,
  type CaseRow,
} from "@/lib/eval-view"
import { cn } from "@/lib/utils"

// Recharts 把颜色写进 SVG 属性，用不了 CSS 变量；取 kami 色板里的同色值
const FAST_COLOR = "#1b365d"
const BASE_COLOR = "#6b6a64"
const GRID_COLOR = "#e8e6dc"
const TICK_COLOR = "#6b6a64"

const DEFAULT_LIMIT = 6

export function EvalPanel({ controls }: { controls: EvalControls }) {
  const { view, loaded } = controls
  return (
    <main className="min-w-0 flex-1 overflow-y-auto px-6 py-5">
      <div className="mx-auto flex max-w-[78rem] flex-col gap-5">
        <EvalHeader controls={controls} />
        {view.run ? (
          <>
            {view.error ? (
              <div className="rounded-md bg-code px-3 py-2 text-small text-olive">评测中途失败：{view.error}</div>
            ) : null}
            <BreakEvenRow state={view} />
            <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
              <CurveChart state={view} axis="llm_tokens" />
              <CurveChart state={view} axis="ms" />
            </div>
            <div className="grid grid-cols-1 gap-6 xl:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)]">
              <SummaryTable state={view} />
              <CaseList state={view} />
            </div>
          </>
        ) : (
          <div className="rounded-md bg-ivory px-4 py-6 text-small leading-relaxed text-stone">
            {loaded ? "这次运行没有记录。" : "还没有评测在跑。选好评测集和条数后点「启动评测」，或者在「已有运行」里选一次。"}
          </div>
        )}
      </div>
    </main>
  )
}

function EvalHeader({ controls }: { controls: EvalControls }) {
  const { view, loaded, sets, runs, message, pending } = controls
  const [setName, setSetName] = useState<string>("")
  const [limit, setLimit] = useState<string>(String(DEFAULT_LIMIT))
  const running = !loaded && view.status === "running"

  useEffect(() => {
    if (!setName && sets.length > 0) setSetName(sets[0].name)
  }, [sets, setName])

  const chosen = sets.find((s) => s.name === setName)
  const count = Number(limit)
  const validLimit = limit.trim() === "" || (Number.isInteger(count) && count >= 1)
  const canStart = !pending && !running && sets.length > 0 && validLimit

  return (
    <section className="flex flex-col gap-3">
      <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
        <SectionTitle>回合 6 · 后台评测</SectionTitle>
        <span className={cn("inline-flex items-baseline gap-1 text-small", running ? "text-brand" : "text-warm")}>
          {statusLine(view)}
          <Tip explain={statusExplanation(view)} />
        </span>
        {view.run ? (
          <span className="inline-flex items-baseline gap-1 font-mono text-tiny text-silver">
            {view.run.run_id}
            <Tip explain={runIdExplanation(view)} />
          </span>
        ) : null}
        {loaded ? (
          <Tip
            explain={loadedExplanation(view)}
            label={<span className="rounded-sm bg-tag px-1.5 py-px text-tiny text-brand">读回的运行</span>}
          />
        ) : null}
      </div>
      <div className="text-small leading-relaxed text-warm">
        快通道组 <Tip explain={laneExplanation("fast")} align="start" />（先凭经验判断，会学习）和基线组{" "}
        <Tip explain={laneExplanation("baseline")} />（每条都从头想一遍）各自从空技能库开始，同时处理同一份评测集
        <Tip explain={evalSetExplanation(view)} />。
        评测有自己的工作目录和技能库，演示照常可用。累计成本含学习花掉的部分。
      </div>
      <div className="flex flex-wrap items-center gap-x-5 gap-y-2 rounded-md bg-ivory px-3 py-2.5 text-small text-warm">
        <label className="flex items-center gap-2">
          <span className="inline-flex items-baseline gap-1">
            评测集
            <Tip explain={evalSetExplanation(view)} align="start" />
          </span>
          <select
            className="rounded-sm border border-line-soft bg-paper px-1.5 py-0.5 text-small text-ink"
            value={setName}
            onChange={(e) => setSetName(e.target.value)}
            aria-label="评测集"
          >
            {sets.map((s) => (
              <option key={s.name} value={s.name}>
                {s.name}（{s.total} 条）
              </option>
            ))}
          </select>
        </label>
        <label className="flex items-center gap-2">
          前
          <input
            className="w-14 rounded-sm border border-line-soft bg-paper px-1.5 py-0.5 text-small text-ink"
            value={limit}
            onChange={(e) => setLimit(e.target.value)}
            inputMode="numeric"
            aria-label="条数"
            placeholder={chosen ? String(chosen.total) : ""}
          />
          条
        </label>
        <button
          type="button"
          disabled={!canStart}
          onClick={() => void controls.start(setName || null, limit.trim() === "" ? null : count)}
          className={cn(
            "rounded-full bg-brand px-4 py-1 text-small text-ivory transition-opacity",
            !canStart && "cursor-not-allowed opacity-60",
          )}
        >
          {running ? "评测进行中" : pending ? "提交中……" : "启动评测"}
        </button>
        <span className="h-4 w-px bg-line" aria-hidden />
        <label className="flex items-center gap-2">
          已有运行
          {/* 选中即读回；第一项是事件流里的实时运行 */}
          <select
            className="max-w-[24rem] rounded-sm border border-line-soft bg-paper px-1.5 py-0.5 text-small text-ink"
            value={controls.loadedId ?? ""}
            disabled={pending}
            onChange={(e) => (e.target.value ? void controls.load(e.target.value) : controls.showLive())}
            aria-label="已有运行"
          >
            <option value="">{controls.liveId ? `实时：${controls.liveId}` : "实时（还没有启动过评测）"}</option>
            {runs
              .filter((r) => r.run_id !== controls.liveId)
              .sort((a, b) => Number(b.featured) - Number(a.featured))
              .map((r) => (
                <option key={r.run_id} value={r.run_id}>
                  {runLabel(r)}
                </option>
              ))}
          </select>
        </label>
        {pending ? <span className="text-tiny text-stone">读取中……</span> : null}
        {view.run && view.status !== "running" ? (
          <a className="text-small text-brand underline-offset-2 hover:underline" href={evalReportUrl(view.run.run_id)} target="_blank" rel="noreferrer">
            报告
          </a>
        ) : null}
        {message ? <span className="text-tiny text-brand">{message}</span> : null}
      </div>
    </section>
  )
}

function runLabel(run: EvalRunInfo): string {
  const lanes = run.lanes.includes("baseline") ? "" : " · 只有快通道组"
  const status = RUN_STATUS[run.status] ?? run.status
  return `${run.featured ? "★ 正式运行 · " : ""}${run.run_id}（${run.total} 条${lanes} · ${status}）`
}

const RUN_STATUS: Record<string, string> = {
  running: "运行中",
  finished: "已完成",
  failed: "失败",
  incomplete: "没有跑完",
}

const BREAK_EVEN_AXES: Axis[] = ["cny", "llm_tokens", "ms"]

function BreakEvenRow({ state }: { state: EvalState }) {
  return (
    <section className="grid grid-cols-1 gap-3 md:grid-cols-3">
      {BREAK_EVEN_AXES.map((axis) => {
        const text = breakEvenText(breakEven(state, axis))
        return (
          <div key={axis} className={cn("rounded-md px-3 py-2.5", text.reached ? "bg-tint" : "bg-ivory")}>
            <div className="flex items-baseline gap-1 text-tiny text-stone">
              回本点 · 按{AXIS_LABELS[axis]}
              <Tip explain={breakEvenExplanation(state, axis)} align={axis === "cny" ? "start" : axis === "ms" ? "end" : "center"} />
            </div>
            <div className={cn("mt-1 text-title", text.reached ? "text-brand" : "text-warm")}>{text.headline}</div>
            <div className="mt-0.5 text-tiny leading-snug text-stone">{text.detail}</div>
          </div>
        )
      })}
    </section>
  )
}

function CurveChart({ state, axis }: { state: EvalState; axis: Axis }) {
  const data = curve(state, axis)
  const point = breakEven(state, axis)
  const total = Math.max(state.run?.total ?? 1, 1)
  return (
    <section>
      <div className="flex items-baseline justify-between">
        <SectionTitle className="flex items-baseline gap-1">
          累计{AXIS_LABELS[axis]}
          <Tip explain={curveExplanation(state, axis)} align="start" />
        </SectionTitle>
        <span className="flex items-center gap-3 text-tiny text-stone">
          <Legend color={FAST_COLOR} label={LANE_LABELS.fast} />
          <Legend color={BASE_COLOR} label={LANE_LABELS.baseline} dashed />
        </span>
      </div>
      <div className="mt-2 h-[13.5rem] rounded-md bg-ivory px-1 pt-3">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data} margin={{ top: 8, right: 16, bottom: 4, left: 0 }}>
            <CartesianGrid stroke={GRID_COLOR} vertical={false} />
            <XAxis
              dataKey="index"
              type="number"
              domain={[1, total]}
              allowDecimals={false}
              tickCount={Math.min(total, 10)}
              tick={{ fontSize: 11, fill: TICK_COLOR }}
              stroke={GRID_COLOR}
              label={{ value: "用例序号", position: "insideBottomRight", offset: -2, fontSize: 11, fill: TICK_COLOR }}
            />
            <YAxis
              width={48}
              tick={{ fontSize: 11, fill: TICK_COLOR }}
              stroke={GRID_COLOR}
              tickFormatter={(value: number) => formatTick(axis, value)}
            />
            <Tooltip
              formatter={(value, name) => [formatAxis(axis, Number(value)), LANE_LABELS[name as "fast" | "baseline"] ?? String(name)]}
              labelFormatter={(label) => `第 ${label} 条`}
              contentStyle={{ background: "#faf9f5", border: `1px solid ${GRID_COLOR}`, borderRadius: 6, fontSize: 12 }}
            />
            {point.index !== null ? (
              <ReferenceLine
                x={point.index}
                stroke={FAST_COLOR}
                strokeDasharray="3 3"
                label={{ value: `第 ${point.index} 条回本`, position: "insideTopLeft", fontSize: 11, fill: FAST_COLOR }}
              />
            ) : null}
            <Line type="monotone" dataKey="baseline" stroke={BASE_COLOR} strokeWidth={1.5} strokeDasharray="5 4" dot={{ r: 2 }} connectNulls={false} isAnimationActive={false} />
            <Line type="monotone" dataKey="fast" stroke={FAST_COLOR} strokeWidth={2} dot={{ r: 2.5 }} connectNulls={false} isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
      {point.index === null ? (
        <div className="mt-1.5 text-tiny text-stone">尚未回本 · 已对比 {point.paired} / {point.total} 条</div>
      ) : null}
    </section>
  )
}

function Legend({ color, label, dashed }: { color: string; label: string; dashed?: boolean }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <svg width="18" height="6" aria-hidden>
        <line x1="0" y1="3" x2="18" y2="3" stroke={color} strokeWidth="2" strokeDasharray={dashed ? "4 3" : undefined} />
      </svg>
      {label}
    </span>
  )
}

const VERDICT_STYLES: Record<string, string> = {
  达标: "text-brand",
  未达标: "text-warm",
  运行中: "text-stone",
  "—": "text-silver",
}

function SummaryTable({ state }: { state: EvalState }) {
  const rows = summaryRows(state)
  return (
    <section>
      <SectionTitle>汇总 · 对照 DESIGN 2.3 目标</SectionTitle>
      <table className="mt-2 w-full border-collapse text-small">
        <thead>
          <tr className="border-b border-line text-left text-tiny text-stone">
            <HeadCell label="指标" explain={summaryColumnExplanation("metric")} align="start" />
            <HeadCell label="目标" explain={summaryColumnExplanation("target")} align="start" />
            <HeadCell label={LANE_LABELS.fast} explain={summaryColumnExplanation("fast")} />
            <HeadCell label={LANE_LABELS.baseline} explain={summaryColumnExplanation("baseline")} align="end" />
            <HeadCell label="结论" explain={summaryColumnExplanation("verdict")} align="end" last />
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.key} className="border-b border-line-soft align-top">
              <td className="py-1.5 pr-2 text-warm">
                {row.title} <Tip explain={metricExplanation(state, row.key)} align="start" />
              </td>
              <td className="py-1.5 pr-2 whitespace-nowrap text-stone">{row.target ?? ""}</td>
              <td className="py-1.5 pr-2 text-ink">{row.fast}</td>
              <td className="py-1.5 pr-2 text-warm">{row.baseline}</td>
              <td className={cn("py-1.5 whitespace-nowrap", row.verdict ? VERDICT_STYLES[row.verdict] : "")}>{row.verdict ?? ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  )
}

function CaseList({ state }: { state: EvalState }) {
  const rows = caseRows(state)
  return (
    <section>
      <SectionTitle>逐条结果</SectionTitle>
      {rows.length === 0 ? (
        <div className="mt-2 text-small text-stone">第一条用例完成后显示。</div>
      ) : (
        <table className="mt-2 w-full border-collapse text-small">
          <thead>
            <tr className="border-b border-line text-left text-tiny text-stone">
              <HeadCell label="#" explain={caseColumnExplanation("index")} align="start" />
              <HeadCell label="请求" explain={caseColumnExplanation("request")} align="start" />
              <HeadCell label={LANE_LABELS.fast} explain={caseColumnExplanation("fast")} align="end" />
              <HeadCell label={LANE_LABELS.baseline} explain={caseColumnExplanation("baseline")} align="end" last />
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.index} className="border-b border-line-soft align-top">
                <td className="py-1.5 pr-2 text-stone">{row.index}</td>
                <td className="py-1.5 pr-2 text-warm">
                  <RequestTags row={row} state={state} />
                  {row.request}
                </td>
                <td className="py-1.5 pr-2">
                  <Cell cell={row.fast} coldStart={row.coldStart} />
                </td>
                <td className="py-1.5">
                  <Cell cell={row.baseline} coldStart={row.coldStart} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  )
}

function RequestTags({ row, state }: { row: CaseRow; state: EvalState }) {
  return (
    <>
      {row.envChange ? (
        <span className="mr-1">
          <Tip
            explain={envChangeExplanation(state, row.envChanges)}
            align="start"
            label={<span className="rounded-sm bg-code px-1 text-tiny text-olive">环境变化后</span>}
          />
        </span>
      ) : null}
      <span className="mr-1">
        <Tip
          explain={scenarioExplanation(row.scenarioId)}
          align="start"
          label={<span className="rounded-sm bg-sand px-1 text-tiny whitespace-nowrap text-warm">{row.scenario}</span>}
        />
      </span>
      <span className="mr-1">
        <Tip explain={kindExplanation(row.kindId)} align="start" label={<span className={TAG_TRIGGER}>{row.kind}</span>} />
      </span>
    </>
  )
}

const VERDICT_TONES = { pass: "text-stone decoration-silver", fail: "text-warm", none: "text-silver decoration-silver" } as const

/** 可悬停的文字标签：虚线下划线提示这里有解释。 */
const TAG_TRIGGER = "text-tiny text-stone underline decoration-dotted decoration-silver underline-offset-2"

function Cell({ cell, coldStart }: { cell: CaseCell | null; coldStart: boolean }) {
  if (!cell) return <span className="text-silver">……</span>
  const { item } = cell
  return (
    <span className="flex flex-col gap-0.5 whitespace-nowrap">
      <span className="inline-flex items-baseline gap-1">
        <span className={cn(cell.path === "凭经验直接办" ? "text-brand" : "text-ink")}>{cell.path}</span>
        <Tip explain={cellExplanation(item, coldStart)} align="end" />
      </span>
      <span>
        <Tip
          explain={verdictExplanation(cell.verdict, item.reasons)}
          align="end"
          label={
            <span className={`text-tiny underline decoration-dotted underline-offset-2 ${VERDICT_TONES[cell.verdict ?? "none"]}`}>
              {verdictLabel(cell.verdict)}
            </span>
          }
        />
      </span>
      {cell.learned && item.forge ? (
        <span>
          <Tip
            explain={learnExplanation(item.forge)}
            align="end"
            label={<span className="text-tiny text-olive underline decoration-dotted underline-offset-2">{cell.learned}</span>}
          />
        </span>
      ) : null}
      {cell.error ? <span className="text-tiny text-warm">{cell.error}</span> : null}
    </span>
  )
}

function HeadCell({
  label,
  explain,
  align = "center",
  last,
}: {
  label: string
  explain: Explanation
  align?: "start" | "center" | "end"
  last?: boolean
}) {
  return (
    <th className={cn("py-1.5 font-normal whitespace-nowrap", !last && "pr-2")}>
      <span className="inline-flex items-baseline gap-1">
        {label}
        <Tip explain={explain} align={align} />
      </span>
    </th>
  )
}

/** 悬停解释：是什么 / 怎么算 / 怎么看，再加上本次运行的数字。 */
function Tip({ explain, align, label }: { explain: Explanation; align?: "start" | "center" | "end"; label?: ReactNode }) {
  return (
    <InfoTip align={align} variant="prose" label={label}>
      <span className="block text-body text-ink">{explain.title}</span>
      <TipPart heading="是什么" text={explain.what} />
      <TipPart heading={explain.howLabel ?? "怎么算"} text={explain.how} />
      <TipPart heading="怎么看" text={explain.read} />
      {explain.facts?.length ? (
        <span className="mt-2 block rounded-sm bg-paper px-2 py-1.5">
          <span className="block text-tiny text-stone">本次运行</span>
          {explain.facts.map((fact, i) => (
            <span key={i} className="block text-ink">
              {fact}
            </span>
          ))}
        </span>
      ) : null}
    </InfoTip>
  )
}

function TipPart({ heading, text }: { heading: string; text: string }) {
  return (
    <span className="mt-1.5 block">
      <span className="block text-tiny text-stone">{heading}</span>
      <span className="block">{text}</span>
    </span>
  )
}
