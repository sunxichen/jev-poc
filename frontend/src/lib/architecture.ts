/**
 * 系统架构页的内容：节点（标明是哪种"脑子"）、连线、Jev 判别点 D1–D7、演示回合路线和总结。
 * 组件只负责渲染和动画；这里的阈值须与 backend/habit_agent/decision/decisions.yaml 一致
 * （architecture.test.ts 读文件比对），问题文本取自后端组装问题的代码
 * （fast_path/questions.py、forge/gate.py、pruning.py）。
 *
 * 坐标是画布宽高的百分比：x、y 为节点中心，w 为节点宽度。
 */

export type Brain = "code" | "jev" | "llm"

export const BRAINS: Record<Brain, { label: string; short: string; text: string }> = {
  code: {
    label: "代码 / 规则",
    short: "代码",
    text: "能确定的事交给代码：规则预解析、事实提供器、技能脚本、Tool SDK、检查器、暂存与提交。",
  },
  jev: {
    label: "Jev 判别",
    short: "Jev",
    text: "只回答单选题（Choice）和是非题（Noul），给出校准过的概率，和每个判别点自己的阈值比较；不生成任何文本（ADR-0001）。",
  },
  llm: {
    label: "大模型生成",
    short: "大模型",
    text: "需要生成的才交给大模型：慢通道推理、开放参数生成、技能工坊写技能脚本和修复。",
  },
}

export const DECISION_IDS = ["D1", "D2", "D3", "D4", "D5", "D6", "D7"] as const
export type DecisionId = (typeof DECISION_IDS)[number]

export type NodeKind = "node" | "chip" | "user"

export interface ArchNode {
  id: string
  label: string
  sub: string
  /** 用户节点没有脑子。 */
  brain: Brain | null
  kind: NodeKind
  x: number
  y: number
  w: number
  decisions?: DecisionId[]
  detail: string[]
}

export interface Zone {
  id: "fast" | "loop" | "forge"
  label: string
  note: string
  /** 说明放在区域左上角标题旁，或右下角（标题旁有连线穿过时）。 */
  noteAt: "inline" | "bottom"
  x0: number
  y0: number
  x1: number
  y1: number
}

export type Side = "t" | "b" | "l" | "r"

export interface Anchor {
  /** 节点或区域的 id。 */
  node: string
  side: Side
  /** 沿这条边的位置，0–1，默认 0.5。 */
  at?: number
}

export type EdgeKind = "flow" | "fallback" | "learn" | "repair" | "loop"

export interface ArchEdge {
  id: string
  from: Anchor
  to: Anchor
  kind: EdgeKind
  /** 折线中段的位置（画布百分比）：横→竖→横时是 x，竖→横→竖时是 y。默认取两端中点。 */
  mid?: number
  /** 只在路线走到时才画出来。 */
  hidden?: boolean
  both?: boolean
  label?: { text: string; x: number; y: number }
}

export interface DecisionPoint {
  id: DecisionId
  name: string
  title: string
  node: string
  where: string
  primitive: "Choice" | "Noul" | "Choice / Noul"
  question: { en: string; zh: string }
  options?: string
  inputs: string[]
  ignores: string[]
  threshold: number
  /** 阈值比较的对象：胜出项概率、yes 概率，或 yes 低于阈值才算不通过（D7 移出）。 */
  measure: "winner" | "yes" | "winner_or_yes" | "yes_below"
  onFail: string
  /** 不通过时流程去哪个节点 / 区域；null 表示留在原地（只记录或保留原文）。 */
  failTo: string | null
  calibration?: string
  samples: { case: string; result: string }[]
}

// ---------------------------------------------------------------- 出处

/** 判别点实例里的概率取自这两本只读账本。 */
export const SAMPLE_SOURCE =
  "回合实例取自演示彩排账本 2026-10-24（runtime/demo-archive/20261024-120439），评测实例取自正式评测账本（runtime/evals/default-formal-20261022）"

/** 正式报告 backend/evals/reports/default-20261022.json，第 1 遍（50 条，HabitAgent vs 原 Agent Loop）。 */
export const REPORT = {
  source: "backend/evals/reports/default-20261022.json（第 1 遍，50 条，HabitAgent 对比原 Agent Loop）",
  cases: 50,
  hitRate: 0.8378,
  hitRateAfterColdStart: 0.9118,
  mismatchRate: 0,
  successRate: 1.0,
  baselineSuccessRate: 0.9459,
  trapsRejected: 8,
  traps: 8,
  /** 命中用例大模型 token 中位数 / 原 Agent Loop 同一批用例的中位数（270 / 9,261）。 */
  hitTokenRatio: 0.029154518950437316,
  hitLatencyRatio: 0.350865363002922,
  hitTokenRatioWithJev: 0.3704783500701868,
  hitMedianTokens: 270,
  hitMedianMs: 1561,
  hitMedianJevTokens: 3311,
  baselineHitMedianTokens: 9261,
  baselineHitMedianMs: 4449,
  /** 按大模型 token 算的学习投入回收点（report.json 的 comparison.break_even.llm_tokens）。 */
  breakEvenTokens: 11,
  forgeRuns: { admitted: 3, upgraded: 2, discarded: 1 },
} as const

// ---------------------------------------------------------------- 判别点

