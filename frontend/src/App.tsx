import { MotionConfig } from "framer-motion"

import { ClarificationPrompt } from "@/components/demo/ClarificationPrompt"
import { ConclusionBar } from "@/components/demo/ConclusionBar"
import { Lanes } from "@/components/demo/Lanes"
import { EvolutionPanel, ScriptPanel } from "@/components/demo/SidePanels"
import { TopBar } from "@/components/demo/TopBar"
import { useDemoStream } from "@/hooks/useDemoStream"
import { useScript } from "@/hooks/useScript"
import { submitRequest } from "@/lib/api"
import { currentRequest } from "@/lib/demo-view"
import { verdict } from "@/lib/verdict"

export default function App() {
  const state = useDemoStream()
  const controls = useScript(state)
  const request = currentRequest(state)

  return (
    <MotionConfig reducedMotion="user">
      <div className="flex h-screen flex-col overflow-hidden bg-paper text-ink">
        <TopBar
          busy={state.busy}
          connected={state.connected}
          onSubmit={submitRequest}
          fastPath={controls.switches?.fast_path ?? null}
          onToggleFastPath={() => void controls.toggleFastPath()}
        />
        <ConclusionBar conclusion={verdict(state)} />
        <div className="flex min-h-0 flex-1">
          <ScriptPanel state={state} controls={controls} />
          <main className="min-w-0 flex-1 overflow-y-auto">
            <ClarificationPrompt state={state} controls={controls} />
            <Lanes state={state} request={request} />
          </main>
          <EvolutionPanel state={state} />
        </div>
      </div>
    </MotionConfig>
  )
}
