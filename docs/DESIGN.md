# 快慢双通道 Agent PoC 设计文档

> 工作代号：HabitAgent（习惯化 Agent，暂定）
> 文档用途：新 PoC 项目的起始参考文件，开发阶段以此为准，变更请同步更新本文档。
> 状态：设计稿 v0.2（2026-10-20，经 grilling 讨论修订，见"v0.2 变更摘要"）
> 术语以仓库根目录 `CONTEXT.md` 为准；关键决策记录在 `docs/adr/`。
> 相关文档：
> - `Jev-SystemOne决策模型调研.md`：Jev 是什么、能力边界、接入方式
> - `Jev-Agent应用场景BrainStorm.md`：社区用法、工程经验、踩坑记录

---

## v0.2 变更摘要

v0.2 在 v0.1 的基础上做了以下决定。正文中与此冲突的地方，以本节和对应 ADR 为准。

| 主题 | v0.2 决定 | ADR |
| --- | --- | --- |
| 交付物 | 演示与评测并重，按第 18 节 3 周里程碑推进 | — |
| 决策后端 | TypeSafe 官方 API + `typesafe-sdk`，固定 `jev-1.14.0`；大模型模拟打分仅作降级 | 0002 |
| Jev 语言 | 决策问题、criteria、适用描述、不适用描述、前置条件用英文；请求与数据保持中文 | 0003 |
| 大模型 | DeepSeek，OpenAI 兼容接口；慢通道与参数填充用对话模型，技能工坊用思考模型 | — |
| 场景 | S1、S2、S3 全做，场景以插件形式接入 | — |
| 副作用 | 快通道暂存副作用，D4 通过后提交，否则丢弃再回退 | 0004 |
| 技能工坊 | 同步运行：学完再处理下一条请求；技能进化作为演示亮点 | 0005 |
| 环境事实 | 每个场景手写只读的事实提供器，所有 D2 共用 | 0006 |
| 沙箱 | 子进程 + stdio JSON 代理 Tool SDK + 超时终止 + 入库前 AST 白名单 | 0007 |
| 技能库 git | 代码一个仓库；每个运行时技能库各自是独立 git 仓库 | 0008 |
| 慢通道 | 自写薄 ReAct 循环 | 0009 |
| 反问 | 慢通道也有反问工具；评测时由模拟用户按真实参数作答，只重新填参数 | 0010 |
| UI | FastAPI + SSE；React + Vite + TS + Tailwind + shadcn/ui + Framer Motion + Recharts；kami 视觉风格；文案通俗；剧本驱动、真实执行 | 0011 |
| 成本口径 | 同时报告单次成本、含技能工坊的总账和回本点 | — |
| 评测集 | 50 条，S1/S2/S3 = 20/15/15 交错；普通 64%、陷阱 16%、缺参数 10%、前置不满足 10%；第 30 条前注入一次环境变化；固定种子，冻结为文件 | — |
| 测试 | 三层：Fake 后端（默认）、录制回放、`-m live` 线上冒烟；效果由评测回答 | — |
| 工具链 | Python 3.12 + uv + ruff + pyright + pytest；pnpm + Vite；`backend/` + `frontend/`；`make dev` | — |

## 1. 一句话说明

同一类任务第一次由大模型完整执行（慢思考），系统把成功的执行过程沉淀为带参数的脚本；之后同类请求由 Jev 快速判断能否复用脚本（快决策），命中则直接执行脚本，不命中或出错就退回大模型。**Agent 越用越快、越用越省，成功率不下降。**

## 2. 目标与非目标

### 2.1 PoC 要证明的三件事

1. **省**：同类任务命中快通道后，token 消耗和执行时间大幅下降。
2. **稳**：快通道不会乱用脚本。相似但不同的请求会被拒绝匹配，出错会自动回退，整体成功率不低于纯大模型基线。
3. **会成长**：技能库从空开始，随使用自动增加、修复、升级版本，并有准入验证和版本记录。

### 2.2 非目标（PoC 阶段不做）

- 不用 Jev 在主循环里选工具。开放任务的多步工具调用继续交给大模型。
- 不用 Jev 生成任何文本（摘要、参数值、脚本、技能说明）。Jev 只做选择、打分、是非判断。
- 不做在线强化学习，不改模型参数。
- 不接入真实业务系统和真实数据，全部使用 mock 环境。
- 不做多用户共享技能库、权限体系、PII 脱敏（列入后续阶段）。
- 不追求通用 skill 归纳能力，只覆盖 2 到 3 类预设场景。

### 2.3 验收目标（初始值，开发中根据实测调整）

在冷启动后的 50 条生成请求上，对比"快通道开启"与"快通道关闭（基线）"：

| 指标 | 目标 |
| --- | --- |
| 同类请求快通道命中率 | ≥ 60% |
| 误匹配率（走了快通道但结果错误，或本不该匹配） | ≤ 2% |
| 整体成功率 | 快通道开启 ≥ 基线 |
| 命中请求的中位耗时 | ≤ 慢通道的 20% |
| 命中请求的 token 消耗 | ≤ 慢通道的 15% |
| 陷阱请求（相似但不同）被正确拒绝的比例 | ≥ 90% |

## 3. 设计原则