export const DECISIONS: Record<DecisionId, DecisionPoint> = {
  D1: {
    id: "D1",
    name: "skill.match",
    title: "技能匹配",
    node: "match",
    where: "快通道入口，和 D2 在同一次 Jev 调用里",
    primitive: "Choice",
    question: {
      en: "Which skill should handle the user's request in the state? Each option describes what a skill is for and what it is not for. Choose none-of-the-above when no skill fits the request…",
      zh: "该由哪个技能处理这条请求？每个选项写了技能适用和不适用的情况；都不合适时选「以上都不匹配」。缺个部门、月份不算不匹配，系统会反问。",
    },
    options: "每个启用技能的适用描述 + Not for 不适用描述；外加 none-of-the-above（以上都不匹配）",
    inputs: ["请求原文（≤2000 字）", "规则预解析结果（≤10 条）"],
    ignores: ["对话历史：匹配只看当前请求", "技能列表：已经作为选项传入"],
    threshold: 0.8,
    measure: "winner",
    onFail: "选中「以上都不匹配」（no_match）或胜出项把握不足（low_confidence）→ 回退到慢通道",
    failTo: "loop",
    samples: [
      { case: "回合 2「统计华南区8月的销售额，做成表格」", result: "department_monthly_metric 100% → 通过" },
      { case: "回合 3「对比华东和华南9月的销售额」", result: "以上都不匹配 97%（技能 3%）→ 回退" },
    ],
  },
  D2: {
    id: "D2",
    name: "skill.precondition",
    title: "前置检查",
    node: "match",
    where: "快通道入口，和 D1 同一次调用；所有启用技能的前置条件一起问",
    primitive: "Noul",
    question: {
      en: "Does the request concern at most one department, i.e. it does not compare or combine several departments?",
      zh: "请求是否最多只涉及一个部门（没有对比或合并多个部门）？",
    },
    options: "每条前置条件一个是非题（技能工坊归纳时用英文写下）。另一例：According to the facts, does data exist for the requested month?（根据环境事实，请求的月份有数据吗？）",
    inputs: ["请求原文", "规则预解析结果", "环境事实（事实提供器算好，≤20 条）"],
    ignores: ["原始工具输出：数字、日期的比较由代码算好写进事实（ADR-0006）"],
    threshold: 0.4,
    measure: "yes",
    onFail: "选中技能的任一前置条件 yes 低于阈值（precondition_failed）→ 回退到慢通道",
    failTo: "loop",
    calibration: "18 校准：0.70 → 0.40。请求没提到的条件 Jev 给 0.24–0.53，该拦的前置不满足用例都 ≤ 0.20。",
    samples: [
      { case: "回合 2 普通请求", result: "5 条前置条件 yes 97–99% → 通过" },
      { case: "回合 3 跨部门对比", result: "「最多一个部门？」yes 1% → 不通过" },
    ],
  },
  D3: {
    id: "D3",
    name: "param.enum",
    title: "枚举参数选择",
    node: "params",
    where: "参数填充第二段：规则解析之后、大模型生成之前",
    primitive: "Choice / Noul",
    question: {
      en: 'Which value of the skill parameter "department" does the user\'s request ask for?',
      zh: "请求要的是参数 department（部门）的哪个取值？",
    },
    options: "参数的取值（华东 / 华南 / 华北 / 华中 / 西南）+ not-stated（请求没说）；多选参数每个取值拆成一个是非题",
    inputs: ["请求原文", "参数说明（≤500 字）"],
    ignores: ["其他参数的取值：每个枚举参数单独判断"],
    threshold: 0.75,
    measure: "winner_or_yes",
    onFail: "把握不足 → 交给大模型生成；判为 not-stated 的必填参数 → 反问用户；反问后仍缺（param_missing）→ 回退",
    failTo: "ask",
    samples: [
      { case: "回合 2", result: "部门 华南 100%、指标 销售额 100%、格式 表格 100%" },
      { case: "回合 4「统计一下 9 月的销售额」", result: "部门 not-stated 100% → 反问" },
    ],
  },
  D4: {
    id: "D4",
    name: "result.verify",
    title: "结果确认",
    node: "verify",
    where: "快通道出口：技能脚本跑完、副作用提交之前",
    primitive: "Noul",
    question: {
      en: "A skill was run to handle the user's request. … Do this result and the staged side effects together completely satisfy what the user asked for?",
      zh: "技能已经跑完。这个结果连同暂存的副作用，是否完整满足用户的请求？",
    },
    inputs: ["请求原文", "技能名", "技能脚本返回的英文摘要", "暂存清单（待提交的副作用）"],
    ignores: ["技能脚本代码：只判断结果", "原始工具输出：摘要已概括"],
    threshold: 0.65,
    measure: "yes",
    onFail: "丢弃暂存清单（外部状态没变）→ 回退到慢通道（verify_failed），之后修复技能",
    failTo: "loop",
    calibration: "18 校准：0.60 → 0.65。判 fail 的快通道用例 yes 0.59，判 pass 的最低 0.72，取中间。",
    samples: [
      { case: "回合 2", result: "yes 84% → 提交" },
      { case: "评测第 6 条（S3 工单）", result: "yes 47% → 回退并修复出 v2" },
    ],
  },
  D5: {
    id: "D5",
    name: "trace.worth_distill",
    title: "值不值得学",
    node: "worth",
    where: "技能工坊入口：慢通道成功、检查器判 pass 之后",
    primitive: "Noul",
    question: {
      en: "Does this task belong to a type that will come up again and again, where the steps stay the same and only the parameters change from one request to the next?",
      zh: "这次任务是否会反复出现、步骤固定、只是参数不同？",
    },
    inputs: ["请求原文", "轨迹的工具调用序列（只留工具名和参数名）"],
    ignores: ["工具输出：具体数据会掩盖“只是参数不同”", "检查器结论：决策后端看不到"],
    threshold: 0.6,
    measure: "yes",
    onFail: "不归纳，只记录",
    failTo: null,
    samples: [{ case: "回合 1 冷启动", result: "yes 87% → 归纳" }],
  },
  D6: {
    id: "D6",
    name: "skill.dedup",
    title: "新建 / 合并 / 丢弃",
    node: "dedup",
    where: "技能工坊：D5 通过后，和已有技能比对（技能库为空时不问）",
    primitive: "Choice",
    question: {
      en: "The request in the state was just completed successfully with the listed tool calls. … How should the skill library handle this run?",
      zh: "这条请求刚被成功完成。技能库该怎么处理：新建技能、合并到已有技能，还是丢弃？",
    },
    options: "new（新建）+ merge:<技能>（每个启用技能一个）+ discard（已有技能原样就能处理）",
    inputs: ["请求原文", "工具调用序列", "每个启用技能的摘要：用途、不适用、参数取值、脚本调用的工具"],
    ignores: ["工具输出", "技能脚本代码：只摘出调用的工具名"],
    threshold: 0.7,
    measure: "winner",
    onFail: "默认新建并标记待人工复核；若 Jev 很确定不是新类型（new ≤ 30%），按胜出的合并或丢弃处理",
    failTo: "draft",
    samples: [
      { case: "评测第 2 条（S2 第一次）", result: "new 100% → 新建" },
      { case: "评测第 16 条（S3 已覆盖）", result: "discard 57%、merge 43%、new 0% → 丢弃" },
    ],
  },
  D7: {
    id: "D7",
    name: "tool.admission",
    title: "上下文入口裁剪",
    node: "prune",
    where: "慢通道工具返回处（「入口裁剪」开关，默认关闭）；输出超过 4000 字符才切块提问",
    primitive: "Noul",
    question: {
      en: "Is this chunk still needed to complete the task? Answer yes if it holds data, identifiers or details the task may rely on…",
      zh: "这一段工具输出对完成当前任务是否仍然需要？",
    },
    inputs: ["当前任务", "这次工具调用", "块的位置", "块内容（≤4000 字）"],
    ignores: ["对话历史", "其他块", "模型这一轮的思考"],
    threshold: 0.5,
    measure: "yes_below",
    onFail: "yes 低于阈值 → 这一块移出上下文、存档并留一行指针，大模型可用 expand 取回；含报错的行由代码强制保留",
    failTo: null,
    calibration: "18 校准：0.30 → 0.50。无关块 Jev 也给 0.30–0.64；任务需要的块都 ≥ 0.93。",
    samples: [{ case: "18 校准：orders 全表的行数据块", result: "yes 32–45% → 移出存档" }],
  },
}

