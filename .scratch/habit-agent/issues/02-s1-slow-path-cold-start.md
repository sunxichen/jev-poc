# 02 S1 场景与慢通道冷启动

Status: done
Type: task
Blocked by: 01

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

实现 S1 数据报表场景：SQLite mock 数据初始化、mock 工具（列表、描述表、查询、导出表格、生成图表）、请求模板与参数采样器、参考解法、检查器。实现 Tool SDK 宿主的直接执行模式，以及自写的慢通道 ReAct 循环（ADR-0009），并接入 DeepSeek（OpenAI 兼容）大模型客户端。HabitAgent 主入口在技能库为空时把请求交给慢通道，返回结果、轨迹和单次计量，并发出 llm_step、tool_step 等事件。提供一个 CLI，可以对一条请求运行并打印路径、检查结果和计量。

## Acceptance criteria

- [ ] 通过 HabitAgent 主入口 seam，用 Fake 大模型驱动一次 S1 冷启动：走慢通道，检查器判 pass，结果中的路径为 slow
- [ ] 轨迹符合设计文档 9.1 节的格式，包含每次模型调用的输入、输出、缓存命中 token 数和耗时
- [ ] 场景 seam：检查器对参考解法判 pass，对篡改过的结果判 fail 并给出原因
- [ ] DeepSeek 适配器有一条基于录制响应的契约测试和一条 `-m live` 冒烟测试
- [ ] CLI 用真实 DeepSeek 跑通一条 S1 请求（需要 key，手动验证）

## Blocked by

- 01 工程骨架（`01-scaffold.md`）

## Comments

### 2026-10-21 Orchestrator 验收

- 实现者：worker w02（claude-opus-5-5）。
- `make check` 由 Orchestrator 复跑通过：ruff、pyright 0 错误、pytest 33 passed / 3 deselected（live）、vitest、`pnpm build`。
- worker 已用真实 key 完成手动验证：`pytest -m live` 3 passed；CLI 跑通"统计华东区9月的销售额，做成表格"，走慢通道 6 轮，检查 pass，约 15k 输入 token（其中 11k 命中缓存）、0.9k 输出、8 秒。
- 已扫描提交内容，录制的契约响应里没有密钥。
- 模型配置：agent 和 param_filler 用 `deepseek-flash`（非思考模式），forge 用 `deepseek-v4-pro`（思考模式，effort 为 high）。来源是 2026-10-20 的 DeepSeek 官方文档，并用 `/models` 接口核对过。
- 主要约定（后续 ticket 沿用）：
  - 检查器的输入是 `Outcome{answer, artifacts}`，产物由 `ToolHost` 收集。
  - `Request` 增加了可选的 `scenario` 和 `truth` 字段。
  - 测试夹具在 `tests/support/`，包括 `ScriptedLLM`、`s1_cold_start_script` 和 `build_harness`。
  - 事件类型集中写在 `events.EventType` 里。
- 已知偏离：
  - S1 检查器比较宽松，只要导出的表格或图表里有一个数值与期望一致就判 pass。如果评测出现误判，再收紧。
  - `write_excel` 实际写出的是 CSV 文件。
  - DeepSeek 适配器还没有重试逻辑。