1. **Jev 只做选择题。** 所有 Jev 调用都必须能写成 Choice（从选项里选一个）、Score（按等级打分）或 Noul（是/否概率）。写不成这三种的判断，交给代码或大模型。
2. **规则兜底（rules are the floor）。** 能用代码确定的事（参数格式、日期比较、schema 校验、危险操作拦截）先用代码做，Jev 只做代码做不了的语义判断。Jev 不擅长数字和日期，这类结论由代码算好后放进 state。
3. **每一层都能回退。** 快通道任何一步失败、置信度不够、校验不通过，都退回慢通道。最坏情况就是现有流程。
4. **没通过验证的技能不能入库。** 新技能和新版本必须通过重放验证与回归测试，只保留可验证的改进（ratchet 机制）。
5. **决策点先影子运行再生效。** 每个决策点支持 `active` / `shadow` / `off` 三态。`shadow` 表示判定并记录但不影响流程，用于校准阈值。
6. **一切决策可追溯。** 所有 Jev 调用、阈值、结果写入决策账本，可回放、可统计。
7. **决策后端可替换。** 通过统一接口接入 Jev，后端可切换为 TypeSafe 官方 API、OpenRouter、自部署 Kev，或在不可用时退化为大模型打分。
8. **核心逻辑做成中间件。** 快慢通道以 Harness 中间件形式实现，演示界面单独开发，PoC 通过后可直接接入公司 Harness。

## 4. 总体架构

```
                         ┌──────────────────────────────────────────────┐
  用户请求 ─────────────▶│  HabitAgent 中间件                            │
                         │                                              │
                         │  ① 快通道 FastPath（System 1）               │
                         │     D1 技能匹配 ──▶ D2 前置检查              │
                         │        │ 不命中/低置信            │ 通过      │
                         │        │                          ▼          │
                         │        │                 参数填充（规则→Jev→  │
                         │        │                 生成模型→schema校验）│
                         │        │                          ▼          │
                         │        │                 沙箱执行脚本         │
                         │        │                          ▼          │
                         │        │                 D4 结果确认          │
                         │        │                    │ 失败  │ 通过   │
                         │        ▼                    ▼       ▼        │
                         │  ② 慢通道 SlowPath（System 2）    返回结果   │
                         │     大模型 Agent Loop + 工具                 │
                         │        │ 产出轨迹 trace                      │
                         │        ▼                                     │
                         │  ③ 技能工坊 SkillForge（后台异步）           │
                         │     D5 是否值得归纳 → D6 新建/合并/丢弃      │
                         │     → 大模型写脚本 → 重放验证 → 入库/修复    │
                         │                                              │
                         │  横切：DecisionClient │ Ledger │ Metrics     │
                         │        Tool SDK（mock 环境）│ 事件总线 → UI  │
                         └──────────────────────────────────────────────┘
```

### 4.1 组件清单

| 组件 | 职责 |
| --- | --- |
| `FastPath` | 技能匹配、前置检查、参数填充、脚本执行、结果确认、失败回退 |
| `SlowPath` | 大模型 ReAct 循环，调用工具完成任务，输出结构化轨迹 |
| `SkillForge` | 从轨迹归纳脚本、去重合并、重放验证、版本管理、失败修复 |
| `SkillLibrary` | 技能目录的读写、版本、统计、启用/禁用 |
| `ParamFiller` | 三段式参数填充与校验 |
| `DecisionClient` | Jev 调用的统一抽象，屏蔽后端差异，支持批量提问 |
| `Ledger` | 决策账本，记录所有决策及其上下文 |
| `Metrics` | token、耗时、路径、成功率统计，支持基线对比 |
| `ToolSDK` | 统一工具接口，慢通道的大模型和快通道的脚本调用同一套工具 |
| `MockEnv` | mock 工具、mock 数据、场景定义、任务生成器、结果检查器 |
| `EventBus` | 中间件向 UI 推送实时事件（步骤、决策、计量） |
| `UI` | 演示界面 |

## 5. 请求处理主流程

### 5.1 快通道

```
1. 收到请求 request
2. 预处理：规则解析出可确定的结构化信息（日期、编号等），放入 state
3. 若技能库为空 → 直接进入慢通道
4. [一次 Jev 调用，批量提问]
     D1 技能匹配：Choice(选项 = 所有启用技能的 when_to_use + "都不匹配")
     D2 前置检查：对概率最高的前 K 个候选（K≤3），各自的前置条件 Noul
   说明：Jev 一次查询内并行评估多个问题，增加问题几乎不增加延迟，
         所以 D1 和候选的 D2 放在同一次调用里，省一次网络往返。
5. 若 D1 选中"都不匹配"，或胜出项概率 < 阈值 → 慢通道
6. 若选中技能的任一前置条件 yes 概率 < 阈值 → 慢通道（账本记录原因）
7. 参数填充（见第 7 节）；必填参数缺失 → 反问用户或进入慢通道（可配置）
8. 沙箱执行 run.py（超时、工作目录隔离，只能通过 ToolSDK 访问工具）
9. 执行异常 → 慢通道，并把"失败上下文"交给 SkillForge 修复
10. D4 结果确认：Noul("该结果是否满足用户请求？")
    低于阈值 → 慢通道；通过 → 返回结果，更新技能统计
```

快通道的 Jev 调用次数：通常 3 次（步骤 4、参数枚举选择 D3、结果确认 D4 各一次）；开启 7.3 的合并调用后可降为 2 次。托管 API 单次网络耗时约 250ms，快通道决策总耗时目标 < 1 秒。

### 5.2 慢通道

```
1. 大模型 ReAct 循环：思考 → 调用工具 → 观察 → … → 最终答案
2. 可选：工具输出入口裁剪（第 11 节），对长输出按块判断保留或存档
3. 全程记录轨迹 trace（JSONL，格式见 9.1）
4. 结束后由结果检查器（mock 环境自带）或用户确认判定成功与否
5. 成功的轨迹异步投递给 SkillForge
```

