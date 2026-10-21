import { AnimatePresence, motion } from "framer-motion"

import type { Conclusion } from "@/lib/demo-view"
import { cn } from "@/lib/utils"

export function ConclusionBar({ conclusion }: { conclusion: Conclusion }) {
  return (
    <section className="flex min-h-[2.75rem] items-center gap-4 bg-tint px-5 py-2.5">
      <span className="shrink-0 text-label tracking-[0.2em] text-stone">结论</span>
      <AnimatePresence mode="wait">
        <motion.div
          key={conclusion.headline}
          className="flex min-w-0 items-baseline gap-4"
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
          <span className="truncate text-small text-warm" title={conclusion.detail}>
            {conclusion.detail}
          </span>
        </motion.div>
      </AnimatePresence>
    </section>
  )
}
