import { motion } from "framer-motion"
import { useEffect, useState, type FormEvent } from "react"

import type { ScriptControls } from "@/hooks/useScript"
import { answerClarification, cancelClarification, runNextStep, skipStep } from "@/lib/api"
import type { DemoState } from "@/lib/demo-state"
import { answerPrefill, answersScript } from "@/lib/script-view"
import { cn } from "@/lib/utils"

/**
 * 系统反问时出现在两条通道上方：问题 + 可编辑的回答（剧本下一步是回答步骤时预填）。
 * 提交后请求在后端继续；"不回答"让快通道按缺少必要信息回退，慢通道的模型拿到一个错误。
 */
export function ClarificationPrompt({ state, controls }: { state: DemoState; controls: ScriptControls }) {
  const awaiting = state.awaiting
  const { script, run, setMessage } = controls
  const prefill = answerPrefill(script, state)
  const [draft, setDraft] = useState(prefill)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    setDraft(prefill)
    setError(null)
  }, [prefill, awaiting?.question])

  if (!awaiting) return null

  async function submit(event: FormEvent) {
    event.preventDefault()
    const text = draft.trim()
    if (!text || pending) return
    setPending(true)
    if (answersScript(script)) {
      await run(() => runNextStep(text))
    } else {
      const result = await answerClarification(text)
      setError(result.ok ? null : result.message)
    }
    setPending(false)
  }

  async function cancel() {
    if (pending) return
    setPending(true)
    const result = await cancelClarification()
    if (!result.ok) setError(result.message)
    else if (answersScript(script)) await run(skipStep)
    setMessage(null)
    setPending(false)
  }

  const lane = awaiting.source === "fast_path" ? "凭经验直接办" : "从头想一遍"
  return (
    <motion.form
      onSubmit={submit}
      initial={{ opacity: 0, y: -4 }}
      animate={{ opacity: 1, y: 0 }}
      className="mx-5 mt-4 flex flex-col gap-2 rounded-md border border-brand bg-ivory px-4 py-3"
      aria-label="反问"
    >
      <div className="flex items-baseline gap-3">
        <span className="text-label tracking-[0.2em] text-brand">反问</span>
        <span className="text-tiny text-stone">{lane}缺少信息，等你回答后继续</span>
      </div>
      <div className="text-body leading-relaxed text-ink">{awaiting.question}</div>
      <div className="flex items-center gap-3">
        <input
          className="min-w-0 flex-1 rounded-sm border border-line-soft bg-paper px-3 py-1.5 text-body text-ink outline-none"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          placeholder="输入回答"
          aria-label="回答"
          autoFocus
        />
        <button
          type="submit"
          disabled={pending || !draft.trim()}
          className={cn(
            "shrink-0 rounded-full bg-brand px-5 py-1.5 text-body text-ivory transition-opacity",
            (pending || !draft.trim()) && "cursor-not-allowed opacity-60",
          )}
        >
          {pending ? "提交中……" : "提交回答"}
        </button>
        <button
          type="button"
          onClick={() => void cancel()}
          disabled={pending}
          className="shrink-0 rounded-full px-3 py-1.5 text-small text-warm hover:bg-sand"
        >
          不回答
        </button>
      </div>
      {error ? <div className="text-tiny text-brand">{error}</div> : null}
    </motion.form>
  )
}
