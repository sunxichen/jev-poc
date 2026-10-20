# 15 技能进化面板、技能库面板与结论横幅

Status: ready-for-agent
Type: task
Blocked by: 13, 08

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

前端增加技能库面板（每个技能的版本、状态、命中、成功），以及技能进化区域：展示技能工坊的归纳、重放验证、入库、修复、升级步骤，版本时间线和 v1 到 v2 的 diff（来自技能库）。每个回合结束后显示一句话结论横幅（如"这次省了 92% 的 token，快了 11 倍"），把握显示为"把握 94%"，决策编号收进详情。

## Acceptance criteria

- [ ] HTTP seam：能读取技能列表、版本历史和两个版本之间的 diff
- [ ] 前端归约 seam：forge_* 和 skill_* 事件得到预期的技能进化状态；结论横幅的数字与计量事件一致
- [ ] 浏览器中回合 5 能看到 v1 到 v2 的 diff（手动验证）

## Blocked by

- 13 演示服务与双栏主界面（`13-demo-server-two-lane-ui.md`）
- 08 修复、棘轮与环境变化（`08-repair-ratchet-env-change.md`）

## Comments
