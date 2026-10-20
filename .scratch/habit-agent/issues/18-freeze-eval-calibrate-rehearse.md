# 18 冻结默认评测集、阈值校准与彩排

Status: ready-for-agent
Type: task
Blocked by: 07, 09, 10, 11, 16

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

用真实大模型生成并冻结默认的 50 条评测集，纳入代码仓库。先在 shadow 模式下跑一遍，用账本和阈值扫描校准各决策点阈值并写入配置。正式运行快通道组和基线组，产出评测报告，对照设计文档 2.3 节给出达标情况或差距分析，并写明已知局限（ADR-0006 的事实提供器、ADR-0004 的写后读约束）。按剧本完整彩排一次演示，包括回合 6。需要真实 key，部分工作需要用户参与。

## Acceptance criteria

- [ ] 默认评测集文件已冻结并入库
- [ ] 各决策点阈值有校准依据（账本扫描结果），已写入配置
- [ ] 正式评测报告已生成，包含达标情况或差距分析与已知局限
- [ ] 完成一次完整彩排，问题记录在本 ticket 的 Comments 中

## Blocked by

- 07 暂存清单与 S3 场景（`07-staged-effects-s3.md`）
- 09 S2 文档字段抽取场景（`09-s2-document-extraction.md`）
- 10 评测集生成、评测运行与报告（`10-eval-set-run-report.md`）
- 11 账本工具、shadow 模式、降级后端与中英对比（`11-ledger-tools-shadow-degrade.md`）
- 16 回合 6：后台评测、累计曲线与回本点（`16-round-6-background-eval.md`）

## Comments
