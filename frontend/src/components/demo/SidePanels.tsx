import { useEffect, useState } from "react"

import { SectionTitle } from "@/components/demo/primitives"
import type { ScriptControls } from "@/hooks/useScript"
import { resetDemo, runNextStep, skipStep, type ScriptStep } from "@/lib/api"
import type { DemoState } from "@/lib/demo-state"
import { forgeSentence } from "@/lib/demo-view"
import { STEP_LABELS, nextAction, roundStatus } from "@/lib/script-view"
import { cn } from "@/lib/utils"

const ROUND_MARKS = { done: "✓", current: "▸", pending: "·" } as const

function stepText(step: ScriptStep): string {
  if (step.kind === "env") return `${step.scenario} · ${step.change}`
  return step.text ?? ""
}

export function ScriptPanel({ state, controls }: { state: DemoState; controls: ScriptControls }) {
  const { script, message, run } = controls
  const action = nextAction(script, state)
  const step = action.step
  const [draft, setDraft] = useState("")
  const [confirmReset, setConfirmReset] = useState(false)
  const [pending, setPending] = useState(false)

  useEffect(() => setDraft(step?.text ?? ""), [step?.index, step?.text])

  async function perform(act: () => ReturnType<typeof runNextStep>) {
    setPending(true)
    await run(act)
    setPending(false)
  }

  function sendNext() {
    if (!step) return
    if (step.kind === "answer") return
    const edited = step.kind === "request" && draft.trim() && draft.trim() !== step.text ? draft.trim() : undefined
    void perform(() => runNextStep(edited))
  }

  function reset() {
    if (!confirmReset) {
      setConfirmReset(true)
      return
    }
    setConfirmReset(false)
    void perform(resetDemo)
  }

  const enabled = action.enabled && !pending && step?.kind !== "answer"

  return (
    <aside className="flex w-[17.5rem] shrink-0 flex-col gap-5 overflow-y-auto border-r border-line px-5 py-5">
      <div className="flex items-baseline justify-between">
        <SectionTitle>剧本</SectionTitle>
        {script ? (
          <span className="text-tiny text-stone">
            {Math.min(script.cursor, script.total)} / {script.total} 步
          </span>
        ) : null}
      </div>

      <ol className="flex flex-col gap-2">
        {(script?.rounds ?? []).map((round) => {
          const status = roundStatus(round, script!.cursor)
          return (
            <li key={round.id} className={cn("text-small", status === "pending" ? "text-stone" : "text-ink")}>
              <div className="flex items-baseline gap-2">
                <span className={cn("w-3 shrink-0 text-center", status === "current" ? "text-brand" : "text-stone")}>
                  {ROUND_MARKS[status]}
                </span>
                <span className={cn(status === "current" && "text-brand")}>
                  回合 {round.id} · {round.title}
                </span>
              </div>
              {status === "current" ? (
                <div className="mt-1 ml-5 flex flex-col gap-1">
                  <div className="text-tiny leading-relaxed text-warm">{round.goal}</div>
                  {round.steps.map((s) => (
                    <div
                      key={s.index}
                      className={cn(
                        "text-tiny leading-relaxed",
                        s.index < script!.cursor ? "text-silver line-through" : s.index === script!.cursor ? "text-ink" : "text-stone",
                      )}
                    >
                      {STEP_LABELS[s.kind]}：{stepText(s)}
                    </div>
                  ))}
                </div>
              ) : null}
            </li>
          )
        })}
      </ol>

      <div className="flex flex-col gap-2 rounded-md bg-ivory px-3 py-3">
        <div className="text-tiny text-stone">
          下一步{step ? ` · 回合 ${action.round?.id} · ${STEP_LABELS[step.kind]}` : ""}
        </div>
        {step?.kind === "request" ? (
          <textarea
            className="min-h-[3.5rem] resize-none rounded-sm border border-line-soft bg-paper px-2 py-1.5 text-small text-ink outline-none"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            aria-label="剧本请求"
          />
        ) : step ? (
          <div className="text-small leading-relaxed text-ink">{stepText(step)}</div>
        ) : null}
        {step?.note ? <div className="text-tiny leading-relaxed text-warm">{step.note}</div> : null}
        {action.hint ? <div className="text-tiny leading-relaxed text-stone">{action.hint}</div> : null}
        {message ? <div className="text-tiny leading-relaxed text-brand">{message}</div> : null}
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={sendNext}
            disabled={!enabled}
            className={cn(
              "rounded-full bg-brand px-4 py-1.5 text-small text-ivory transition-opacity",
              !enabled && "cursor-not-allowed opacity-60",
            )}
          >
            {pending ? "提交中……" : action.label}
          </button>
          {action.canSkip ? (
            <button
              type="button"
              onClick={() => void perform(skipStep)}
              disabled={pending}
              className="rounded-full px-3 py-1.5 text-small text-warm hover:bg-sand"
            >
              跳过
            </button>
          ) : null}
        </div>
      </div>

      <div>
        <SectionTitle>技能库</SectionTitle>
        <div className="mt-3 text-small leading-relaxed text-stone">
          技能列表、版本和成功率即将接入。
        </div>
      </div>

      <div className="mt-auto flex flex-col gap-1">
        <button
          type="button"
          onClick={reset}
          onBlur={() => setConfirmReset(false)}
          disabled={state.busy.busy || pending}
          className={cn(
            "self-start rounded-full border border-line px-3 py-1 text-small text-warm hover:bg-sand",
            (state.busy.busy || pending) && "cursor-not-allowed opacity-60",
            confirmReset && "border-brand text-brand",
          )}
        >
          {confirmReset ? "确认重置？再点一次" : "重置演示"}
        </button>
        <div className="text-tiny leading-relaxed text-silver">清空技能库，恢复初始数据，剧本回到第一步。</div>
      </div>
    </aside>
  )
}

