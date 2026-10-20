# 05 快通道命中（S1）

Status: ready-for-agent
Type: task
Blocked by: 04

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

实现 S1 的事实提供器（ADR-0006）。实现快通道：一次 Jev 调用包含 D1（所有启用技能加"以上都不匹配"，选项描述含不适用描述）和所有启用技能的 D2 前置条件；选定技能后进行参数填充（规则解析 → D3 → param_filler 模型 → schema 校验），每个参数记录填充来源；执行技能脚本；D4 结果确认。任何一步不通过都以对应回退原因回退，慢通道从头执行。技能统计（命中、成功、执行错误、确认失败、效用）与停用规则（最近 10 次失败率 > 30%）、启用技能上限 30。发出 decision_made、param_filled、script_started、script_finished、fallback、metrics_updated 事件。

## Acceptance criteria

- [ ] 主入口 seam：一个 S1 技能入库后，同类请求的路径为 fast_hit，结果通过检查器
- [ ] 主入口 seam：no_match、low_confidence、precondition_failed、param_invalid、exec_error、verify_failed 六种回退原因各有一个测试，回退后慢通道给出正确结果
- [ ] 主入口 seam：请求数据尚不存在的月份时，事实提供器写入相应事实，D2 不通过并回退
- [ ] 每个参数的填充来源被记录并出现在事件中
- [ ] 技能连续失败超过停用规则后状态变为 disabled，不再参与 D1
- [ ] 用真实 Jev 和 DeepSeek 手动跑通"冷启动 → 命中"两条请求

## Blocked by

- 04 决策客户端、账本与 D5/D6（`04-decision-client-ledger.md`）

## Comments
