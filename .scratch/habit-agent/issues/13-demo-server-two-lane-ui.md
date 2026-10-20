# 13 演示服务与双栏主界面

Status: ready-for-agent
Type: task
Blocked by: 05, 12

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

实现演示服务（FastAPI）：提交自由请求、SSE 事件流、忙碌状态（处理中或技能工坊工作中拒绝新请求）。前后端共享一份事件类型定义。前端：事件流先经过纯函数归约成界面状态，再渲染双栏主界面（左栏快通道决策、右栏慢通道步骤）、参数来源标签、本次计量条，视觉按 12 选定的方案，用 Framer Motion 体现两栏的节奏差异。

## Acceptance criteria

- [ ] HTTP/SSE seam：提交一条请求后，事件流按"收到请求 → 决策或步骤 → 结果 → 计量"的顺序输出，格式符合共享定义；忙碌时提交返回忙碌错误
- [ ] 前端归约 seam：给定一段事件序列，得到预期的界面状态（vitest）
- [ ] 浏览器中发出一条请求，能看到两栏实时更新（手动验证）

## Blocked by

- 05 快通道命中（S1）（`05-fast-path-hit-s1.md`）
- 12 UI 视觉原型（2 到 3 版）（`12-ui-visual-prototypes.md`）

## Comments
