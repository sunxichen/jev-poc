import { motion } from "framer-motion"
import type { ReactNode } from "react"

import type { ParamView } from "@/lib/demo-state"
import { cn } from "@/lib/utils"

export function SectionTitle({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("text-label tracking-[0.2em] text-stone", className)}>{children}</div>
}

/** 把握条：宽 24 个单位，墨蓝填充，竖线刻度标出阈值。 */
export function ConfidenceBar({ prob, threshold }: { prob: number; threshold: number }) {
  return (
    <span className="relative inline-flex h-2.5 w-24 shrink-0 items-center" aria-hidden>
      <span className="absolute inset-x-0 h-[3px] rounded-full bg-sand" />
      <motion.span
        className="absolute left-0 h-[3px] rounded-full bg-brand"
        initial={{ width: 0 }}
        animate={{ width: `${Math.round(prob * 100)}%` }}
        transition={{ duration: 0.35, ease: "easeOut" }}
      />
      <span
        className="absolute h-2.5 w-px bg-ink"
        style={{ left: `${Math.round(threshold * 100)}%` }}
      />
    </span>
  )
}

export function Confidence({
  prob,
  threshold,
  info,
}: {
  prob: number
  threshold: number
  info?: ReactNode
}) {
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <ConfidenceBar prob={prob} threshold={threshold} />
      <span className="text-small whitespace-nowrap text-brand">把握 {Math.round(prob * 100)}%</span>
      {info ? <InfoTip>{info}</InfoTip> : null}
    </span>
  )
}

/**
 * ⓘ：悬停显示决策编号等细节，正文里不出现。`align="end"` 时详情框右对齐图标，用在靠近屏幕
 * 右边缘的位置；`align="start"` 左对齐，用在靠近左边缘的位置。详情很长时框内可以滚动；框与
 * 图标之间用透明的上边距衔接，鼠标移进框里不会关掉。
 *
 * `variant="prose"` 用正文字体，适合长段中文说明；`label` 替换 ⓘ，让标签本身成为悬停目标。
 * 类名不经过 cn：它把 text-tiny / text-small 这类自定义字号当成颜色，会和 text-warm 互相吞掉。
 */
export function InfoTip({
  children,
  align = "center",
  variant = "mono",
  label,
}: {
  children: ReactNode
  align?: "start" | "center" | "end"
  variant?: "mono" | "prose"
  label?: ReactNode
}) {
  return (
    <span className={`group relative inline-flex ${label === undefined ? "cursor-default text-tiny text-silver" : "cursor-help"}`}>
      {label ?? "ⓘ"}
      <span
        className={cn(
          "absolute top-full z-30 hidden pt-1.5 group-hover:block",
          align === "end" ? "right-0" : align === "start" ? "left-0" : "left-1/2 -translate-x-1/2",
        )}
      >
        <span
          className={`block max-h-[70vh] w-[min(30rem,calc(100vw-2rem))] overflow-y-auto rounded-md border border-line bg-ivory p-2.5 leading-relaxed text-warm shadow-sm ${
            variant === "prose"
              ? "text-left font-sans text-small font-normal tracking-normal whitespace-normal"
              : "font-mono text-tiny whitespace-pre-wrap"
          }`}
        >
          {children}
        </span>
      </span>
    </span>
  )
}

const SOURCE_STYLES: Record<ParamView["source"], string> = {
  jev_choice: "bg-tag text-brand",
  rule: "bg-code text-olive",
  llm: "bg-sand text-warm",
}

export function SourceTag({ param }: { param: ParamView }) {
  const label =
    param.source === "jev_choice"
      ? `Jev 选择${param.prob !== null ? ` ${Math.round(param.prob * 100)}%` : ""}`
      : param.source === "rule"
        ? "规则解析"
        : "模型生成"
  return (
    <span className={cn("rounded-sm px-1.5 py-px text-tiny whitespace-nowrap", SOURCE_STYLES[param.source])}>
      {label}
    </span>
  )
}