### 5.3 回退的语义

- 从快通道回退到慢通道时，慢通道**从头开始**执行，不复用快通道的半成品，避免状态污染。
- 回退原因写入账本：`no_match` / `low_confidence` / `precondition_failed` / `param_missing` / `param_invalid` / `exec_error` / `verify_failed`。
- 快通道中有副作用的工具调用只写入暂存清单，不真正执行。D4 判断的是"将要执行的副作用清单"，通过后才提交；不通过或执行异常时丢弃清单再回退，因此回退时外部状态从未被改动（ADR-0004）。慢通道不暂存。

## 6. 决策点清单

阈值规则：
- Choice 用**胜出项概率**做门槛，不用 `confidence` 字段。`confidence` 的含义会随后端和选项数量变化。
- Noul 没有 `confidence`，直接用 yes 概率做门槛。
- 每个决策点单独校准阈值，不在不同决策点、不同模型版本之间共用。生产环境固定模型版本，不用 latest 别名。
- 下表阈值为初始值，开发期通过影子运行和账本回放校准。

| ID | 名称 | 位置 | 类型 | 问题 / 选项 | 输入（frame） | 初始阈值 | 不通过时 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| D1 | `skill.match` | 快通道入口 | Choice | 选项：各技能的 `when_to_use` 描述 + "以上都不匹配" | 用户请求原文、规则预解析结果 | 胜出项概率 ≥ 0.80 | 慢通道 |
| D2 | `skill.precondition` | 快通道入口 | Noul（每个条件一个） | 技能 SKILL.md 里声明的前置条件，如"请求是否只涉及单个部门？" | 用户请求、规则预解析结果、必要的环境事实（由代码查好后放入） | yes ≥ 0.70 | 慢通道 |
| D3 | `param.enum` | 参数填充 | Choice（每个枚举参数一个） | 选项：该参数的可选值（≤255，超出用两段式） | 用户请求、参数说明 | 胜出项概率 ≥ 0.75 | 交给生成模型或反问 |
| D4 | `result.verify` | 快通道出口 | Noul | "该结果是否完整满足用户请求？" | 用户请求、技能名、技能脚本返回的 `summary`、暂存清单（待提交的副作用） | yes ≥ 0.60 | 慢通道 |
| D5 | `trace.worth_distill` | 技能工坊入口 | Noul | "这次任务是否属于会反复出现、步骤固定、只是参数不同的类型？" | 用户请求、轨迹的工具调用序列（只保留工具名和参数名） | yes ≥ 0.60 | 不归纳，仅记录 |
| D6 | `skill.dedup` | 技能工坊 | Choice | 选项："新建技能" + "合并到 <技能X>"（每个相似技能一个）+ "丢弃" | 新轨迹的请求与工具序列、候选技能的 when_to_use | 胜出项概率 ≥ 0.70 | 默认新建，并标记待人工复核 |
| D7 | `tool.admission`（可选） | 慢通道工具返回 | Noul（按块） | "这一段对完成当前任务是否仍然需要？" | 当前任务目标、该输出块 | yes < 0.30 才移出 | 保留原文 |

D7 属于"上下文入口裁剪"开关，默认关闭，详见第 11 节。

### 6.1 State / Frame 约定

参考 JevLoop 的 `DECISION.md` 做法：每个决策点在配置中声明**能看哪些字段、每个字段截断多少、故意不看什么及原因**。PoC 阶段用 YAML 配置即可，不做编译器，但要求：

- 每个决策点的 frame 写在 `config/decisions.yaml` 中，代码按 frame 组装 state，不允许"把整个上下文塞进去"。
- 数字、日期、金额的比较结论由代码算好，以自然语言事实的形式放入 state（如"请求中的月份为 2026-09，数据库最新数据到 2026-08"）。
- 这些环境事实由每个场景手写的**事实提供器**产出：每条请求运行一次，只读，结果放入 state 的 `facts` 字段，所有技能的 D2 共用（ADR-0006）。
- 送给 Jev 的 instructions、criteria、技能元数据用英文；请求原文和数据保持中文（ADR-0003）。

```yaml
# config/decisions.yaml 示例
skill.match:
  mode: active            # active | shadow | off
  primitive: choice
  threshold: 0.80
  frame:
    include:
      request: {max_chars: 2000}
      parsed_facts: {max_items: 10}
      skills: {field: when_to_use, max_chars_each: 300}
    exclude:
      - field: chat_history
        reason: 匹配只看当前请求，历史会引入无关相似度
```

## 7. 参数填充

Jev 不生成参数值。参数按类型分三段处理：

| 顺序 | 处理方式 | 适用参数 | 举例 |
| --- | --- | --- | --- |
| 1 | 规则解析 | 格式固定 | 日期、月份、编号、金额、邮箱 |
| 2 | Jev Choice（D3） | 有固定取值范围 | 部门、报表类型、工单分类、输出格式 |
| 3 | 生成模型 | 开放文本 | 标题、备注、搜索关键词 |

### 7.1 生成模型选择

- 使用当前可用的最便宜、最快的生成模型，配置项 `models.param_filler`。
- 调用时关闭深度思考，输入只有"用户请求 + 待填参数的 schema"，要求输出结构化 JSON，单次约 1k token。
- 若只有一个大模型可用，也可以直接用它。节省主要来自跳过多轮工具循环，不依赖模型变小。

