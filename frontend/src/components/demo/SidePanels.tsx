import { SectionTitle } from "@/components/demo/primitives"
import type { DemoState } from "@/lib/demo-state"
import { forgeSentence } from "@/lib/demo-view"

export function ScriptPanel() {
  return (
    <aside className="flex w-[15.625rem] shrink-0 flex-col gap-6 overflow-y-auto border-r border-line px-5 py-5">
      <div>
        <SectionTitle>剧本</SectionTitle>
        <div className="mt-3 rounded-md bg-ivory px-3 py-2.5 text-small leading-relaxed text-stone">
          剧本回合与"下一步"即将接入。现在可以在上方输入框自由提问。
        </div>
      </div>
      <div>
        <SectionTitle>技能库</SectionTitle>
        <div className="mt-3 text-small leading-relaxed text-stone">
          技能列表、版本和成功率即将接入。
        </div>
      </div>
    </aside>
  )
}

export function EvolutionPanel({ state }: { state: DemoState }) {
  const learned = state.requests
    .map((request, index) => ({ request, number: index + 1 }))
    .filter(({ request }) => request.forge !== null)
    .reverse()
  return (
    <aside className="flex w-[22.5rem] shrink-0 flex-col gap-4 overflow-y-auto border-l border-line px-5 py-5">
      <SectionTitle>技能进化</SectionTitle>
      {learned.length === 0 ? (
        <div className="text-small text-stone">还没有学习记录。从头想一遍并做对之后，系统会在这里学习。</div>
      ) : (
        <ul className="flex flex-col gap-3">
          {learned.map(({ request, number }) => (
            <li key={request.id} className="text-small leading-relaxed text-warm">
              <span className="text-tiny text-stone">第 {number} 条请求 · </span>
              {forgeSentence(request) || "学习结束"}
            </li>
          ))}
        </ul>
      )}
      <div className="text-tiny text-silver">版本时间线与差异即将接入。</div>
    </aside>
  )
}
