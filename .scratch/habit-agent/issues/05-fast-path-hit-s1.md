# 05 快通道命中（S1）

Status: done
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

### 2026-10-21 Orchestrator 验收

- 实现者：worker w05（claude-opus-5-5）。
- `make check` 由 Orchestrator 复跑通过，pytest 121 passed。6 种回退原因用参数化测试覆盖；worker 还做了一次变异检查（让 D2 永远返回 yes），确认相关测试确实会失败。
- 真实环境验证（真实 Jev 和 DeepSeek，同一个技能库）：
  - 冷启动：慢通道完成，归纳出技能 v1。
  - 同类请求：路径为 fast_hit，检查 pass。大模型调用从 5 次降到 1 次，token 从 8965 降到 169；Jev 调用 2 次共 766 ms；总耗时从 6.2 秒降到 1.45 秒。
  - 不同指标和格式的请求：路径为 no_match，然后走慢通道。
  - 请求 12 月的数据：环境事实让 D2 判 0.03，以 precondition_failed 回退。
- 约定：
  - 场景协议新增 `facts(request_text, today)` 方法，事实用英文写。
  - 技能统计每次更新都在技能库仓库里提交一次。
  - 停用规则的分母固定为窗口大小 10。
  - 回退时 `RequestResult.trace` 指向慢通道的轨迹，快通道的轨迹单独保存。
- 风险：
  - 真实环境下归纳出的技能仍然偏窄：指标和输出格式被写死，部门参数交给模型生成。这个问题交给 08，用合并和修复来扩大技能覆盖，并调整技能工坊提示词，把指标、格式这类封闭集合做成 enum 参数，由 D3 填充。
  - 慢通道的答案质量（DeepSeek）有时达不到检查器要求，例如只画了按日的图、没有给出月合计。这会影响 10 和 18 的评测基线。
  - 真实环境下 D4 的把握只有 0.75（阈值 0.60）。07 把暂存清单加进 D4 的状态后，再观察一次。
