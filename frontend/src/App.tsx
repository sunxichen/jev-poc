import { MotionConfig } from "framer-motion"
import { useState } from "react"

import { ClarificationPrompt } from "@/components/demo/ClarificationPrompt"
import { ConclusionBar } from "@/components/demo/ConclusionBar"
import { EvalPanel } from "@/components/demo/EvalPanel"
import { Lanes } from "@/components/demo/Lanes"
import { EvolutionPanel, ScriptPanel } from "@/components/demo/SidePanels"
import { TopBar } from "@/components/demo/TopBar"
import { useDemoStream } from "@/hooks/useDemoStream"
import { useEval } from "@/hooks/useEval"
import { useScript } from "@/hooks/useScript"
import { submitRequest } from "@/lib/api"
import { currentRequest } from "@/lib/demo-view"
import { laneDone } from "@/lib/eval-view"
import { cn } from "@/lib/utils"
import { verdict } from "@/lib/verdict"

type View = "demo" | "eval"

export default function App() {
  const state = useDemoStream()
  const controls = useScript(state)
  const evals = useEval(state)
  const request = currentRequest(state)
  const [view, setView] = useState<View>("demo")

  return (
    <MotionConfig reducedMotion="user">
      <div className="flex h-screen flex-col overflow-hidden bg-paper text-ink">
        <TopBar
          busy={state.busy}
          connected={state.connected}
          onSubmit={submitRequest}
          fastPath={controls.switches?.fast_path ?? null}
          onToggleFastPath={() => void controls.toggleFastPath()}
          pruning={controls.switches?.pruning ?? null}
          onTogglePruning={() => void controls.togglePruning()}
        />
        <ConclusionBar conclusion={verdict(state)} />
        <nav className="flex items-center gap-1 border-b border-line px-5 py-1.5 text-small">
          <Tab active={view === "demo"} onClick={() => setView("demo")}>
            演示
          </Tab>
          <Tab active={view === "eval"} onClick={() => setView("eval")}>
            回合 6 · 后台评测
            {state.eval.status === "running" && state.eval.run ? (
              <span className="ml-2 text-tiny text-brand">
                ● {laneDone(state.eval, "fast")}/{state.eval.run.total} · {laneDone(state.eval, "baseline")}/{state.eval.run.total}
              </span>
            ) : null}
          </Tab>
        </nav>
        {view === "demo" ? (
          <div className="flex min-h-0 flex-1">
            <ScriptPanel state={state} controls={controls} />
            <main className="min-w-0 flex-1 overflow-y-auto">
              <ClarificationPrompt state={state} controls={controls} />
              <Lanes state={state} request={request} />
            </main>
            <EvolutionPanel state={state} />
          </div>
        ) : (
          <div className="flex min-h-0 flex-1">
            <EvalPanel controls={evals} />
          </div>
        )}
      </div>
    </MotionConfig>
  )
}

function Tab({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      className={cn("rounded-sm px-2.5 py-0.5", active ? "bg-tag text-brand" : "text-warm hover:bg-sand")}
    >
      {children}
    </button>
  )
}
