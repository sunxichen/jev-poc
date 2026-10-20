# 07 暂存清单与 S3 场景

Status: ready-for-agent
Type: task
Blocked by: 05

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

实现 S3 工单处理场景：工单 mock 数据、查询工具，以及有副作用的修改工单和发送通知工具（工具声明自己有副作用）、事实提供器、参考解法、检查器。Tool SDK 宿主增加暂存模式：快通道执行时副作用只进入暂存清单并向脚本返回成功；D4 的状态包含暂存清单；通过后提交，不通过或执行异常时丢弃（ADR-0004）。慢通道与重放验证使用直接执行模式。发出 effects_staged、effects_committed、effects_discarded 事件。技能工坊生成脚本时的提示说明"不能先写后读"。

## Acceptance criteria

- [ ] 主入口 seam：S3 请求命中快通道且 D4 通过时，工单被修改、通知被发出且各只有一次
- [ ] 主入口 seam：D4 不通过时，工单与通知状态与执行前完全一致，回退后慢通道完成任务，最终每个操作只发生一次，检查器判 pass
- [ ] 主入口 seam：脚本执行异常时暂存清单被丢弃
- [ ] 执行器 seam：暂存模式下，写之后的读看不到写的效果（约束被测试固定下来）
- [ ] 场景 seam：S3 检查器能识别重复通知和错派工单

## Blocked by

- 05 快通道命中（S1）（`05-fast-path-hit-s1.md`）

## Comments
