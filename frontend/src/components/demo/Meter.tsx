import { motion } from "framer-motion"

import { SectionTitle } from "@/components/demo/primitives"
import type { RequestView } from "@/lib/demo-state"
import { formatPercent, meterCards, pruningSentence, pruningSummary, savings, type Reference } from "@/lib/demo-view"

export function MeterPanel({
  request,
  reference,
}: {
  request: RequestView
  reference: Reference | null
}) {
  const cards = meterCards(request)
  const saved = savings(request, reference)
  const pruning = pruningSummary(request)
  return (
    <section className="mt-2 grid grid-cols-1 gap-6 border-t border-line pt-5 @3xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
      <div>
        <SectionTitle>本次计量</SectionTitle>
        {cards ? (
          <motion.div
            className="mt-3 grid grid-cols-2 gap-3 @xl:grid-cols-4 @3xl:grid-cols-2 @5xl:grid-cols-4"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            transition={{ duration: 0.3 }}
          >
            {cards.map((card) =>
              card.wide ? (
                <div
                  key={card.label}
                  className="col-span-full flex flex-wrap items-baseline gap-x-3 gap-y-0.5 rounded-md bg-ivory px-3 py-2"
                >
                  <span className="text-tiny text-stone">{card.label}</span>
                  <span className="text-title text-brand">{card.value}</span>
                  <span className="text-tiny leading-snug text-stone">{card.sub}</span>
                </div>
              ) : (
                <div key={card.label} className="rounded-md bg-ivory px-3 py-2.5">
                  <div className="text-tiny text-stone">{card.label}</div>
                  <div className="mt-1 text-title text-brand">{card.value}</div>
                  <div className="mt-0.5 text-tiny leading-snug text-stone">{card.sub}</div>
                  {card.note ? <div className="mt-0.5 text-tiny leading-snug text-silver">{card.note}</div> : null}
                </div>
              ),
            )}
          </motion.div>
        ) : (
          <div className="mt-3 text-small text-stone">处理完成后显示</div>
        )}
        {pruning ? <div className="mt-3 text-tiny text-warm">{pruningSentence(pruning)}</div> : null}
        {saved ? (
          <div className="mt-4 flex flex-col gap-2">
            <SavingBar label="token" ratio={saved.tokenSaved} />
            <SavingBar label="耗时" ratio={saved.timeSaved} />
            {saved.cnySaved !== null ? <SavingBar label="费用" ratio={saved.cnySaved} /> : null}
          </div>
        ) : null}
      </div>
      <div>
        <SectionTitle>平均每条 token</SectionTitle>
        <div className="mt-3 flex h-[7.5rem] items-center justify-center rounded-md bg-ivory text-small text-silver">
          累计曲线与学习投入回收点见「回合 6 · 后台评测」
        </div>
      </div>
    </section>
  )
}

/** 节省条：深色段是这次用掉的比例，右侧写省下多少。 */
function SavingBar({ label, ratio }: { label: string; ratio: number }) {
  const used = Math.min(1, Math.max(0, 1 - ratio))
  return (
    <div className="flex items-center gap-3 text-tiny text-stone">
      <span className="w-8 shrink-0">{label}</span>
      <span className="relative h-1.5 flex-1 rounded-full bg-sand">
        <motion.span
          className="absolute inset-y-0 left-0 rounded-full bg-brand"
          initial={{ width: "100%" }}
          animate={{ width: `${Math.max(used * 100, 2)}%` }}
          transition={{ duration: 0.9, ease: "easeOut" }}
        />
      </span>
      <span className="w-14 shrink-0 text-right text-warm">省 {formatPercent(ratio)}</span>
    </div>
  )
}