export function thresholdText(d: DecisionPoint): string {
  const pct = `${Math.round(d.threshold * 100)}%`
  switch (d.measure) {
    case "winner":
      return `胜出项概率 ≥ ${pct}`
    case "yes":
      return `yes 概率 ≥ ${pct}`
    case "winner_or_yes":
      return `胜出项概率（多选为每个取值的 yes）≥ ${pct}`
    case "yes_below":
      return `yes 概率 < ${pct} 才移出`
  }
}

// ---------------------------------------------------------------- 画布

export const ZONES: Zone[] = [
  {
    id: "fast",
    label: "快通道 · 前置判别层",
    note: "包在 Agent Loop 外面",
    noteAt: "bottom",
    x0: 1,
    y0: 10.5,
    x1: 99,
    y1: 40,
  },
  {
    id: "loop",
    label: "慢通道 · 原有 Agent Loop",
    note: "原样保留，不改动",
    noteAt: "inline",
    x0: 30,
    y0: 45,
    x1: 84,
    y1: 71.5,
  },
  {
    id: "forge",
    label: "技能工坊 · 慢思考沉淀为快直觉",
    note: "PoC 同步执行（学完再接下一条）；真实部署可后台异步，不在用户等待路径上",
    noteAt: "inline",
    x0: 1,
    y0: 75.5,
    x1: 99,
    y1: 99.5,
  },
]

const W = 13.5
const FAST_Y = 24
const LOOP_Y = 60
const FORGE_Y = 90