### 7.2 校验与缺失处理

1. 所有参数填完后按 `params.schema.json` 做 JSON Schema 校验。
2. 必填参数缺失：根据配置 `fastpath.on_missing_param` 选择 `ask_user`（反问）或 `fallback`（进慢通道），默认 `ask_user`。回答拼接到原请求后，只重新填参数，已选中的技能不变。演示时由剧本预填回答，评测时由模拟用户按评测集的真实参数作答（ADR-0010）。慢通道同样有 `ask_user` 工具。
3. 校验失败：进慢通道，原因记为 `param_invalid`。

### 7.3 优化：与 D1 合并调用

当技能数量少、候选技能确定性高时，可以在步骤 4 的同一次 Jev 调用中，顺带提问 Top-1 候选的枚举参数（D3），省一次往返。由配置开关 `fastpath.batch_enum_with_match` 控制，默认关闭，第 2 周视延迟情况再开启。

### 7.4 界面展示

每个参数旁边标注来源：`规则解析` / `Jev 选择 (p=0.93)` / `模型生成`，让观众清楚 Jev 负责哪一部分。

## 8. 技能资产规范

### 8.1 目录结构

```
skills/
  monthly_dept_report/
    SKILL.md               # 给人和模型看的说明 + 结构化元数据（frontmatter）
    params.schema.json     # 参数定义（JSON Schema），每个参数标注 fill_by
    run.py                 # 确定性脚本，入口 run(params, sdk) -> result
    tests/
      cases.jsonl          # 回归用例：参数 + 期望输出（来自成功轨迹）
    meta.json              # 运行统计与状态（程序维护，不手改）
    versions/
      v1/ v2/ ...          # 历史版本快照
    CHANGELOG.md           # 每个版本的来源轨迹、改动原因、验证结果
```

技能库目录建议纳入 git，每次入库或升级自动提交，便于 diff 和回滚。

### 8.2 SKILL.md frontmatter

```markdown
---
name: monthly_dept_report
version: 2
when_to_use: 用户要求统计某个部门在某个月份的某项业务指标，并输出表格或图表
not_for: 跨多个部门的对比分析；需要预测或趋势推断的请求
preconditions:
  - 请求是否只涉及单个部门？
  - 请求的指标是否属于销售额、订单数、客单价之一？
status: active          # active | disabled | candidate
source_traces: [trace_0007, trace_0019]
---

## 做什么
……（大模型生成，人可读）

## 已知坑
……（从失败与修复中沉淀）
```

`when_to_use` 用于 D1 的选项描述，`preconditions` 用于 D2，`not_for` 一并放入 D1 选项描述以降低误匹配。

### 8.3 params.schema.json

```json
{
  "type": "object",
  "required": ["dept", "month", "metric"],
  "properties": {
    "dept":   {"type": "string", "enum": ["华东", "华南", "华北"], "x-fill-by": "jev_choice"},
    "month":  {"type": "string", "pattern": "^\\d{4}-\\d{2}$",   "x-fill-by": "rule"},
    "metric": {"type": "string", "enum": ["销售额", "订单数", "客单价"], "x-fill-by": "jev_choice"},
    "title":  {"type": "string", "x-fill-by": "llm"}
  }
}
```

### 8.4 run.py 约定

- 入口函数 `run(params: dict, sdk: ToolSDK) -> dict`，返回结构化结果。
- 只能通过 `sdk` 调用工具，不允许直接访问文件系统、网络或环境变量。
- 允许在脚本内调用模型完成单点子任务（例如单份文档的字段抽取），但**流程和步骤顺序由代码固定**，模型调用经 `sdk.llm()` 计量。
- 必须是确定性的：相同参数、相同环境，输出相同（模型子调用除外）。
- 执行在子进程中进行，限时（默认 60 秒），异常完整记录。子进程中的 `sdk` 是代理，每次调用经 stdio JSON 交给主进程执行；暂存清单和计量都在主进程（ADR-0007）。
- 返回值必须包含 `summary` 字段（几句英文要点），供 D4 使用。
- 不能"先写后读"：快通道中有副作用的调用被暂存，之后的读操作看不到它的效果（ADR-0004）。
- 入库前做 AST 静态检查：import 只允许白名单内的标准库模块，禁止 `open`、`exec`、`eval`、`__import__`。

### 8.5 meta.json

```json
{
  "status": "active",
  "current_version": 2,
  "stats": {"matched": 31, "succeeded": 29, "exec_error": 1, "verify_failed": 1,
            "last_used": "2026-10-28T10:12:00"},
  "utility": 0.91
}
```

- `utility` 初版用 `succeeded / matched` 的平滑值，后续可借鉴 D2Skill 的"用与不用的差值"。
- 淘汰规则：最近 N 次（默认 10）失败率 > 30% 自动 `disabled`，等待修复或人工处理。

## 9. 技能工坊（慢思考的沉淀侧）

### 9.1 轨迹格式（JSONL，每行一个事件）

```json
{"trace_id":"trace_0007","seq":0,"type":"request","content":"统计华东区9月的销售额，做成表格"}
{"trace_id":"trace_0007","seq":1,"type":"llm_call","model":"xxx","input_tokens":3120,"output_tokens":210,"cached_tokens":0,"latency_ms":2300}
{"trace_id":"trace_0007","seq":2,"type":"tool_call","tool":"describe_table","args":{"table":"orders"}}
{"trace_id":"trace_0007","seq":3,"type":"tool_result","tool":"describe_table","ok":true,"output_ref":"blob://...","output_chars":1840}
{"trace_id":"trace_0007","seq":9,"type":"final","content":{...},"checker":"pass"}
```