type TimelineItem =
  | { kind: "learned"; key: string; position: number; number: number; sentence: string }
  | { kind: "env"; key: string; position: number; title: string; changed: boolean }

export function EvolutionPanel({ state }: { state: DemoState }) {
  const learned: TimelineItem[] = state.requests.flatMap((request, index) =>
    request.forge
      ? [{ kind: "learned" as const, key: request.id, position: index + 1, number: index + 1, sentence: forgeSentence(request) || "学习结束" }]
      : [],
  )
  // 环境变化排在它之前最后一条请求的后面
  const changes: TimelineItem[] = state.envChanges.map((change, i) => ({
    kind: "env" as const,
    key: `env-${i}`,
    position: change.afterRequests + 0.5,
    title: change.title,
    changed: change.changed,
  }))
  const items = [...learned, ...changes].sort((a, b) => b.position - a.position)
  return (
    <aside className="flex w-[22.5rem] shrink-0 flex-col gap-4 overflow-y-auto border-l border-line px-5 py-5">
      <SectionTitle>技能进化</SectionTitle>
      {items.length === 0 ? (
        <div className="text-small text-stone">还没有学习记录。从头想一遍并做对之后，系统会在这里学习。</div>
      ) : (
        <ul className="flex flex-col gap-3">
          {items.map((item) =>
            item.kind === "learned" ? (
              <li key={item.key} className="text-small leading-relaxed text-warm">
                <span className="text-tiny text-stone">第 {item.number} 条请求 · </span>
                {item.sentence}
              </li>
            ) : (
              <li key={item.key} className="rounded-sm bg-code px-2 py-1.5 text-small leading-relaxed text-olive">
                <span className="text-tiny">环境变化 · </span>
                {item.title}
                {item.changed ? "" : "（之前已改过）"}
              </li>
            ),
          )}
        </ul>
      )}
      <div className="text-tiny text-silver">版本时间线与差异即将接入。</div>
    </aside>
  )
}