export const NODES: ArchNode[] = [
  {
    id: "request",
    label: "用户请求",
    sub: "中文原文",
    brain: null,
    kind: "user",
    x: 9,
    y: 5,
    w: W,
    detail: ["请求和数据保持中文；送给 Jev 的问题和技能元数据用英文（ADR-0003）。"],
  },
  {
    id: "ask",
    label: "反问用户",
    sub: "补上缺的信息",
    brain: null,
    kind: "user",
    x: 41,
    y: 5,
    w: W,
    detail: [
      "必填参数缺失时问一次，比如「请问是哪个部门？」。",
      "回答拼到原请求后只重新填参数，已选中的技能不变（ADR-0010）。",
      "评测时由模拟用户按真实参数作答。",
    ],
  },
  {
    id: "reply",
    label: "结果给用户",
    sub: "两条通道同一个出口",
    brain: null,
    kind: "user",
    x: 89,
    y: 5,
    w: W,
    detail: ["快通道命中或慢通道完成，都从这里把结果交给用户。"],
  },
  {
    id: "preparse",
    label: "规则预解析",
    sub: "月份、目录、环境事实",
    brain: "code",
    kind: "node",
    x: 9,
    y: FAST_Y,
    w: W,
    detail: [
      "规则从请求里解析格式固定的信息：月份、文件夹名。",
      "事实提供器（每个场景手写、只读）算好环境事实，如「请求的月份晚于数据的最新月份」，写进状态的 facts（ADR-0006）。",
      "技能库为空时，快通道没有选项，直接交给慢通道。",
    ],
  },
  {
    id: "match",
    label: "D1 技能匹配",
    sub: "D2 前置检查 · 同一次调用",
    brain: "jev",
    kind: "node",
    x: 25,
    y: FAST_Y,
    w: W,
    decisions: ["D1", "D2"],
    detail: ["D1 和全部启用技能的 D2 前置条件放在同一次 Jev 调用里：多问几个问题几乎不增加耗时。"],
  },
  {
    id: "params",
    label: "参数填充",
    sub: "规则 → D3 → 大模型",
    brain: "jev",
    kind: "node",
    x: 41,
    y: FAST_Y,
    w: W,
    decisions: ["D3"],
    detail: [
      "① 规则解析：月份、目录（代码）。",
      "② D3：有固定取值的参数由 Jev 选（Jev）。",
      "③ 开放文本参数一次性交给便宜的大模型，输出 JSON（大模型）。",
      "缺必填参数 → 反问；schema 校验不过 → 回退（param_invalid）。",
      "界面上每个参数都标出来源：规则解析 / Jev 选择 / 模型生成。",
    ],
  },
  {
    id: "script",
    label: "技能脚本",
    sub: "副作用先进暂存清单",
    brain: "code",
    kind: "node",
    x: 57,
    y: FAST_Y,
    w: W,
    detail: [
      "在子进程沙箱里运行，只能经 Tool SDK 调工具，超时就终止（ADR-0007）。",
      "只读工具照常执行；改工单、发通知这类副作用只记进暂存清单，并向脚本返回成功（ADR-0004）。",
      "执行异常 → 丢弃暂存清单，回退（exec_error），之后修复技能。",
    ],
  },
  {
    id: "verify",
    label: "D4 结果确认",
    sub: "看摘要和暂存清单",
    brain: "jev",
    kind: "node",
    x: 73,
    y: FAST_Y,
    w: W,
    decisions: ["D4"],
    detail: ["D4 审的是“打算执行的方案”：先审方案再执行。"],
  },
  {
    id: "commit",
    label: "提交 · 返回",
    sub: "按清单执行副作用",
    brain: "code",
    kind: "node",
    x: 89,
    y: FAST_Y,
    w: W,
    detail: ["D4 通过后才按暂存清单真正执行副作用，然后返回结果，并更新技能的使用统计。"],
  },
  {
    id: "askLoop",
    label: "反问",
    sub: "ask_user",
    brain: "llm",
    kind: "chip",
    x: 35.5,
    y: LOOP_Y,
    w: 8.5,
    detail: ["慢通道也带反问工具：大模型发现缺信息时自己提问（ADR-0010），和快通道公平比较。"],
  },
  {
    id: "llm",
    label: "大模型推理",
    sub: "思考 → 调工具 → 观察",
    brain: "llm",
    kind: "node",
    x: 48.5,
    y: LOOP_Y,
    w: 13,
    detail: [
      "自写的薄 ReAct 循环（ADR-0009）：大模型一轮轮思考、调用工具、看结果，直到给出答案。",
      "全程记录轨迹：每次模型调用、工具调用与结果、最终答案。",
      "快通道不改动这个循环；接入公司 Harness 时，用它自己的循环替换这里，只保留三个挂载点：请求前、工具返回、任务结束后。",
    ],
  },
  {
    id: "prune",
    label: "D7 裁剪",
    sub: "工具返回处",
    brain: "jev",
    kind: "chip",
    x: 62,
    y: 64,
    w: 11,
    decisions: ["D7"],
    detail: ["可选开关，默认关闭。裁剪发生在内容进入上下文之前，不影响 prompt cache。"],
  },
  {
    id: "tools",
    label: "工具",
    sub: "Tool SDK · mock 环境",
    brain: "code",
    kind: "node",
    x: 75.5,
    y: LOOP_Y,
    w: 13,
    detail: [
      "慢通道的大模型和快通道的技能脚本调用同一套工具。",
      "慢通道是终点，副作用直接执行，不暂存。",
    ],
  },
  {
    id: "result",
    label: "结果 · 轨迹",
    sub: "检查器判卷",
    brain: "code",
    kind: "node",
    x: 91.5,
    y: LOOP_Y,
    w: 13,
    detail: [
      "结果交给用户；场景检查器判 pass 的轨迹才交给技能工坊学习。",
      "检查器只用于评测和工坊验证，决策后端看不到它的结论。",
    ],
  },
  {
    id: "library",
    label: "技能库",
    sub: "启用技能 = D1 的选项",
    brain: "code",
    kind: "node",
    x: 15,
    y: LOOP_Y,
    w: 13,
    detail: [
      "每个技能有说明（英文适用描述、不适用描述、前置条件）、参数定义、技能脚本和回归用例。",
      "每个技能库是独立的 git 仓库，入库和升级自动提交，可看版本 diff（ADR-0008）。",
      "最近 10 次失败率超过 30% 自动停用。",
    ],
  },
  {
    id: "worth",
    label: "D5 值不值得学",
    sub: "步骤固定、只是参数不同？",
    brain: "jev",
    kind: "node",
    x: 89,
    y: FORGE_Y,
    w: W,
    decisions: ["D5"],
    detail: ["不是什么都学：一次性的、步骤不固定的任务只记录。"],
  },
  {
    id: "dedup",
    label: "D6 去重",
    sub: "新建 / 合并 / 丢弃",
    brain: "jev",
    kind: "node",
    x: 73,
    y: FORGE_Y,
    w: W,
    decisions: ["D6"],
    detail: ["合并到已有技能时走升级流程（和修复一样受棘轮约束），技能库不会膨胀。"],
  },
  {
    id: "draft",
    label: "写技能",
    sub: "强模型 · 思考模式",
    brain: "llm",
    kind: "node",
    x: 57,
    y: FORGE_Y,
    w: W,
    detail: [
      "根据轨迹生成技能说明、参数定义、技能脚本和回归用例；适用描述、前置条件用英文。",
      "修复时输入当前脚本、失败上下文和新轨迹，要求最小改动，并在「已知坑」里记下原因。",
      "入库前做 AST 白名单检查，挡住 open、exec 等危险调用。",
    ],
  },
  {
    id: "replay",
    label: "重放验证",
    sub: "沙箱 + 检查器 + 回归用例",
    brain: "code",
    kind: "node",
    x: 41,
    y: FORGE_Y,
    w: W,
    detail: [
      "新技能：在沙箱里用原轨迹的参数重放，结果须通过检查器。",
      "新版本：必须通过全部回归用例 + 新轨迹用例。",
      "失败就带着错误重写，最多 2 次。",
    ],
  },
  {
    id: "admit",
    label: "入库 / 升级",
    sub: "棘轮：只收可验证的改进",
    brain: "code",
    kind: "node",
    x: 25,
    y: FORGE_Y,
    w: W,
    detail: [
      "新技能以 v1 入库；修复或合并通过后版本号 +1，旧版本存档，CHANGELOG 记录原因。",
      "棘轮：新版本验证不过，旧版本保持不变。",
    ],
  },
]