### 9.2 归纳流程（新建）

```
1. 触发：慢通道任务成功（检查器通过或用户确认）。技能工坊同步运行，处理完才接受下一条请求（ADR-0005）
2. D5：是否值得归纳 → 否则只记录
3. D6：与已有技能比对 → 新建 / 合并到 X / 丢弃
4. 大模型（强模型，可开深度思考）根据轨迹生成：
   SKILL.md、params.schema.json、run.py、tests/cases.jsonl（用原请求的参数和最终结果）
5. 重放验证：在沙箱中用原参数执行 run.py，结果需通过检查器
6. 通过 → 以 status=active、version=1 入库，git 提交，推送"新技能入库"事件
   失败 → 带上错误信息重试生成，最多 2 次；仍失败则丢弃并记录
```

### 9.3 合并与修复（升级版本）

触发来源：
- D6 判定"合并到 X"：新轨迹覆盖了 X 没覆盖的情况。
- 快通道执行异常或 D4 不通过后，慢通道成功完成了同一请求：说明脚本有缺陷。

流程：
```
1. 大模型输入：当前 run.py + SKILL.md + 失败上下文（若有）+ 新轨迹
   要求输出最小改动（diff 级），并在 SKILL.md「已知坑」中记录原因
2. 回归验证：新版本必须通过 tests/cases.jsonl 全部用例 + 新轨迹用例
3. 全部通过 → 版本号 +1，旧版本存入 versions/，CHANGELOG 记录
   任一失败 → 保持旧版本不变（ratchet），记录失败
```

### 9.4 批量归纳（扩展目标）

参考 Trace2Skill：同一技能积累 ≥ k 条（默认 5）新轨迹后，一次性分析这一批轨迹，并行提出修改建议，再合并成一个版本，而不是一条条顺序修改。PoC 第 3 周视进度实现。

## 10. 决策后端抽象 DecisionClient

```python
class DecisionClient(Protocol):
    def ask(self, state: dict, questions: list[Question]) -> list[Answer]: ...
    # 一次调用内批量提问，后端并行评估

@dataclass
class Question:
    id: str                      # 如 "D1.skill.match"
    primitive: Literal["choice", "score", "noul"]
    text: str
    options: list[str] | None    # choice 用
    levels: list[str] | None     # score 用，2-10 级，每级有文字描述

@dataclass
class Answer:
    id: str
    probs: dict[str, float]      # choice: 各选项概率；noul: {"yes": p}
    picked: str | None
    score: float | None
    raw: dict                    # 后端原始返回，写入账本
    latency_ms: int
```

后端实现（按优先级）：

| 后端 | 用途 | 说明 |
| --- | --- | --- |
| `TypeSafeBackend` | 默认 | 官方 API `POST https://api.typesafe.ai/v1/systemone`，`typesafe-sdk`，模型固定 `jev-1.14.0`，key 取自环境变量 `TYPESAFE_API_KEY`（ADR-0002） |
| `OpenRouterBackend` | 备选（PoC 不实现） | 仅在需要时补充 |
| `KevBackend` | 自部署 | Kev 兼容 `POST /v1/systemone`，用于数据不出域或低延迟场景 |
| `LLMJudgeBackend` | 降级 | 用大模型模拟打分，仅在 Jev 不可用时保证演示不中断，账本中标记 |

所有后端返回统一的 `Answer`，上层不感知后端差异。

## 11. 可选开关：上下文入口裁剪

用于展示"慢通道本身也能省"，默认关闭。

- 工具返回超过阈值（默认 4000 字符）时，按块切分，对每块调用 D7。
- yes 概率 < 0.30 的块移出上下文，存入本地存储，原位置保留一行指针：`[已存档 #blob_12：xxx 日志第 200-1800 行，可调用 expand(blob_12) 取回]`。
- 给慢通道大模型提供 `expand(blob_id)` 工具，误删可以取回。
- 规则兜底：包含 error、exception、traceback、fail 等关键词的行强制保留；完全重复的行用代码折叠，不调用 Jev。
- 裁剪发生在内容进入上下文之前，不影响 prompt cache。

## 12. 决策账本 Ledger

每次决策写一条记录（SQLite 或 JSONL）：

| 字段 | 说明 |
| --- | --- |
| `ts` / `request_id` / `trace_id` | 时间与关联 ID |
| `decision_id` | 如 `D1.skill.match` |
| `mode` | active / shadow |
| `backend` / `model_version` | 后端与固定的模型版本 |
| `state_hash` / `state_preview` | state 摘要（预览截断） |
| `question` / `options` | 问题与选项 |
| `probs` / `picked` | 结果 |
| `threshold` / `passed` | 当时生效的阈值与是否通过 |
| `latency_ms` | 耗时 |
| `outcome` | 事后回填：最终结果是否正确（用于校准） |

基于账本提供两个脚本：
- `ledger report`：各决策点的通过率、平均耗时、与最终结果的一致性。
- `ledger sweep <decision_id>`：在历史记录上扫描不同阈值下的误匹配率和命中率，用来选阈值。

## 13. Mock 环境与演示场景

公司真实场景确定前，先用三类通用场景。每类场景由"请求模板 + 参数采样器 + 参考解法 + 检查器"组成，**不依赖任何历史数据**。

### 13.1 场景

