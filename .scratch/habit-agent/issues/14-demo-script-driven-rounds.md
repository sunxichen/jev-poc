# 14 剧本驱动、反问交互、环境操作与开关

Status: ready-for-agent
Type: task
Blocked by: 13, 06, 08

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

以 YAML 维护剧本，按设计文档第 15 节的回合 1 到 5 编写：每一步是预填请求、反问回答或环境操作。演示服务读取剧本并提供"下一步"；前端显示下一步内容，演示者点击发送即可，系统真实执行。反问时界面显示问题和预填回答。环境操作作为剧本步骤执行。界面提供快通道开关，并保留自由输入框。技能工坊工作时发送按钮显示"正在学习……"。

## Acceptance criteria

- [ ] HTTP/SSE seam：按剧本顺序执行回合 1 到 5 的每一步，事件流中依次出现冷启动、命中、陷阱回退、反问、修复升级
- [ ] 前端归约 seam：反问事件和忙碌事件得到正确的界面状态
- [ ] 浏览器中只靠点击完成回合 1 到 5（手动验证，需要 key）

## Blocked by

- 13 演示服务与双栏主界面（`13-demo-server-two-lane-ui.md`）
- 06 反问（`06-clarification.md`）
- 08 修复、棘轮与环境变化（`08-repair-ratchet-env-change.md`）

## Comments