export const EDGES: ArchEdge[] = [
  { id: "in", from: { node: "request", side: "b" }, to: { node: "preparse", side: "t" }, kind: "flow" },
  { id: "toMatch", from: { node: "preparse", side: "r" }, to: { node: "match", side: "l" }, kind: "flow" },
  { id: "toParams", from: { node: "match", side: "r" }, to: { node: "params", side: "l" }, kind: "flow" },
  { id: "toScript", from: { node: "params", side: "r" }, to: { node: "script", side: "l" }, kind: "flow" },
  { id: "toVerify", from: { node: "script", side: "r" }, to: { node: "verify", side: "l" }, kind: "flow" },
  { id: "toCommit", from: { node: "verify", side: "r" }, to: { node: "commit", side: "l" }, kind: "flow" },
  { id: "toReply", from: { node: "commit", side: "t" }, to: { node: "reply", side: "b" }, kind: "flow" },
  {
    id: "askUser",
    from: { node: "params", side: "t" },
    to: { node: "ask", side: "b" },
    kind: "flow",
    both: true,
    label: { text: "缺参数时", x: 52, y: 7.5 },
  },
  {
    id: "fbMatch",
    from: { node: "match", side: "b", at: 0.75 },
    to: { node: "loop", side: "t", at: 0.8 },
    kind: "fallback",
    mid: 36,
    label: { text: "任一关不过 → 回退，慢通道从头做", x: 54, y: 38.2 },
  },
  { id: "fbParams", from: { node: "params", side: "b" }, to: { node: "loop", side: "t", at: 0.8 }, kind: "fallback", mid: 36 },
  { id: "fbScript", from: { node: "script", side: "b" }, to: { node: "loop", side: "t", at: 0.8 }, kind: "fallback", mid: 36 },
  { id: "fbVerify", from: { node: "verify", side: "b" }, to: { node: "loop", side: "t", at: 0.8 }, kind: "fallback", mid: 36 },
  {
    id: "skipEmpty",
    from: { node: "preparse", side: "b" },
    to: { node: "loop", side: "t", at: 0.8 },
    kind: "fallback",
    mid: 36,
    hidden: true,
  },
  { id: "callTool", from: { node: "llm", side: "r", at: 0.3 }, to: { node: "tools", side: "l", at: 0.3 }, kind: "loop" },
  { id: "toolReturn", from: { node: "tools", side: "l", at: 0.72 }, to: { node: "prune", side: "r" }, kind: "loop" },
  { id: "pruneReturn", from: { node: "prune", side: "l" }, to: { node: "llm", side: "r", at: 0.72 }, kind: "loop" },
  { id: "askLoop", from: { node: "llm", side: "l" }, to: { node: "askLoop", side: "r" }, kind: "loop", both: true },
  { id: "loopOut", from: { node: "loop", side: "r" }, to: { node: "result", side: "l" }, kind: "flow" },
  {
    id: "resultReply",
    from: { node: "result", side: "r", at: 0.3 },
    to: { node: "reply", side: "r" },
    kind: "flow",
    mid: 98.6,
  },
  {
    id: "toForge",
    from: { node: "result", side: "b", at: 0.7 },
    to: { node: "worth", side: "t" },
    kind: "learn",
    mid: 80,
    label: { text: "成功轨迹", x: 90.5, y: 73.5 },
  },
  { id: "worthDedup", from: { node: "worth", side: "l" }, to: { node: "dedup", side: "r" }, kind: "learn" },
  { id: "dedupDraft", from: { node: "dedup", side: "l" }, to: { node: "draft", side: "r" }, kind: "learn" },
  { id: "draftReplay", from: { node: "draft", side: "l" }, to: { node: "replay", side: "r" }, kind: "learn" },
  { id: "replayAdmit", from: { node: "replay", side: "l" }, to: { node: "admit", side: "r" }, kind: "learn" },
  {
    id: "repair",
    from: { node: "result", side: "b", at: 0.2 },
    to: { node: "draft", side: "t" },
    kind: "repair",
    mid: 79,
    hidden: true,
    label: { text: "修复：跳过 D5 / D6", x: 70, y: 77.6 },
  },
  {
    id: "admitLibrary",
    from: { node: "admit", side: "t" },
    to: { node: "library", side: "b", at: 0.6 },
    kind: "learn",
    mid: 74,
  },
  {
    id: "libraryMatch",
    from: { node: "library", side: "t", at: 0.6 },
    to: { node: "match", side: "b", at: 0.3 },
    kind: "learn",
    mid: 42.5,
    label: { text: "下次请求的选项", x: 7.5, y: 46 },
  },
]