| 场景 | 示例请求 | mock 工具 | 参数 |
| --- | --- | --- | --- |
| S1 数据报表 | "统计华东区 9 月的销售额，做成表格" | `list_tables` `describe_table` `query_sql`（SQLite）`write_excel` `make_chart` | 部门（枚举）、月份（规则）、指标（枚举）、输出格式（枚举） |
| S2 文档字段抽取 | "把 contracts 文件夹里所有合同的甲方、金额、签订日期整理成表" | `list_files` `read_file` `write_csv` | 文档类型（枚举）、字段列表（枚举多选，拆成多个 Noul）、目录（规则） |
| S3 工单处理 | "把客服系统里待处理的退款类工单分派给二线组，并通知组长" | `list_tickets` `update_ticket` `send_notice`（有副作用） | 系统（枚举）、状态（枚举）、类别（枚举）、目标组（枚举） |

### 13.2 每类场景的特殊用例

| 类型 | 目的 | 例子（S1） |
| --- | --- | --- |
| 普通变体 | 测命中 | 换部门、换月份、换说法（由大模型改写请求措辞） |
| 陷阱 | 测拒绝匹配 | "对比华东和华南 9 月销售额"（跨部门，不满足前置条件）；"预测华东 10 月销售额"（属于 not_for） |
| 缺参数 | 测反问 | "统计一下 9 月的销售额"（缺部门） |
| 前置不满足 | 测代码事实 + D2 | 请求 11 月数据，但数据库只到 9 月 |
| 环境变化 | 测修复与版本升级 | 演示中把 `orders` 表的字段 `amount` 改名为 `total_amount` |

### 13.3 任务生成器与检查器

- 生成器：按模板采样参数 → 用大模型改写成自然语言请求（增加措辞多样性）→ 用参考解法在 mock 数据上算出期望输出。
- 检查器：比较实际输出与期望输出（数值容差、字段集合比较），返回 pass / fail 和原因。
- 批量模式：`eval run --set <评测集> --fastpath on|off`，输出逐条明细和汇总。

### 13.4 默认评测集

- 50 条，S1/S2/S3 = 20/15/15，三类交错排列；每个场景的前两条固定为普通变体，保证冷启动能学到技能。
- 用例类型：普通变体约 32 条（64%）、陷阱 8 条（16%）、缺参数 5 条（10%）、前置不满足 5 条（10%）。
- 第 30 条之前注入一次环境变化（S1 的 `amount` 改名为 `total_amount`）。
- 固定随机种子生成一次，冻结为 jsonl 文件纳入代码仓库；快通道组和基线组读同一份文件。默认每组跑 1 遍，最终报告可用 `--repeat 3`。

## 14. 演示界面

### 14.1 布局

```
┌──────────────────────────────────────────────────────────────────────┐
│ 请求输入框  [发送]   [模拟 50 次请求]   快通道 ☑   入口裁剪 ☐        │
├────────────────────────────────┬─────────────────────────────────────┤
│  快决策通道（Jev）              │  慢思考通道（大模型）                │
│  D1 技能匹配                    │  第 1 轮 思考…                      │
│    monthly_dept_report 0.94 ✔  │    调用 describe_table               │
│    都不匹配            0.04    │  第 2 轮 …                           │
│  D2 前置检查 ✔ ✔                │                                     │
│  参数：dept=华东 [Jev 0.97]     │                                     │
│        month=2026-09 [规则]     │                                     │
│  执行 run.py v2 … 1.8s ✔       │                                     │
│  D4 结果确认 0.88 ✔            │                                     │
├────────────────────────────────┴─────────────────────────────────────┤
│ 本次：token 1,240 │ 耗时 3.1s │ 大模型调用 1 │ Jev 调用 2（0.6s）    │
│ 累计曲线：平均 token / 平均耗时 vs 请求序号（快通道开 vs 关）         │
├──────────────────────────────────────────────────────────────────────┤
│ 技能库：monthly_dept_report v2 ● active  命中 31 成功 29  [查看diff] │
│ 事件：10:12 新技能入库 v1 │ 10:20 脚本失败→回退→修复→v2 入库         │
└──────────────────────────────────────────────────────────────────────┘
```

### 14.2 实现要求

- 中间件通过 `EventBus` 推送事件，UI 只订阅，不包含业务逻辑。
- 事件类型：`request_received` `decision_made` `param_filled` `script_started` `script_finished` `fallback` `llm_step` `tool_step` `skill_admitted` `skill_upgraded` `skill_rejected` `metrics_updated`。
- 慢通道逐步展示，快通道逐个决策展示，让两边的节奏差异直接可见。
- 技术栈：FastAPI + SSE；React + Vite + TypeScript + Tailwind + shadcn/ui + Framer Motion + Recharts（ADR-0011）。视觉参考 kami 风格，开发时先出 2 到 3 版原型供选择。
- 文案通俗：用"凭经验直接办 / 从头想一遍"解释两条通道；概率显示为"把握 94%"；决策编号收进详情；每回合一句话结论横幅。
- 设置"技能进化"区域：展示归纳、重放验证、入库、修复、升级和版本 diff。技能工坊工作时发送按钮显示"正在学习……"。

### 14.3 剧本

- 演示由剧本驱动（YAML），按第 15 节的回合编写：每一步预填请求文本、反问的回答或环境操作，演示者只点击发送。自由输入框保留作为备用。
- 响应全部真实执行，不回放录制结果。回合 6 的批量评测在演示开始时于后台启动，讲到时已有结果。

