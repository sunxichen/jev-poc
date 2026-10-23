import { useEffect, useState } from "react"

import { SectionTitle } from "@/components/demo/primitives"
import { parseUnifiedDiff } from "@/lib/evolution"
import { fetchSkillDiff, type FileDiff, type SkillDiff } from "@/lib/skills-api"
import { cn } from "@/lib/utils"

export const FILE_LABELS: Record<string, string> = {
  "run.py": "技能脚本",
  "SKILL.md": "说明（含已知坑）",
  "params.schema.json": "参数定义",
  "tests/cases.jsonl": "回归用例",
}

/** 先看脚本，再看说明和用例。 */
const FILE_ORDER = ["run.py", "SKILL.md", "params.schema.json", "tests/cases.jsonl"]

export function changedFiles(diff: SkillDiff): FileDiff[] {
  return diff.files
    .filter((file) => file.changed)
    .sort((a, b) => FILE_ORDER.indexOf(a.path) - FILE_ORDER.indexOf(b.path))
}

const LINE_STYLES = {
  file: "hidden",
  hunk: "text-silver",
  add: "bg-tag text-brand",
  del: "bg-sand text-stone",
  context: "text-olive",
} as const

export function FileDiffView({ file, maxHeight }: { file: FileDiff; maxHeight?: string }) {
  const lines = parseUnifiedDiff(file.diff)
  const added = lines.filter((l) => l.kind === "add").length
  const removed = lines.filter((l) => l.kind === "del").length
  return (
    <div className="flex flex-col gap-1">
      <div className="flex items-baseline justify-between gap-2 text-tiny">
        <span className="text-warm">
          {FILE_LABELS[file.path] ?? file.path} <span className="font-mono text-silver">{file.path}</span>
        </span>
        <span className="shrink-0 font-mono text-stone">
          +{added} −{removed}
        </span>
      </div>
      <pre
        className="overflow-auto rounded-sm bg-ivory py-1 font-mono text-tiny leading-relaxed"
        style={maxHeight ? { maxHeight } : undefined}
      >
        {lines.map((line, i) => (
          <div key={i} className={cn("px-2 whitespace-pre", LINE_STYLES[line.kind])}>
            {line.text || " "}
          </div>
        ))}
      </pre>
    </div>
  )
}

/** 全屏查看两个版本之间的 diff（技能库仓库里两个版本快照的比较）。 */
export function DiffDialog({
  name,
  from,
  to,
  onClose,
}: {
  name: string
  from?: number
  to?: number
  onClose: () => void
}) {
  const [diff, setDiff] = useState<SkillDiff | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let live = true
    void fetchSkillDiff(name, from, to).then((result) => {
      if (!live) return
      if (result.ok) setDiff(result.data)
      else setError(result.message)
    })
    return () => {
      live = false
    }
  }, [name, from, to])

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && onClose()
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [onClose])

  const files = diff ? changedFiles(diff) : []
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-ink/30 p-6"
      onClick={onClose}
      role="dialog"
      aria-label="版本差异"
    >
      <div
        className="flex max-h-full w-full max-w-[64rem] flex-col gap-4 overflow-hidden rounded-md border border-line bg-paper px-6 py-5"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="flex items-baseline justify-between gap-4">
          <div className="flex items-baseline gap-3">
            <SectionTitle>版本差异</SectionTitle>
            <span className="font-mono text-small text-ink">{name}</span>
            {diff ? (
              <span className="text-title text-brand">
                v{diff.from_version} → v{diff.to_version}
              </span>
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
        <div className="flex min-h-0 flex-col gap-4 overflow-y-auto">
          {error ? <div className="text-small text-stone">{error}</div> : null}
          {!diff && !error ? <div className="text-small text-stone">正在读取技能库……</div> : null}
          {diff && files.length === 0 ? <div className="text-small text-stone">两个版本内容相同。</div> : null}
          {files.map((file) => (
            <FileDiffView key={file.path} file={file} />
          ))}
        </div>
        <div className="text-tiny text-silver">来自技能库仓库里两个版本的快照（versions/v{diff?.from_version ?? "…"} 与 v{diff?.to_version ?? "…"}）。</div>
      </div>
    </div>
  )
}