/** 连线可以挂在节点上，也可以挂在区域上（慢通道整体）。 */
export function anchorIds(): Set<string> {
  return new Set([...NODES.map((n) => n.id), ...ZONES.map((z) => z.id)])
}

export function decisionsOf(node: ArchNode): DecisionPoint[] {
  return (node.decisions ?? []).map((id) => DECISIONS[id])
}

// ---------------------------------------------------------------- 路线

export interface StepOutcome {
  decision: DecisionId
  label: string
  /** 与阈值比较的概率；没有时只显示文字。 */
  prob?: number
  /** pass：快通道继续往下走；fail：在这里被拦下。 */
  tone: "pass" | "fail"
}

export interface RouteStep {
  node: string
  /** 走到这一步经过的连线。 */
  via?: string[]
  text: string
  outcome?: StepOutcome
}

export interface CostRow {
  label: string
  /** 大模型 token（输入 + 输出）。 */
  tokens: number
  ms: number
  kind: "fast" | "slow" | "forge"
}

export interface Route {
  id: string
  round: number
  title: string
  goal: string
  request: string
  steps: RouteStep[]
  cost: { rows: CostRow[]; note: string }
}

const pct = (ratio: number) => `${(ratio * 100).toFixed(1)}%`

export const ROUTES: Route[] = [
  {
    id: "cold",
    round: 1,
    title: "冷启动",
    goal: "技能库为空 → 从头想一遍 → 学习 → 重放验证 → 入库 v1",
    request: "统计华东区9月的销售额，做成表格",
    steps: [
      { node: "preparse", via: ["in"], text: "规则解析出月份 2026-09；事实提供器写下环境事实（数据最新到哪个月）。" },
      { node: "llm", via: ["skipEmpty"], text: "技能库还是空的，快通道没有选项，不问 Jev，直接交给慢通道。" },
      {
        node: "tools",
        via: ["callTool", "toolReturn", "pruneReturn"],
        text: "大模型一轮轮推理：摸表结构、写 SQL、导出表格，每一步都经 Tool SDK 调工具。",
      },
      { node: "result", via: ["loopOut", "resultReply"], text: "完成，检查器判 pass，留下完整轨迹，结果交给用户。" },
      {
        node: "worth",
        via: ["toForge"],
        text: "技能工坊同步开工。D5：这类任务步骤固定、只是参数不同，值得学。",
        outcome: { decision: "D5", label: "yes 87%", prob: 0.87, tone: "pass" },
      },
      { node: "dedup", via: ["worthDedup"], text: "技能库为空，没有可比对的技能，D6 不问，直接新建。" },
      {
        node: "draft",
        via: ["dedupDraft"],
        text: "强模型按轨迹写出技能：英文适用描述和前置条件、参数定义、技能脚本、回归用例。",
      },
      { node: "replay", via: ["draftReplay"], text: "沙箱里用原参数重放，检查器通过才算数。" },
      { node: "admit", via: ["replayAdmit"], text: "新技能 v1 入库（技能库是独立 git 仓库，自动提交）。" },
      { node: "library", via: ["admitLibrary"], text: "技能库多了一个启用的技能。" },
      {
        node: "match",
        via: ["libraryMatch"],
        text: "下一条同类请求的 D1 就有了选项：慢思考沉淀成了快直觉。",
      },
    ],
    cost: {
      rows: [
        { label: "这次从头想（评测第 1 条）", tokens: 11284, ms: 4378, kind: "slow" },
        { label: "学习一次（归纳 + 重放验证，一次性投入）", tokens: 14113, ms: 128617, kind: "forge" },
      ],
      note: `学习是一次性投入，单独记在学习账上。评测里按大模型 token 算，HabitAgent 请求账上的节省到第 ${REPORT.breakEvenTokens} 条收回学习投入，之后一直领先。`,
    },
  },
  {
    id: "hit",
    round: 2,
    title: "命中",
    goal: "同类请求 → 1 秒内认出技能 → 填参数 → 脚本跑完 → 确认 → 提交",
    request: "统计华南区8月的销售额，做成表格",
    steps: [
      { node: "preparse", via: ["in"], text: "规则解析出月份 2026-08，事实提供器确认数据里有 8 月。" },
      {
        node: "match",
        via: ["toMatch"],
        text: "一次 Jev 调用同时问 D1 和全部前置条件：认出 department_monthly_metric，5 条前置条件 yes 97–99%。",
        outcome: { decision: "D1", label: "技能 100%", prob: 1, tone: "pass" },
      },
      {
        node: "params",
        via: ["toParams"],
        text: "月份由规则解析；部门、指标、交付格式由 D3 选出（华南、销售额、表格，都是 100%）。全部填上，不用大模型。",
        outcome: { decision: "D3", label: "华南 100%", prob: 1, tone: "pass" },
      },
      { node: "script", via: ["toScript"], text: "技能脚本在沙箱里跑完，有副作用的调用只进暂存清单。" },
      {
        node: "verify",
        via: ["toVerify"],
        text: "D4 看请求、脚本摘要和暂存清单：结果满足请求。",
        outcome: { decision: "D4", label: "yes 84%", prob: 0.84, tone: "pass" },
      },
      { node: "commit", via: ["toCommit"], text: "按暂存清单提交副作用。" },
      { node: "reply", via: ["toReply"], text: "返回结果。整条快通道没有一次大模型调用，Agent Loop 完全没被唤起。" },
    ],
    cost: {
      rows: [
        { label: "命中（31 条中位）", tokens: REPORT.hitMedianTokens, ms: REPORT.hitMedianMs, kind: "fast" },
        { label: "慢通道（基线同一批中位）", tokens: REPORT.baselineHitMedianTokens, ms: REPORT.baselineHitMedianMs, kind: "slow" },
      ],
      note: `命中时大模型 token 约为慢通道的 ${pct(REPORT.hitTokenRatio)}，耗时约 ${pct(REPORT.hitLatencyRatio)}；另有约 ${REPORT.hitMedianJevTokens.toLocaleString("en-US")} 个 Jev 输入 token（单价低得多）。`,
    },
  },
  {
    id: "trap",
    round: 3,
    title: "陷阱被拦",
    goal: "措辞相似但不该用技能 → Jev 拒绝 → 回退慢通道 → 结果正确",
    request: "对比华东和华南9月的销售额，做成表格",
    steps: [
      { node: "preparse", via: ["in"], text: "请求看起来和学过的技能很像：同样的指标、同样的月份。" },
      {
        node: "match",
        via: ["toMatch"],
        text: "D1 选「以上都不匹配」97%（技能只有 3%）；D2「最多只涉及一个部门？」yes 只有 1%。两道关都拦下。",
        outcome: { decision: "D1", label: "技能 3%", prob: 0.03, tone: "fail" },
      },
      {
        node: "llm",
        via: ["fbMatch"],
        text: "回退原因 no_match。慢通道从头做，快通道没碰过任何外部状态。",
      },
      { node: "tools", via: ["callTool", "toolReturn", "pruneReturn"], text: "大模型自己查两个部门的数据、做对比表。" },
      {
        node: "result",
        via: ["loopOut", "resultReply"],
        text: `结果正确。对比请求没有检查器，不判卷也不学习。评测里陷阱 ${REPORT.trapsRejected}/${REPORT.traps} 被拦，误匹配 0。`,
      },
    ],
    cost: {
      rows: [
        { label: "陷阱回退后（8 条中位）", tokens: 12402, ms: 6121, kind: "slow" },
        { label: "基线慢通道（同一批中位）", tokens: 12149, ms: 5071, kind: "slow" },
      ],
      note: "多一次 Jev 判别（约 2,100 输入 token、0.3 秒），换来快通道不会乱用技能。",
    },
  },
  {
    id: "missing",
    round: 4,
    title: "缺参数反问",
    goal: "请求没说部门 → 反问 → 补上后仍凭经验直接办",
    request: "统计一下 9 月的销售额",
    steps: [
      { node: "preparse", via: ["in"], text: "规则解析出月份 2026-09，但请求没说是哪个部门。" },
      {
        node: "match",
        via: ["toMatch"],
        text: "D1 仍认出是同一类任务：缺部门不算不匹配。前置条件全部通过（最低 55% ≥ 40%）。",
        outcome: { decision: "D1", label: "技能 92%", prob: 0.92, tone: "pass" },
      },
      {
        node: "params",
        via: ["toParams"],
        text: "D3 判断请求没说部门（not-stated 100%），不让大模型瞎猜。",
        outcome: { decision: "D3", label: "没说部门 100%", tone: "pass" },
      },
      { node: "ask", via: ["askUser"], text: "系统反问：「请问是哪个部门？」演示者回答「华东区，做成表格」。" },
      {
        node: "params",
        via: ["askUser"],
        text: "回答拼到原请求后只重新填参数，技能不变：D3 选出部门和交付格式（100%）。",
        outcome: { decision: "D3", label: "部门 100%", prob: 1, tone: "pass" },
      },
      { node: "script", via: ["toScript"], text: "技能脚本照常执行。" },
      {
        node: "verify",
        via: ["toVerify"],
        text: "D4 确认结果满足请求。",
        outcome: { decision: "D4", label: "yes 85%", prob: 0.85, tone: "pass" },
      },
      { node: "commit", via: ["toCommit"], text: "按暂存清单提交副作用。" },
      { node: "reply", via: ["toReply"], text: "仍然凭经验办完。评测里 5 条缺参数用例有 4 条反问后命中。" },
    ],
    cost: {
      rows: [
        { label: "反问后命中（评测第 7 条）", tokens: 0, ms: 1297, kind: "fast" },
        { label: "基线慢通道（同一条）", tokens: 15725, ms: 6451, kind: "slow" },
      ],
      note: "耗时不含等用户回答的时间。缺参数用例命中时大模型 token 为 0–731。",
    },
  },
  {
    id: "evolve",
    round: 5,
    title: "环境变化 → 修复 v2",
    goal: "字段改名 → 脚本报错 → 回退 → 修复 → 回归通过 → v2 入库",
    request: "（先把 orders.amount 改名为 total_amount）统计华北区7月的销售额，做成表格",
    steps: [
      { node: "preparse", via: ["in"], text: "环境变了：订单表的 amount 字段改名为 total_amount。请求照常进来。" },
      {
        node: "match",
        via: ["toMatch"],
        text: "D1 认出技能，前置条件全过。",
        outcome: { decision: "D1", label: "技能 100%", prob: 1, tone: "pass" },
      },
      {
        node: "params",
        via: ["toParams"],
        text: "D3 填好华北、销售额、表格。",
        outcome: { decision: "D3", label: "华北 100%", prob: 1, tone: "pass" },
      },
      {
        node: "script",
        via: ["toScript"],
        text: "技能脚本 v1 还在查 amount 字段，报错（exec_error）。暂存清单丢弃，外部状态没变。",
      },
      {
        node: "llm",
        via: ["fbScript"],
        text: "回退到慢通道从头做：大模型重新摸表结构，发现字段改了名。",
      },
      { node: "tools", via: ["callTool", "toolReturn", "pruneReturn"], text: "用新字段查出结果。" },
      { node: "result", via: ["loopOut", "resultReply"], text: "完成并判 pass，结果交给用户。" },
      {
        node: "draft",
        via: ["repair"],
        text: "技能工坊修复：不问 D5 / D6，把失败上下文和新轨迹交给强模型，要求最小改动。",
      },
      {
        node: "replay",
        via: ["draftReplay"],
        text: "回归验证：新版本必须通过全部回归用例 + 新轨迹用例；任一不过就保持 v1（棘轮）。",
      },
      { node: "admit", via: ["replayAdmit"], text: "v2 入库，旧版本存档，CHANGELOG 记下原因，界面可看 diff。" },
      { node: "library", via: ["admitLibrary"], text: "技能库里 v2 取代 v1，成为 D1 的选项。" },
      {
        node: "match",
        via: ["libraryMatch"],
        text: "下一条同类请求（西南 8 月）直接用 v2 命中。",
      },
    ],
    cost: {
      rows: [
        { label: "报错回退（评测第 30 条）", tokens: 13949, ms: 6567, kind: "slow" },
        { label: "修复出 v2（一次性投入）", tokens: 18764, ms: 155364, kind: "forge" },
        { label: "之后命中 v2（第 31 条）", tokens: 0, ms: 1067, kind: "fast" },
      ],
      note: `评测中技能工坊共运行 6 次：入库 ${REPORT.forgeRuns.admitted}、升级 ${REPORT.forgeRuns.upgraded}、丢弃 ${REPORT.forgeRuns.discarded}；误匹配始终为 0。`,
    },
  },
]

