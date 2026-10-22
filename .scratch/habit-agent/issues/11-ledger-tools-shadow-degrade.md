# 11 账本工具、shadow 模式、降级后端与中英对比

Status: done
Type: task
Blocked by: 05

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

实现账本报告命令（按决策点列出通过率、平均耗时、与真实结果的一致性）和阈值扫描命令（在历史账本上计算不同阈值下的命中率和误匹配率）。请求结束后用检查器结论回填账本的真实结果。决策点的 shadow 模式：照常提问并记账，但不影响流程；off 模式不提问。实现大模型模拟打分后端，主后端不可用时自动降级，账本和事件中标明。提供一个中英提问对比实验：用约 20 条带标注的 S1 请求分别以中文和英文提问，比较 D1、D2 的准确率（ADR-0003）。

## Acceptance criteria

- [x] 主入口 seam：某决策点为 shadow 时，即使判定不通过，流程也与该决策点为 off 时一致，但账本中有记录
- [x] 主入口 seam：主后端抛出不可用错误时，降级后端给出答案，账本中的后端字段为降级后端
- [x] 账本中的真实结果字段在请求结束后被回填
- [x] 阈值扫描在一份构造的账本上给出与手算一致的命中率和误匹配率
- [x] 中英对比实验可运行并输出对比表（需要 key，手动执行）

## Blocked by

- 05 快通道命中（S1）（`05-fast-path-hit-s1.md`）

## Comments

验收（Orchestrator，2026-10-22，合入 fb03998）：
- 账本：`backfill` 在请求结束后用检查器结论回填 outcome / outcome_reason / outcome_ts（覆盖 handle 的全部出口，含 14 的逐次开关路径和剧本轮次；无判卷的陷阱用例留空）。
- 工具：`habit-agent ledger report`（按 call_id 去重计调用 / token / 耗时）与 `habit-agent ledger sweep <decision_id>`（0.05–0.95 扫阈值，命中率 / 误匹配率 / 漏过率 + 推荐阈值），构造账本上的结果与手算一致。
- shadow / off：shadow 写账本但不接管（D1 shadow 判通过也走慢通道）；off 不提问；D1 off 时快通道直接不判定。
- 降级：`LLMJudgeBackend`（deepseek-flash）；主后端抛 DecisionError 时降级作答，账本 backend=llm_judge、`decision_made.degraded=true`（新必填字段，前端浮层标注）；两个都失败时不写账本，按 04 的既有逻辑继续。CLI、评测、演示服务都已接入；语言实验故意不接降级。
- 中英对比（真实 jev-1.14.0，20 条 × 2）：端到端正确率 80% / 80%，D2 均 100%，D1 选择 75% / 80%（差异来自一条边界用例）。结论：中文提问没有明显更差，ADR-0003 不需要改；缺部门用例两种语言都被 D1 判为都不匹配（实验用的是旧帧，14 已改 MATCH_TEXT，需在 18 复核）。
- 顺带修了 10 报告 total 口径：Jev 调用 / token / 耗时各给请求内、工坊、合计三组。
- 我复跑 `make check`：pytest 296 passed（4 live 跳过），vitest 37 passed，pyright 0 错误。
- 遗留：真实小评测账本上 D2 在任何阈值下误匹配率都约 50%，扫不出推荐值，需在 18 用更大账本校准（可能要改 D2 问题文本）；降级路径未用真实 key 演练。