## 15. 演示脚本（约 10 分钟）

| 回合 | 操作 | 观众看到什么 |
| --- | --- | --- |
| 1 冷启动 | 发送 S1 普通请求 | 技能库为空 → 慢通道完整执行十几步 → 记录 token 与耗时 → 后台归纳 → 重放验证通过 → "新技能入库 v1" |
| 2 命中 | 换部门和月份再发一次 | D1 在 1 秒内命中并显示概率 → 参数来源标注 → 脚本几秒跑完 → D4 通过 → 计量对比 |
| 3 陷阱 | 发送跨部门对比请求 | D2 前置检查不通过 → 回退慢通道 → 结果正确 → 说明快通道不会乱用 |
| 4 缺参数 | "统计一下 9 月的销售额" | 系统反问"请问是哪个部门？" → 补充后走快通道 |
| 5 进化 | 修改 mock 表字段名后再发普通请求 | 脚本报错 → 回退慢通道完成 → 后台修复 → 回归通过 → v2 入库 → 展示 diff |
| 6 规模 | 点击"模拟 50 次请求"（S1+S2 混合，含陷阱） | 累计曲线：快通道开启后平均 token 和耗时持续下降，成功率与基线持平 → 展示汇总表 |

回合 6 建议提前跑好一份结果作为备份，现场演示时网络或服务不稳定也能展示。

## 16. 指标定义

| 指标 | 计算方式 |
| --- | --- |
| token 消耗 | 所有大模型调用的 input + output，cached 部分单列；Jev 调用单列（按 input 计） |
| 估算成本 | 按配置的单价表计算，大模型与 Jev 分开 |
| 端到端耗时 | 收到请求到返回结果；分项列出 Jev 决策、参数填充、脚本执行、大模型循环 |
| 路径 | `fast_hit` / `fast_fallback(<原因>)` / `slow` |
| 命中率 | `fast_hit` 数 / 同类请求数（不含陷阱用例） |
| 误匹配率 | 走了快通道且检查器失败的数 + 陷阱用例被匹配并执行的数，除以快通道执行总数 |
| 回退率 | `fast_fallback` 数 / 进入快通道判断的请求数 |
| 成功率 | 检查器 pass 数 / 总请求数 |
| 陷阱拒绝率 | 陷阱用例未走快通道的数 / 陷阱用例总数 |
| 单次成本 | 一条请求自身的 token 与耗时，不含技能工坊 |
| 总账 | 一次评测运行的全部消耗：慢通道 + 快通道 + 技能工坊 + 决策后端 |
| 回本点 | 快通道组累计总账首次低于基线累计总账时的请求序号 |
| 反问次数 / 多余反问 | 反问总数；对不缺参数的请求发起的反问数 |

耗时口径：Jev 只计调用本身的耗时；技能工坊的耗时计入总账，并单独显示为"学习耗时"。

基线定义：同一批请求、同一 mock 环境、关闭快通道（全部走慢通道）。两组请求顺序一致，技能库各自从空开始。

## 17. 技术栈与目录结构建议

### 17.1 技术栈

- 语言：Python 3.12，uv 管理依赖，ruff + pyright（basic）+ pytest
- 大模型调用：DeepSeek，OpenAI 兼容接口（`DEEPSEEK_API_KEY`、`DEEPSEEK_BASE_URL`），配置分为 `models.agent`（慢通道）、`models.forge`（技能生成，思考模型）、`models.param_filler`（参数填充）
- Jev：见第 10 节
- 数据：SQLite（mock 业务数据、账本、统计）
- 沙箱：子进程 + 超时 + 隔离工作目录（PoC 级别，不做容器）
- UI：FastAPI + SSE 后端，React + Vite 前端（pnpm），见 14.2
- 测试：三层。默认用 Fake 决策后端和 Fake 大模型，不联网；真实调用按哈希录制回放；`pytest -m live` 手动线上冒烟
- 仓库：单仓库 `backend/`（Python 包 `habit_agent`）+ `frontend/`；`make dev` 同时启动两端；运行时技能库在 `runtime/`、`runs/` 下，各自是独立 git 仓库（ADR-0008）

### 17.2 目录结构

```
habit-agent/
  docs/
    DESIGN.md                # 本文档
  config/
    settings.yaml            # 模型、后端、阈值、开关
    decisions.yaml           # 决策点 mode / threshold / frame
  core/
    decision/                # DecisionClient 与各后端
    fastpath/                # 匹配、前置、参数填充、执行、确认
    slowpath/                # ReAct 循环、轨迹记录
    forge/                   # 归纳、去重、验证、修复、版本
    library/                 # 技能库读写与统计
    ledger/                  # 决策账本与报告脚本
    metrics/                 # 计量与对比
    events.py                # EventBus
    middleware.py            # 对外的 Harness 中间件入口
  tools_sdk/                 # 统一工具接口
  mock_env/
    tools/                   # mock 工具实现
    data/                    # mock 数据（SQLite、文档）
    scenarios/               # S1/S2/S3：模板、采样器、参考解法、检查器
  skills/                    # 运行时技能库（git 管理）
  eval/                      # 批量运行与汇总
  ui/                        # 演示界面
  tests/
```

### 17.3 中间件接口（对接公司 Harness 预留）

```python
class HabitMiddleware:
    def before_request(self, request: Request) -> FastPathResult | None:
        """返回结果表示快通道已完成；返回 None 表示交给原有 Agent 循环。"""

    def on_tool_output(self, ctx: LoopContext, output: ToolOutput) -> ToolOutput:
        """可选：入口裁剪。"""

    def after_task(self, trace: Trace, outcome: Outcome) -> None:
        """任务结束后投递轨迹给技能工坊（异步）。"""
```

