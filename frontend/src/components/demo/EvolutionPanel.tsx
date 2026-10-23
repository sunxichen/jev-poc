import { useState } from "react"

import { DiffDialog, FileDiffView, changedFiles } from "@/components/demo/DiffView"
import { InfoTip, SectionTitle } from "@/components/demo/primitives"
import { useSkillEvolution } from "@/hooks/useSkillLibrary"
import type { DemoState } from "@/lib/demo-state"
import { forgeSentence, formatPercent, formatSeconds, formatTokens } from "@/lib/demo-view"
import { forgeStages, latestUpgrade, type ForgeRun, type StageStatus } from "@/lib/evolution"
import type { HistoryEntry } from "@/lib/skills-api"
import { cn } from "@/lib/utils"

const OPERATION_LABELS: Record<ForgeRun["operation"], string> = { distill: "归纳", repair: "修复", merge: "合并" }

const STAGE_MARKS: Record<StageStatus, { mark: string; className: string }> = {
  ok: { mark: "✓", className: "text-brand" },
  failed: { mark: "✕", className: "text-warm" },
  running: { mark: "▸", className: "text-brand animate-pulse" },
  pending: { mark: "·", className: "text-silver" },
  skipped: { mark: "–", className: "text-silver" },
}

const HISTORY_LABELS: Record<HistoryEntry["kind"], string> = {
  admitted: "归纳入库",
  upgraded: "升级",
  rejected: "升级没通过",
  disabled: "停用",
}

/** 技能进化：这次学习的每一步、技能的版本时间线、最近两个版本的 diff，以及历次学习记录。 */
export function EvolutionPanel({ state, className }: { state: DemoState; className?: string }) {
  const runs = state.evolution.runs
  const run = runs.at(-1) ?? null
  const upgrade = latestUpgrade(state.evolution)
  const focus = focusedSkill(run) ?? upgrade?.name ?? null
  const { history, diff } = useSkillEvolution(state, focus)
  const [expanded, setExpanded] = useState(false)

  return (
    <aside className={cn("flex shrink-0 flex-col gap-5 overflow-y-auto border-l border-line px-5 py-5", className)}>
      <SectionTitle>技能进化</SectionTitle>
      {run ? <RunCard run={run} /> : (
        <div className="text-small leading-relaxed text-stone">
          还没有学习记录。从头想一遍并做对之后，系统会在这里学习。
        </div>
      )}

      {focus && history ? <Timeline name={focus} entries={history.history} current={history.version} /> : null}

      {focus && diff ? (
        <section className="flex flex-col gap-2">
          <div className="flex items-baseline justify-between">
            <SectionTitle>
              v{diff.from_version} → v{diff.to_version} 改了什么
            </SectionTitle>
            <button
              type="button"
              onClick={() => setExpanded(true)}
              className="text-tiny text-brand underline-offset-2 hover:underline"
            >
              放大查看
            </button>
          </div>
          {changedFiles(diff).map((file, i) =>
            i === 0 ? (
              <FileDiffView key={file.path} file={file} maxHeight="16rem" />
            ) : (
              <div key={file.path} className="text-tiny text-stone">
                另有改动：<span className="font-mono">{file.path}</span>
              </div>
            ),
          )}
          {expanded ? (
            <DiffDialog name={focus} from={diff.from_version} to={diff.to_version} onClose={() => setExpanded(false)} />
          ) : null}
        </section>
      ) : null}

      <LearningLog state={state} />
    </aside>
  )
}

function focusedSkill(run: ForgeRun | null): string | null {
  if (!run) return null
  if (run.result?.kind === "admitted" || run.result?.kind === "upgraded") return run.result.name
  return run.result?.name ?? run.target
}