/** 走到第 `index` 步时经过的节点和连线（前 index+1 步的并集）。 */
export function visitedUpTo(route: Route, index: number): { nodes: Set<string>; edges: Set<string> } {
  const nodes = new Set<string>()
  const edges = new Set<string>()
  route.steps.slice(0, Math.max(0, index + 1)).forEach((step) => {
    nodes.add(step.node)
    for (const edge of step.via ?? []) edges.add(edge)
  })
  return { nodes, edges }
}

// ---------------------------------------------------------------- 总结

export const SUMMARY: { title: string; text: string }[] = [
  {
    title: "快慢双通道 Harness",
    text: "快通道是包在原有 Agent Loop 外面的前置判别层，Loop 本身不改动；任何一关不过都回退到慢通道从头做，最坏情况就是原来的流程。",
  },
  {
    title: "Jev 只做判别，阈值逐点校准",
    text: "7 个判别点都写成单选题或是非题，问题用英文；概率和各自校准过的阈值比较，每次判定写进账本，可回放、可扫描阈值。",
  },
  {
    title: "技能自动沉淀与修复",
    text: "成功轨迹经 D5 / D6 归纳成技能，重放验证通过才入库；技能出错后修复出新版本，回归用例全过才升级（棘轮）。",
  },
  {
    title: "暂存副作用，回退永远干净",
    text: "快通道的副作用先进暂存清单，D4 通过才提交，否则丢弃；回退时外部状态从未被改动，不会重复派单或通知。",
  },
  {
    title: "计量与评测",
    text: `50 条冻结评测集对比基线：命中率 ${pct(REPORT.hitRate)}、误匹配 0、成功率 100%（基线 ${pct(REPORT.baselineSuccessRate)}），命中时大模型 token 约为慢通道的 ${pct(REPORT.hitTokenRatio)}。`,
  },
]
