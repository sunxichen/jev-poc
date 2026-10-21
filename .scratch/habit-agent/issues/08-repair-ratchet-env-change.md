# 08 修复、棘轮与环境变化

Status: done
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

### 2026-10-21 Orchestrator 验收

- 实现者：worker w08（claude-opus-5-5），在 worktree t08 中完成。
- `make check` 由 Orchestrator 复跑通过：pytest 129 passed。worker 做过一次变异检查：只用新用例做回归时，有 3 个测试失败，说明测试确实守住了棘轮。
- 真实环境验证（真实 DeepSeek 和 Jev）：
  - 第 1 条请求冷启动，归纳出 v1。
  - 字段改名后，第 2 条请求以 exec_error 回退（`no such column: amount`），慢通道完成任务。修复在第 1 次尝试就通过，回归 2/2 条通过，生成 v2，耗时 86 秒。
  - 第 3 条请求以 fast_hit 命中 v2，耗时 1.8 秒，检查 pass。
- 约定：
  - 时间线存放在 `meta.json` 的 `history` 字段中。
  - 15 号界面需要的接口：`library.history()` 返回时间线，`library.diff(name, a, b).to_dict()` 返回两个版本的差异。
  - 修复时不问 D5 和 D6。
  - 合并或修复改变参数定义时，旧回归用例的参数由模型通过 `regression_params` 迁移，判卷仍用用例原有的真实参数。
  - 被拒绝的升级也会提交到技能库仓库，提交信息以 `keep` 开头。
- 风险：修复时模型偏保守，只做最小改动，没有借机泛化。新版本仍然写死了指标、格式和 `total_amount` 列名。合并场景还没有在真实环境中跑过。是否需要强化泛化，等 10 号评测得出命中率后再决定。