function RunCard({ run }: { run: ForgeRun }) {
  const stages = forgeStages(run)
  const result = run.result
  return (
    <section className="flex flex-col gap-3 rounded-md bg-ivory px-3 py-3">
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-small text-ink">
          第 {run.requestNumber} 条请求 · {OPERATION_LABELS[run.operation]}
          {run.target && run.operation !== "distill" ? (
            <span className="font-mono text-tiny text-stone"> {run.target}</span>
          ) : null}
        </span>
        <span className={cn("shrink-0 text-tiny", run.status === "running" ? "animate-pulse text-brand" : "text-stone")}>
          {run.status === "running" ? "正在学习……" : "学习结束"}
        </span>
      </div>
      <ol className="flex flex-col gap-2">
        {stages.map((stage) => {
          const mark = STAGE_MARKS[stage.status]
          return (
            <li key={stage.id} className="flex gap-2">
              <span className={cn("w-3 shrink-0 text-center text-small", mark.className)}>{mark.mark}</span>
              <div className="min-w-0">
                <div className={cn("text-small", stage.status === "pending" || stage.status === "skipped" ? "text-stone" : "text-ink")}>
                  {stage.label}
                  {stage.id === "decide" && run.decisions.length > 0 ? (
                    <span className="ml-1.5">
                      <InfoTip>
                        {run.decisions
                          .map(
                            (d) =>
                              `${d.decisionId}：${d.picked ?? "—"}，把握 ${formatPercent(d.prob)}（阈值 ${formatPercent(d.threshold)}）${d.passed ? "" : "，没通过"}`,
                          )
                          .join("\n")}
                      </InfoTip>
                    </span>
                  ) : null}
                </div>
                {stage.detail ? (
                  <div className="text-tiny leading-relaxed break-words text-warm">{stage.detail}</div>
                ) : null}
              </div>
            </li>
          )
        })}
      </ol>
      {result?.kind === "upgraded" ? (
        <div className="flex flex-col gap-1 border-t border-line pt-2 text-tiny leading-relaxed text-warm">
          <div>
            <span className="text-stone">改动：</span>
            {result.changeSummary}
          </div>
          {result.pitfall ? (
            <div>
              <span className="text-stone">记进已知坑：</span>
              {result.pitfall}
            </div>
          ) : null}
          <div className="text-stone">回归用例增加到 {result.cases} 条</div>
        </div>
      ) : null}
      {run.status === "done" && run.learnMs !== null ? (
        <div className="text-tiny text-stone">
          学习用了 {formatSeconds(run.learnMs)}、{formatTokens(run.learnTokens ?? 0)} token（不计入单次成本）
        </div>
      ) : null}
    </section>
  )
}

function Timeline({ name, entries, current }: { name: string; entries: HistoryEntry[]; current: number }) {
  return (
    <section className="flex flex-col gap-2">
      <div className="flex items-baseline justify-between gap-2">
        <SectionTitle>版本时间线</SectionTitle>
        <span className="min-w-0 truncate font-mono text-tiny text-stone">{name}</span>
      </div>
      <ol className="flex flex-col">
        {entries.map((entry, i) => {
          const isVersion = entry.kind === "admitted" || entry.kind === "upgraded"
          const op = entry.operation === "merge" ? "合并" : entry.operation === "repair" ? "修复" : null
          const label = entry.kind === "upgraded" && op ? `${op}升级` : entry.kind === "rejected" && op ? `${op}没通过` : HISTORY_LABELS[entry.kind]
          return (
            <li key={i} className="flex gap-3">
              <div className="flex w-8 shrink-0 flex-col items-center">
                <span
                  className={cn(
                    "rounded-full px-1.5 py-px text-tiny",
                    isVersion && entry.version === current ? "bg-brand text-ivory" : isVersion ? "bg-tag text-brand" : "bg-sand text-stone",
                  )}
                >
                  v{entry.version}
                </span>
                {i < entries.length - 1 ? <span className="w-px flex-1 bg-line" /> : null}
              </div>
              <div className="min-w-0 pb-3">
                <div className="text-small text-ink">{label}</div>
                {entry.summary ? <div className="text-tiny leading-relaxed break-words text-warm">{entry.summary}</div> : null}
                {entry.source_trace ? <div className="font-mono text-tiny text-silver">{entry.source_trace}</div> : null}
              </div>
            </li>
          )
        })}
      </ol>
    </section>
  )
}

type LogItem =
  | { kind: "learned"; key: string; position: number; number: number; sentence: string }
  | { kind: "env"; key: string; position: number; title: string; changed: boolean }

/** 历次学习和环境变化，新的在上。 */
function LearningLog({ state }: { state: DemoState }) {
  const learned: LogItem[] = state.requests.flatMap((request, index) =>
    request.forge
      ? [{ kind: "learned" as const, key: request.id, position: index + 1, number: index + 1, sentence: forgeSentence(request) || "学习结束" }]
      : [],
  )
  // 环境变化排在它之前最后一条请求的后面
  const changes: LogItem[] = state.envChanges.map((change, i) => ({
    kind: "env" as const,
    key: `env-${i}`,
    position: change.afterRequests + 0.5,
    title: change.title,
    changed: change.changed,
  }))
  const items = [...learned, ...changes].sort((a, b) => b.position - a.position)
  if (items.length === 0) return null
  return (
    <section className="flex flex-col gap-2">
      <SectionTitle>学习记录</SectionTitle>
      <ul className="flex flex-col gap-2">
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
    </section>
  )
}
