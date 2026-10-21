# 03 技能脚本执行器、技能库与归纳入库

Status: done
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

### 2026-10-21 Orchestrator 验收

- 实现者：worker w03（claude-opus-5-5）。
- `make check` 由 Orchestrator 复跑通过：pytest 69 passed / 3 deselected，ruff 和 pyright 无错误。
- 4 条验收标准都有对应测试：执行器 seam 26 条，归纳 seam 10 条。
- 真实 DeepSeek 冷启动加归纳跑了两次，两次都在第 1 次生成时就通过并入库。技能库仓库里各有一次提交，工作区干净。
- 主要约定：
  - 执行器接口是 `SkillExecutor.run(script, params, host)`。
  - `ExecError.kind` 取值为 rejected、timeout、exception、bad_result、crashed。
  - 技能的 status 以 meta.json 为准。
  - `versions/vN/` 里也保存当前版本的快照。
  - 回归用例同时存技能参数和场景真实参数（params 和 truth）。
  - 技能库仓库使用仓库本地配置的提交者 `HabitAgent <habit-agent@localhost>`。
  - 技能工坊的 `metrics_updated` 先于 `forge_*` 事件发出。
- **风险：归纳出的技能偏窄**。真实模型从单条轨迹归纳时，只把部门和月份做成参数，指标和交付格式写死在脚本里，脚本还照搬了轨迹里的探查调用。这会压低命中率。后续处理：
  - 05 手动验证时观察命中情况。
  - 08 的合并和修复可以扩大技能的覆盖范围。
  - 必要时调整 `forge/distill_system_prompt.md`。
- **演示风险**：真实环境下一次归纳要 2.4 到 3.5 分钟，技能工坊用 `deepseek-v4-pro`，推理强度 high。13 和 14 需要考虑这段等待。
