import { MotionConfig } from "framer-motion"

import { ConclusionBar } from "@/components/demo/ConclusionBar"
import { Lanes } from "@/components/demo/Lanes"
import { EvolutionPanel, ScriptPanel } from "@/components/demo/SidePanels"
import { TopBar } from "@/components/demo/TopBar"
import { useDemoStream } from "@/hooks/useDemoStream"
import { submitRequest } from "@/lib/api"
import { conclusion, currentRequest } from "@/lib/demo-view"

export default function App() {
  const state = useDemoStream()
  const request = currentRequest(state)

  return (
    <MotionConfig reducedMotion="user">
      <div className="flex h-screen flex-col overflow-hidden bg-paper text-ink">
        <TopBar busy={state.busy} connected={state.connected} onSubmit={submitRequest} />
        <ConclusionBar conclusion={conclusion(state)} />
        <div className="flex min-h-0 flex-1">
          <ScriptPanel />
          <main className="min-w-0 flex-1 overflow-y-auto">
            <Lanes state={state} request={request} />
          </main>
          <EvolutionPanel state={state} />
        </div>
      </div>
    </MotionConfig>
  )
}
