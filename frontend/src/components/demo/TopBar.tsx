import { useEffect, useState, type FormEvent } from "react"

import type { SubmitResult } from "@/lib/api"
import type { BusyView } from "@/lib/demo-state"
import { formatCny, type SessionCost } from "@/lib/demo-view"
import { cn } from "@/lib/utils"

const SCALES = [1, 1.15, 1.3]
const SCALE_KEY = "habit-agent.ui-scale"

function useUiScale(): [number, () => void] {
  const [scale, setScale] = useState(() => {
    const saved = Number(globalThis.localStorage?.getItem(SCALE_KEY))
    return SCALES.includes(saved) ? saved : 1
  })
  useEffect(() => {
    document.documentElement.style.setProperty("--ui-scale", String(scale))
    globalThis.localStorage?.setItem(SCALE_KEY, String(scale))
  }, [scale])
  const next = () => setScale(SCALES[(SCALES.indexOf(scale) + 1) % SCALES.length])
  return [scale, next]
}

function sendLabel(busy: BusyView): string {
  if (busy.activity === "forge") return "正在学习……"
  if (busy.busy) return "处理中……"
  return "发送"
}

export function TopBar({
  busy,
  connected,
  onSubmit,
  fastPath,
  onToggleFastPath,
  pruning,
  onTogglePruning,
  cost,
}: {
  busy: BusyView
  connected: boolean
  onSubmit: (text: string) => Promise<SubmitResult>
  /** 快通道开关；还没读到时为 null。 */
  fastPath: boolean | null
  onToggleFastPath: () => void
  /** 入口裁剪开关；还没读到时为 null。 */
  pruning: boolean | null
  onTogglePruning: () => void
  /** 本场演示的累计费用（请求 + 学习），重置演示后清零。 */
  cost: SessionCost
}) {
  const [text, setText] = useState("")
  const [message, setMessage] = useState<string | null>(null)
  const [sending, setSending] = useState(false)
  const [scale, nextScale] = useUiScale()
  const disabled = busy.busy || sending || !connected || !text.trim()

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (disabled) return
    setSending(true)
    const result = await onSubmit(text.trim())
    setSending(false)
    setMessage(result.ok ? null : result.message)
  }

  return (
    <header className="flex items-center gap-4 border-b border-line px-5 py-3">
      <div className="w-[calc(var(--script-width)_-_4rem)] shrink-0 text-title text-ink">HabitAgent</div>
      <form className="flex min-w-0 flex-1 items-center gap-3" onSubmit={submit}>
        <label className="flex min-w-0 flex-1 items-center rounded-md border border-line-soft bg-ivory px-3 py-2">
          <input
            className="min-w-0 flex-1 bg-transparent text-body text-ink outline-none placeholder:text-silver"
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="输入一条请求，例如：统计华东区9月的销售额，做成表格"
            aria-label="请求"
          />
          <span className="ml-3 shrink-0 text-tiny text-stone">
            {message ?? (connected ? "自由提问" : "未连接后端")}
          </span>
        </label>
        <button
          type="submit"
          disabled={disabled}
          className={cn(
            "shrink-0 rounded-full bg-brand px-5 py-2 text-body text-ivory transition-opacity",
            disabled && "cursor-not-allowed opacity-60",
          )}
        >
          {sending ? "提交中……" : sendLabel(busy)}
        </button>
      </form>
      <div className="flex shrink-0 items-center gap-4 text-small text-warm">
        <div
          className="flex flex-col items-end leading-tight"
          title={`本场演示累计费用（按单价表估算）：请求 ${formatCny(cost.requests)} + 学习 ${formatCny(cost.learning)}。重置演示后清零。`}
        >
          <span>
            本场 <span className="text-brand">{formatCny(cost.total)}</span>
          </span>
          <span className="text-tiny text-stone">含学习 {formatCny(cost.learning)}</span>
        </div>
        <button
          type="button"
          onClick={onToggleFastPath}
          disabled={fastPath === null}
          aria-pressed={fastPath ?? false}
          title={fastPath ? "关掉后每条请求都从头想一遍，也不再学习（从下一条请求起生效）" : "打开后先凭经验判断"}
          className={cn("rounded-sm px-1.5 py-px hover:bg-sand", fastPath === null && "cursor-not-allowed opacity-60")}
        >
          快通道 {fastPath ? <span className="text-brand">●</span> : <span className="text-silver">○</span>}
        </button>
        <button
          type="button"
          onClick={onTogglePruning}
          disabled={pruning === null}
          aria-pressed={pruning ?? false}
          title={
            pruning
              ? "关掉后工具输出原样交给大模型（从下一条请求起生效）"
              : "打开后慢通道的长工具输出先由 Jev 逐块判断，无关的块存档、留指针（从下一条请求起生效）"
          }
          className={cn("rounded-sm px-1.5 py-px hover:bg-sand", pruning === null && "cursor-not-allowed opacity-60")}
        >
          入口裁剪 {pruning ? <span className="text-brand">●</span> : <span className="text-silver">○</span>}
        </button>
        <button
          type="button"
          onClick={nextScale}
          className="rounded-sm bg-sand px-1.5 py-px text-tiny text-olive"
          title="调整字号（投影时放大）"
        >
          字号 {Math.round(scale * 100)}%
        </button>
      </div>
    </header>
  )
}
