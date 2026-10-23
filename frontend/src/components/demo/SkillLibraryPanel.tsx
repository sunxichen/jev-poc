import { useState } from "react"

import { DiffDialog } from "@/components/demo/DiffView"
import { SectionTitle } from "@/components/demo/primitives"
import { SkillContentDialog } from "@/components/demo/SkillContentDialog"
import { useSkills } from "@/hooks/useSkillLibrary"
import type { DemoState } from "@/lib/demo-state"
import type { SkillStatus } from "@/lib/skills-api"
import { cn } from "@/lib/utils"

const STATUS_LABELS: Record<SkillStatus, string> = { active: "启用", candidate: "待验证", disabled: "停用" }

/** 技能库面板：每个技能的当前版本、状态、命中和成功次数；点开可以查看技能内容，有多个版本时可以查看 diff。 */
export function SkillLibraryPanel({ state }: { state: DemoState }) {
  const skills = useSkills(state)
  const [viewing, setViewing] = useState<string | null>(null)
  const [opened, setOpened] = useState<string | null>(null)

  return (
    <div>
      <div className="flex items-baseline justify-between">
        <SectionTitle>技能库</SectionTitle>
        {skills ? <span className="text-tiny text-stone">{skills.length} 个技能</span> : null}
      </div>
      {!skills || skills.length === 0 ? (
        <div className="mt-3 text-small leading-relaxed text-stone">
          还是空的。第一次做对一类任务后，学会的技能会出现在这里。
        </div>
      ) : (
        <ul className="mt-3 flex flex-col gap-2">
          {skills.map((skill) => (
            <li key={skill.name} className="rounded-md bg-ivory px-3 py-2" title={skill.when_to_use}>
              <div className="flex items-baseline justify-between gap-2">
                <button
                  type="button"
                  onClick={() => setOpened(skill.name)}
                  className="min-w-0 truncate text-left font-mono text-tiny text-ink underline-offset-2 hover:underline"
                >
                  {skill.name}
                </button>
                <span className="shrink-0 text-small text-brand">v{skill.version}</span>
              </div>
              <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-tiny text-stone">
                <span
                  className={cn(
                    "rounded-sm px-1.5 py-px",
                    skill.status === "active" ? "bg-tag text-brand" : "bg-sand text-warm",
                  )}
                >
                  {STATUS_LABELS[skill.status]}
                </span>
                <span>命中 {skill.matched}</span>
                <span>成功 {skill.succeeded}</span>
                {skill.needs_review ? <span className="text-warm">待复核</span> : null}
                <span className="ml-auto flex gap-2">
                  <button
                    type="button"
                    onClick={() => setOpened(skill.name)}
                    className="text-brand underline-offset-2 hover:underline"
                  >
                    查看内容
                  </button>
                  {skill.versions.length > 1 ? (
                    <button
                      type="button"
                      onClick={() => setViewing(skill.name)}
                      className="text-brand underline-offset-2 hover:underline"
                    >
                      查看 diff
                    </button>
                  ) : null}
                </span>
              </div>
            </li>
          ))}
        </ul>
      )}
      {viewing ? <DiffDialog name={viewing} onClose={() => setViewing(null)} /> : null}
      {opened ? <SkillContentDialog name={opened} onClose={() => setOpened(null)} /> : null}
    </div>
  )
}
