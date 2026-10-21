# 07 暂存清单与 S3 场景

Status: done
Type: task
Blocked by: 05

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

实现 S3 工单处理场景：工单 mock 数据、查询工具，以及有副作用的修改工单和发送通知工具（工具声明自己有副作用）、事实提供器、参考解法、检查器。Tool SDK 宿主增加暂存模式：快通道执行时副作用只进入暂存清单并向脚本返回成功；D4 的状态包含暂存清单；通过后提交，不通过或执行异常时丢弃（ADR-0004）。慢通道与重放验证使用直接执行模式。发出 effects_staged、effects_committed、effects_discarded 事件。技能工坊生成脚本时的提示说明"不能先写后读"。

## Acceptance criteria

- [x] 主入口 seam：S3 请求命中快通道且 D4 通过时，工单被修改、通知被发出且各只有一次
- [x] 主入口 seam：D4 不通过时，工单与通知状态与执行前完全一致，回退后慢通道完成任务，最终每个操作只发生一次，检查器判 pass
- [x] 主入口 seam：脚本执行异常时暂存清单被丢弃
- [x] 执行器 seam：暂存模式下，写之后的读看不到写的效果（约束被测试固定下来）
- [x] 场景 seam：S3 检查器能识别重复通知和错派工单

## Blocked by

- 05 快通道命中（S1）（`05-fast-path-hit-s1.md`）

## Comments

### 验收记录（Orchestrator，2026-10-21）

- 实现：w07（Opus），commit `70219c5`（rebase 到 06 之后；events.py、fast_path.py 两处追加型冲突已合并）。
- `make check`：pytest 170 passed / 4 deselected，ruff、pyright 0 errors，vitest、前端构建通过。
- 验收标准逐条有测试：命中且 D4 通过时工单修改、通知各一次（`test_staged_effects.py`）；D4 不通过时在 `effects_discarded` 时刻抓库确认状态未变、慢通道完成后每个操作一次；执行异常丢弃暂存；执行器 seam 写后读不可见（`test_staging.py`）；S3 检查器识别重复通知、派错工单等（`test_s3_scenario.py`）。变异检查：把暂存改成立即执行，7 条测试失败。
- 新增回归：反问发生在暂存之前（`test_clarification_happens_before_staging_and_the_hit_still_commits_once`）。
- 真实 Jev + DeepSeek（rebase 前）：S3 冷启动慢通道 pass → 归纳入库 `assign_tickets_notify_group_leader` v1（约 2 分钟）→ 新进程不同组合快通道命中，暂存 3 项、D4 0.93、提交，fast_hit 2073 ms，数据库确认副作用各一次。

偏离与提示：
1. 检查器只核对处理组和通知，不要求状态变“处理中”（真实模型只改处理组，实测驱动）。
2. 暂存回执带 `staged: True`；`side_effect=True` 的 Tool 必须提供 preview。
3. 重放验证在场景 `checkpoint()`（初始快照）中进行，新增 `SupportsCheckpoint` 协议。
4. 评测集（10）中同一（系统, 状态, 类别）组合不能重复，否则判为重复通知。
5. 提交阶段某条副作用失败只记在 `effects_committed.ok`，不回退。
6. CLI 用 `S3Scenario.open_or_create()` 跨进程保留状态。
7. `effects_*` 事件的共享 schema 由 13 在合并时补齐。
