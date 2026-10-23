import { useEffect, useState } from "react"

import { FILE_LABELS } from "@/components/demo/DiffView"
import { SectionTitle } from "@/components/demo/primitives"
import { fetchSkillFiles, type SkillFiles } from "@/lib/skills-api"
import { cn } from "@/lib/utils"

const CHANGELOG = "CHANGELOG.md"

/** 先看说明（什么时候用、前提条件、已知坑），再看脚本、参数和用例。 */
const TAB_ORDER = ["SKILL.md", "run.py", "params.schema.json", "tests/cases.jsonl", CHANGELOG]

const TAB_LABELS: Record<string, string> = { ...FILE_LABELS, [CHANGELOG]: "变更记录" }

/** 回归用例一行一个 JSON，太长不好读：逐行缩进展开，解析不了的行原样保留。 */
function prettyJsonLines(text: string): string {
  return text
    .split("\n")
    .filter((line) => line.trim())
    .map((line) => {
      try {
        return JSON.stringify(JSON.parse(line), null, 2)
      } catch {
        return line
      }
    })
    .join("\n\n")
}

/** 全屏查看技能某个版本的全部文件原文（技能库里 versions/v<N>/ 的快照）。 */
export function SkillContentDialog({ name, onClose }: { name: string; onClose: () => void }) {
  const [version, setVersion] = useState<number | undefined>(undefined)
  const [skill, setSkill] = useState<SkillFiles | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [tab, setTab] = useState("SKILL.md")

  useEffect(() => {
    let live = true
    void fetchSkillFiles(name, version).then((result) => {
      if (!live) return
      if (result.ok) {
        setSkill(result.data)
        setError(null)
      } else setError(result.message)
    })
    return () => {
      live = false
    }
  }, [name, version])

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && onClose()
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [onClose])

  const contents: Record<string, string> = Object.fromEntries(
    (skill?.files ?? []).map((file) => [file.path, file.content]),
  )
  if (skill) contents[CHANGELOG] = skill.changelog
  const tabs = TAB_ORDER.filter((path) => path in contents)
  const content = tab.endsWith(".jsonl") ? prettyJsonLines(contents[tab] ?? "") : (contents[tab] ?? "")

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-ink/30 p-6"
      onClick={onClose}
      role="dialog"
      aria-label="技能内容"
    >
      <div
        className="flex h-full max-h-[48rem] w-full max-w-[64rem] flex-col gap-4 overflow-hidden rounded-md border border-line bg-paper px-6 py-5"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="flex flex-wrap items-baseline justify-between gap-4">
          <div className="flex min-w-0 flex-wrap items-baseline gap-3">
            <SectionTitle>技能内容</SectionTitle>
            <span className="font-mono text-small text-ink">{name}</span>
            {skill && skill.versions.length > 1 ? (
              <span className="flex items-center gap-1">
                {skill.versions.map((v) => (
                  <button
                    key={v}
                    type="button"
                    onClick={() => setVersion(v)}
                    className={cn(
                      "rounded-sm px-2 py-px text-small",
                      v === skill.version ? "bg-brand text-paper" : "text-brand hover:bg-tag",
                    )}
                  >
                    v{v}
                    {v === skill.current_version ? "（当前）" : ""}
                  </button>
                ))}
              </span>
            ) : skill ? (
              <span className="text-title text-brand">v{skill.version}</span>
            ) : null}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-full px-3 py-1 text-small text-warm hover:bg-sand"
          >
            关闭
          </button>
        </div>
        <div className="flex flex-wrap gap-1 border-b border-line">
          {tabs.map((path) => (
            <button
              key={path}
              type="button"
              onClick={() => setTab(path)}
              className={cn(
                "-mb-px border-b-2 px-3 py-1.5 text-small",
                path === tab ? "border-brand text-ink" : "border-transparent text-stone hover:text-warm",
              )}
            >
              {TAB_LABELS[path] ?? path}
              <span className="ml-1.5 font-mono text-tiny text-silver">{path}</span>
            </button>
          ))}
        </div>
        <div className="min-h-0 flex-1 overflow-auto rounded-sm bg-ivory">
          {error ? <div className="p-3 text-small text-stone">{error}</div> : null}
          {!skill && !error ? <div className="p-3 text-small text-stone">正在读取技能库……</div> : null}
          {skill ? (
            <pre
              className={cn(
                "p-3 font-mono text-tiny leading-relaxed text-ink",
                tab === "run.py" ? "whitespace-pre" : "whitespace-pre-wrap break-words",
              )}
            >
              {content || "（空）"}
            </pre>
          ) : null}
        </div>
        <div className="text-tiny text-silver">
          {tab === CHANGELOG
            ? "整个技能的变更记录（每次入库、升级、被拦下的升级、停用）。"
            : `来自技能库仓库里 v${skill?.version ?? "…"} 的快照（versions/v${skill?.version ?? "…"}/${tab}）。`}
        </div>
      </div>
    </div>
  )
}