PoC 中的慢通道是自带的简单 ReAct 实现；接入公司 Harness 时，用 Harness 自己的循环替换慢通道，只保留这三个挂载点。

## 18. 里程碑（约 3 周）

| 周 | 交付内容 | 验收标准 |
| --- | --- | --- |
| 第 1 周 | ToolSDK 与 S1 mock 环境；任务生成器与检查器；慢通道 ReAct 与轨迹记录；技能归纳与重放验证；技能库目录与 git 提交 | S1 普通请求能由慢通道完成并通过检查器；成功轨迹能自动生成可通过重放验证的技能 |
| 第 2 周 | DecisionClient（至少 1 个 Jev 后端 + 降级后端）；快通道全流程；参数三段式填充；账本；计量；UI 主界面 | 回合 1 到 4 能完整演示；账本可查看每次决策；计量面板数据正确 |
| 第 3 周 | 失败修复与版本升级（ratchet）；陷阱和环境变化用例；S2 场景；批量模拟与基线对比；入口裁剪开关；阈值校准；演示彩排 | 回合 5 到 6 能演示；50 条批量结果达到 2.3 节目标或给出差距分析；备份演示数据就绪 |

扩展目标（有余力再做）：S3 场景；批量归纳（9.4）；D3 与 D1 合并调用（7.3）；自部署 Kev 后端。

## 19. 风险与对策

| 风险 | 影响 | 对策 |
| --- | --- | --- |
| 大模型生成的脚本质量不稳定 | 技能入库率低 | 重放验证 + 最多 2 次重试；场景先选步骤固定的任务；生成提示中给出 run.py 模板 |
| 误匹配，执行了错误的脚本 | 结果错误，损害信任 | D1 高阈值 + D2 前置检查 + D4 结果确认三道关；`not_for` 写入选项描述；陷阱用例专项测试 |
| 托管 Jev 网络延迟叠加 | 快通道变慢 | 批量提问减少调用次数；必要时自部署 Kev；计量中单列 Jev 耗时 |
| 阈值不合适 | 命中率低或误匹配高 | 先影子运行，用账本回放扫描阈值；决策点独立校准 |
| 演示被质疑"挑过的例子" | 说服力下降 | 现场可开关快通道对比；批量用例由生成器随机产生并包含陷阱；公开逐条明细 |
| 演示现场服务不稳定 | 演示中断 | 降级后端 + 预先跑好的备份结果 |
| 数据出域合规（使用托管 Jev 和外部大模型） | 无法推广到真实业务 | PoC 只用 mock 数据；正式接入前评估自部署 Kev 和公司内部模型 |
| 快通道脚本产生副作用后回退 | 重复操作 | PoC 中记录副作用并提示；正式版本需要幂等设计或执行前确认 |
| 技能库膨胀、相互冲突 | 匹配噪声增大 | D6 去重；淘汰规则；技能数上限（默认 30） |

## 20. 待确认事项

v0.2 状态：第 3、4、5、6 条已确定（见"v0.2 变更摘要"）。第 1、2 条仍待确认，PoC 不依赖它们。

开发启动前或第 1 周内需要确认：

1. **公司真实场景**：Harness 主要服务哪些业务？哪 1 到 2 类任务最常见、步骤固定、参数会变？确认后替换或补充 S1 到 S3。
2. **Harness 挂载点**：公司 Harness 是否支持请求前、工具返回后、任务结束后三类 hook？接口形式是什么？
3. **可用模型**：慢通道、技能生成、参数填充分别能用哪些模型？是否有 OpenAI 兼容接口？
4. **Jev 接入方式**：能否使用 TypeSafe 官方 API 或 OpenRouter？是否有合规限制，需要从一开始就走自部署 Kev？
5. **演示形式**：现场演示还是录屏？观众是技术负责人还是业务负责人？这会影响界面侧重点。
6. **UI 框架**：Streamlit 是否满足要求，还是需要公司统一的前端技术栈？

## 21. 参考资料

- Trace2Skill 论文：https://arxiv.org/abs/2603.25158
- Trace2Skill 代码：https://github.com/Qwen-Applications/Trace2Skill （注意 README 中关于"单次幻觉修改可能损害整体"及训练集验证的提醒）
- 《10 篇论文拆解 Skill + 自进化的技术路线》（知乎 Chaspark茶思屋，本地副本见 `10 篇论文拆解 Skill + 自进化的技术路线-Chaspark茶思屋的文章/`）：Skill 作为可治理的外部策略层、效用更新、SkillOps
- hello-agents《Agent 自进化：四类闭环》：https://github.com/datawhalechina/hello-agents/blob/main/Extra-Chapter/Extra10-Agent%E8%87%AA%E8%BF%9B%E5%8C%96.md （Darwin Skill ratchet、JiuwenClaw 运行时进化、EvoSkill 准入）
- JevLoop（DECISION.md、frame 声明、阈值踩坑）：https://github.com/zjunlp/JevLoop
- mu 决策点治理（active/shadow/off、账本、规则兜底）：见 `Jev-Agent应用场景BrainStorm.md` 深读一
- OpenRouter Jev 工具门控示例：https://openrouter.ai/docs/cookbook/building-agents/gate-tool-calls-with-jev
- Kev 自部署：见 `Jev-SystemOne决策模型调研.md`
