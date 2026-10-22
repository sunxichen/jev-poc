# 15 技能进化面板、技能库面板与结论横幅

Status: done
Type: task
Blocked by: 13, 08

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

前端增加技能库面板（每个技能的版本、状态、命中、成功），以及技能进化区域：展示技能工坊的归纳、重放验证、入库、修复、升级步骤，版本时间线和 v1 到 v2 的 diff（来自技能库）。每个回合结束后显示一句话结论横幅（如"这次省了 92% 的 token，快了 11 倍"），把握显示为"把握 94%"，决策编号收进详情。

## Acceptance criteria

- [x] HTTP seam：能读取技能列表、版本历史和两个版本之间的 diff
- [x] 前端归约 seam：forge_* 和 skill_* 事件得到预期的技能进化状态；结论横幅的数字与计量事件一致
- [x] 浏览器中回合 5 能看到 v1 到 v2 的 diff（手动验证）

## Blocked by

- 13 演示服务与双栏主界面（`13-demo-server-two-lane-ui.md`）
- 08 修复、棘轮与环境变化（`08-repair-ratchet-env-change.md`）

## Comments

验收（Orchestrator，2026-10-22，合入 4a202be）：
- 后端：`skill_catalog.py`（list_skills / skill_history / skill_diff，直接读技能库 meta 与 versions/vN 快照，不新造存储）；`GET /api/skills`、`/api/skills/{name}/history`、`/api/skills/{name}/diff`，未知技能或版本返回 404。`test_skill_api.py` 3 条覆盖空库、修复 v1→v2、棘轮拒绝保持 v1。
- 前端：`lib/evolution.ts`（forge_* / skill_* 事件归约为学习卡片、版本时间线、学习记录）、`lib/verdict.ts`（结论一句话 + 把握 NN% + 决策详情）；技能库面板、进化面板、diff 弹窗为独立组件。
- 结论横幅口径改为两条请求的计量总成本对比，参照取同一技能最近一次纯慢通道请求；没有参照时不出数字。因此 demo-state.test.ts 有 4 条期望更新。
- 手动验证：真实 key 下剧本回合 1–5 全部走完，回合 5 的 v1→v2 diff 截图 `.scratch/habit-agent/assets/round-5-diff.png`。
- rebase 到 4a349d5（含 09、11）无冲突；`make check` 全绿（pytest 299 passed / 4 deselected，vitest 52 passed，pyright 0 errors）。
- 遗留：学习进行中读 meta.json 不是原子读（前端保留上一次数据，界面不出错）；16 若改事件 schema 需同步 evolution.ts 与 evolution-fixtures.ts。
