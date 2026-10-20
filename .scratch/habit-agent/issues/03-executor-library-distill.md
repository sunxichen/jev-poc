# 03 技能脚本执行器、技能库与归纳入库

Status: ready-for-agent
Type: task
Blocked by: 02

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

实现技能脚本执行器：子进程执行，子进程内的 sdk 代理通过 stdio JSON 与主进程的 Tool SDK 宿主通信，超时终止，捕获异常；入库前的 AST 白名单检查（ADR-0007）。实现技能库：按设计文档第 8 节的结构存储技能，每个技能库是独立 git 仓库并在入库时自动提交（ADR-0008）。实现技能工坊的归纳：慢通道成功后，用 forge 模型生成技能说明（适用描述、不适用描述、前置条件用英文，ADR-0003）、参数定义、技能脚本（返回值含英文 summary）和回归用例，然后做 AST 检查和重放验证，失败带错误重试最多 2 次。本 ticket 中每条成功轨迹都尝试归纳（D5/D6 在 04 加入）。技能工坊同步运行，HabitAgent 在返回前等待它完成（ADR-0005），并发出 forge_started、forge_step、forge_finished、skill_admitted、skill_rejected 事件。

## Acceptance criteria

- [ ] 执行器 seam：超时的脚本被终止并返回超时错误；含禁止 import 或 `open`/`exec` 的脚本被 AST 检查拒绝；代理 sdk 能完成一次工具调用往返；脚本异常被完整捕获
- [ ] 主入口 seam：Fake 大模型返回一份正确的技能后，技能以 v1、active 入库，技能库仓库中有一次对应提交
- [ ] 主入口 seam：Fake 大模型连续返回无法通过重放验证的技能时，重试 2 次后丢弃，技能库不变，并发出 skill_rejected
- [ ] 技能工坊未完成前，主入口不返回

## Blocked by

- 02 S1 场景与慢通道冷启动（`02-s1-slow-path-cold-start.md`）

## Comments
