import { MotionConfig } from "framer-motion"
import { useState } from "react"

import { ArchitectureView } from "@/components/architecture/ArchitectureView"
import { ClarificationPrompt } from "@/components/demo/ClarificationPrompt"
import { ConclusionBar } from "@/components/demo/ConclusionBar"
import { EvalPanel } from "@/components/demo/EvalPanel"
import { Lanes } from "@/components/demo/Lanes"
import { EvolutionPanel, ScriptPanel } from "@/components/demo/SidePanels"
import { TopBar } from "@/components/demo/TopBar"
import { useDemoStream } from "@/hooks/useDemoStream"
import { useEval } from "@/hooks/useEval"
import { useScript } from "@/hooks/useScript"
import { useViewportFitsRem } from "@/hooks/useViewportFitsRem"
import { submitRequest } from "@/lib/api"
import { currentRequest, sessionCost } from "@/lib/demo-view"
import { laneDone } from "@/lib/eval-view"
import { cn } from "@/lib/utils"
import { verdict } from "@/lib/verdict"

type View = "arch" | "demo" | "eval"

/** 剧本栏与技能进化栏取最小宽度（14 + 16rem）时，双通道至少还要留 38rem，否则技能进化收成抽屉。 */
const THREE_COLUMNS_REM = 68

export default function App() {
  const state = useDemoStream()
  const controls = useScript(state)
  const evals = useEval(state)
  const request = currentRequest(state)
  const [view, setView] = useState<View>("demo")
  const wide = useViewportFitsRem(THREE_COLUMNS_REM)
  const [drawerOpen, setDrawerOpen] = useState(false)
  const learning = state.evolution.runs.at(-1)?.status === "running"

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
          cost={sessionCost(state)}
        />
        <ConclusionBar conclusion={verdict(state)} />
        <nav className="flex items-center gap-1 border-b border-line px-5 py-1.5 text-small">
          <Tab active={view === "arch"} onClick={() => setView("arch")}>
            系统架构
          </Tab>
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
          {!wide && view === "demo" ? (
            <span className="ml-auto">
              <Tab active={drawerOpen} onClick={() => setDrawerOpen((open) => !open)}>
                技能进化 {drawerOpen ? "›" : "‹"}
                {learning ? <span className="ml-2 animate-pulse text-tiny text-brand">● 正在学习</span> : null}
              </Tab>
            </span>
          ) : null}
        </nav>
        {view === "demo" ? (
          <div className="relative flex min-h-0 flex-1">
            <ScriptPanel state={state} controls={controls} />
            <main className="@container min-w-0 flex-1 overflow-y-auto">
              <ClarificationPrompt state={state} controls={controls} />
              <Lanes state={state} request={request} />
            </main>
            {wide ? (
              <EvolutionPanel state={state} className="w-(--evolution-width)" />
            ) : drawerOpen ? (
              <EvolutionPanel
                state={state}
                className="absolute inset-y-0 right-0 z-30 w-[min(24rem,92vw)] bg-paper shadow-[-8px_0_24px_rgba(20,20,19,0.08)]"
              />
            ) : null}
          </div>
        ) : view === "eval" ? (
          <div className="flex min-h-0 flex-1">
            <EvalPanel controls={evals} />
          </div>
        ) : (
          <ArchitectureView />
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
