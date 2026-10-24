import { AnimatePresence, motion } from "framer-motion"

import { ConfidenceBar, InfoTip } from "@/components/demo/primitives"
import { formatPercent } from "@/lib/demo-view"
import { cn } from "@/lib/utils"
import type { Verdict } from "@/lib/verdict"

/** 结论横幅：一句话结论，命中时带"把握 94%"；对比口径和决策编号收在 ⓘ 详情里。 */
export function ConclusionBar({ conclusion }: { conclusion: Verdict }) {
  return (
    <section className="flex min-h-[2.75rem] items-center gap-4 bg-tint px-5 py-2.5">
      <span className="shrink-0 text-label tracking-[0.2em] text-stone">结论</span>
      <AnimatePresence mode="wait">
        <motion.div
          key={conclusion.headline}
          className="flex min-w-0 flex-1 items-center gap-4"
          initial={{ opacity: 0, y: 4 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, transition: { duration: 0.1 } }}
          transition={{ duration: 0.3 }}
        >
          <span
            className={cn(
              "shrink-0 text-title text-brand",
              conclusion.tone === "running" && "animate-pulse",
            )}
          >
            {conclusion.headline}
          </span>
          {conclusion.confidence ? (
            <span className="inline-flex shrink-0 items-center gap-2">
              <ConfidenceBar prob={conclusion.confidence.prob} threshold={conclusion.confidence.threshold} />
              <span className="text-small whitespace-nowrap text-brand">
                把握 {formatPercent(conclusion.confidence.prob)}
              </span>
            </span>
          ) : null}
          <span className="min-w-0 truncate text-small text-warm" title={conclusion.detail}>
            {conclusion.detail}
          </span>
          {conclusion.details.length > 0 ? (
            <span className="shrink-0">
              <InfoTip align="end">{[conclusion.detail, "", ...conclusion.details].join("\n")}</InfoTip>
            </span>
          ) : null}
        </motion.div>
      </AnimatePresence>
    </section>
  )
}
