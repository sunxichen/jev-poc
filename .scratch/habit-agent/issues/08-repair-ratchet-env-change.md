# 08 修复、棘轮与环境变化

Status: ready-for-agent
Type: task
Blocked by: 05

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

实现场景的环境变化操作（S1：orders 表的 amount 改名为 total_amount）。实现技能工坊的修复：快通道以 exec_error 或 verify_failed 回退、随后慢通道成功完成同一请求时，用当前技能、失败上下文和新轨迹生成最小改动的新版本，并在"已知坑"中记录原因。D6 判为"合并到 X"时走同样的流程。新版本必须通过全部旧回归用例加新轨迹用例，才能成为新的当前版本，旧版本存入历史，CHANGELOG 记录；否则保持旧版本（棘轮）。技能库提供版本历史和两个版本之间的 diff。发出 skill_upgraded 事件。

## Acceptance criteria

- [ ] 主入口 seam：环境变化后，S1 请求的快通道以 exec_error 回退，慢通道成功，技能工坊产出 v2 并通过回归，下一条同类请求用 v2 命中
- [ ] 主入口 seam：Fake 大模型给出的新版本未通过回归时，当前版本仍为 v1，技能库中没有 v2
- [ ] 主入口 seam：D6 判为合并时，目标技能升级版本，回归用例增加
- [ ] 技能库能返回 v1 到 v2 的 diff 和版本时间线，技能库仓库中有对应提交

## Blocked by

- 05 快通道命中（S1）（`05-fast-path-hit-s1.md`）

## Comments
