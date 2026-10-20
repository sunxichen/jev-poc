# 16 回合 6：后台评测、累计曲线与回本点

Status: ready-for-agent
Type: task
Blocked by: 10, 13

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

演示服务可以在后台启动一次评测运行（快通道开和基线两组），通过 eval_progress 事件推送进度。前端展示两组累计 token 和耗时曲线、回本点标记、汇总表，与设计文档 2.3 节的目标对照。评测与交互式演示使用各自独立的技能库。

## Acceptance criteria

- [ ] HTTP/SSE seam：启动后台评测后能收到进度事件，结束后能取得报告；后台评测运行时交互式演示仍可使用
- [ ] 前端归约 seam：给定进度事件，曲线数据和回本点正确
- [ ] 浏览器中能看到曲线随进度增长（手动验证）

## Blocked by

- 10 评测集生成、评测运行与报告（`10-eval-set-run-report.md`）
- 13 演示服务与双栏主界面（`13-demo-server-two-lane-ui.md`）

## Comments
