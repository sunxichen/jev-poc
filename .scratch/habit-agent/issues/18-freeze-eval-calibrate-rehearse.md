# 18 冻结默认评测集、阈值校准与彩排

Status: ready-for-human
Type: task
Blocked by: 07, 09, 10, 11, 16

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

用真实大模型生成并冻结默认的 50 条评测集，纳入代码仓库。先在 shadow 模式下跑一遍，用账本和阈值扫描校准各决策点阈值并写入配置。正式运行快通道组和基线组，产出评测报告，对照设计文档 2.3 节给出达标情况或差距分析，并写明已知局限（ADR-0006 的事实提供器、ADR-0004 的写后读约束）。按剧本完整彩排一次演示，包括回合 6。需要真实 key，部分工作需要用户参与。

## Acceptance criteria

- [x] 默认评测集文件已冻结并入库
- [x] 各决策点阈值有校准依据（账本扫描结果），已写入配置
- [x] 正式评测报告已生成，包含达标情况或差距分析与已知局限
- [ ] 完成一次完整彩排，问题记录在本 ticket 的 Comments 中

## Blocked by

- 07 暂存清单与 S3 场景（`07-staged-effects-s3.md`）
- 09 S2 文档字段抽取场景（`09-s2-document-extraction.md`）
- 10 评测集生成、评测运行与报告（`10-eval-set-run-report.md`）
- 11 账本工具、shadow 模式、降级后端与中英对比（`11-ledger-tools-shadow-degrade.md`）
- 16 回合 6：后台评测、累计曲线与回本点（`16-round-6-background-eval.md`）

## Comments

Agent 部分验收（Orchestrator，2026-10-22，合入 332eca7）。剩下的是和用户一起做的正式彩排，所以状态为 ready-for-human。

- 默认评测集：`backend/evals/sets/default.jsonl`，50 条（S1 / S2 / S3 = 20 / 15 / 15；normal 32、trap 8、missing_param 5、precondition_unmet 5；第 30 条前有一次环境变化 s1:rename_amount），用真实 DeepSeek 改写，人工抽查通过。
- 阈值校准（shadow 运行 `default-shadow-20261022`，加 D7 长输出小实验和 D2 问法对照实验）：D2 0.70 → 0.40、D4 0.60 → 0.65、D7 0.30 → 0.50；D1 / D3 / D5 / D6 不变（数据分不出差别，或样本太少）。依据写在 `decisions.yaml` 注释里。D2 的问法没改：对照实验显示改问法会削弱对前置不满足用例的拦截。
- 正式运行 `default-formal-20261022`（两组并行），报告入库 `backend/evals/reports/default-20261022.{md,json}`。对照 §2.3：

  | 指标 | 目标 | 结果 | 结论 |
  | --- | --- | --- | --- |
  | 命中率 | ≥ 60% | 83.8%（冷启动后 91.2%） | 达标 |
  | 误匹配率 | ≤ 2% | 0% | 达标 |
  | 成功率 | ≥ 基线 | 100%（基线 94.6%） | 达标 |
  | 命中 token 比 | ≤ 15% | 2.9% | 达标 |
  | 陷阱拒绝率 | ≥ 90% | 100% | 达标 |
  | 命中耗时比 | ≤ 20% | 35.1%（S1 18.7%、S3 36.1%、S2 96.7%） | 未达标 |

  耗时没达标的原因：每次命中要串行调 3 次 Jev（约 0.9 秒）；S2 的技能脚本本身要调大模型抽字段。回本点：按 token 第 11 条回本；按金额和耗时 50 条内没回本，因为学习用 deepseek-v4-pro，6 次学习花了 $0.206。已知局限（ADR-0006、ADR-0004、16 / 17 / 19 的局限）和差距分析写在 `/tmp/jev-poc/reports/18.md` 1.4。
- 回合 6 备份：两次运行都已复制到主仓库 `runtime/evals/`，读回接口验证通过。worktree 的其余运行目录保存在 `runtime/wt-t18/`。
- `make check` 全绿（pytest 329 passed / 4 deselected，vitest 71 passed，pyright 0 errors）。记账总花费约 $1.0–1.1；中途 DeepSeek 余额用完一次，用户充值后重跑。

独自试走彩排（worker，回合 0–6 全部走通，截图 `.scratch/habit-agent/assets/rehearsal-*.png`）发现的问题，都还没修：
1. 反问文案里混着英文的参数说明（forge 用英文写的 description，直接拼进了中文句子）。
2. 回合 4 的耗时包含等用户回答的时间，所以结论条只写省了 token。
3. 技能卡片上的“命中 3 · 成功 2”：脚本报错回退的那次也算作命中，口径容易被误解。
4. 回合 6 读回之后切回实时，“已有运行”下拉框仍显示上次读回的那次运行。
5. 现场小评测会受慢通道偶发 fail 影响，结论以读回的正式运行为准。
6. 前置条件和 D4 的问题在界面上是英文（ADR-0003 的设计），讲解时要口头说明。

演示前检查清单见 `/tmp/jev-poc/reports/18.md` 末节。主要几条：DeepSeek 余额 ≥ 10 元；回合 4 依赖新的 D2 阈值 0.40；开场前重置两次；窗口宽度 ≥ 1280；回合 1 学习要 2–3 分钟，回合 5 修复要 1.5–3 分钟。

正式彩排（与用户一起）：待进行，问题记在这里。
