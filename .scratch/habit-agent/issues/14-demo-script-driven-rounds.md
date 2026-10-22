# 14 剧本驱动、反问交互、环境操作与开关

Status: done
Type: task
Blocked by: 13, 06, 08

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

以 YAML 维护剧本，按设计文档第 15 节的回合 1 到 5 编写：每一步是预填请求、反问回答或环境操作。演示服务读取剧本并提供"下一步"；前端显示下一步内容，演示者点击发送即可，系统真实执行。反问时界面显示问题和预填回答。环境操作作为剧本步骤执行。界面提供快通道开关，并保留自由输入框。技能工坊工作时发送按钮显示"正在学习……"。

## Acceptance criteria

- [x] HTTP/SSE seam：按剧本顺序执行回合 1 到 5 的每一步，事件流中依次出现冷启动、命中、陷阱回退、反问、修复升级
- [x] 前端归约 seam：反问事件和忙碌事件得到正确的界面状态
- [x] 浏览器中只靠点击完成回合 1 到 5（手动验证，需要 key）

## Blocked by

- 13 演示服务与双栏主界面（`13-demo-server-two-lane-ui.md`）
- 06 反问（`06-clarification.md`）
- 08 修复、棘轮与环境变化（`08-repair-ratchet-env-change.md`）

## Comments

验收（Orchestrator，2026-10-22，合入 e1b7bf6）：
- 剧本 `backend/habit_agent/demo_script.yaml`（回合 1–5，步骤类型 request / answer / env），演示服务提供 /api/script/next|skip、/api/reset、/api/clarification、/api/env-changes、/api/switches；新事件 `env_changed`、`demo_reset`。界面回答方 `InteractiveResponder`（600 s 超时）接入快通道反问与慢通道 ask_user（ADR-0010）。
- 开关统一：`AgentConfig.fast_path_enabled / forge_enabled` 为默认值，`handle(fast_path=, forge=)` 逐次覆盖；演示中关快通道 = 基线（两者都关），与 10 的评测基线组一致。
- D1 缺参数问题已修：`fast_path/questions.py` 的 MATCH_TEXT 说明“参数缺失由后续步骤处理”，`forge/distill_system_prompt.md` 的 when_to_use / 前置条件不写死取值。真实 Jev 下回合 4 D1=0.94 → 反问 → fast_hit；回合 3 陷阱仍拒绝（none-of-the-above 0.96）。
- 真实 key + agent-browser 点完回合 1–5，截图 `.scratch/habit-agent/assets/round-*.png`（第一次尝试在 `assets/attempt1/`，慢通道判卷 fail 后重置重跑）。
- 我复跑 `make check`：ruff / pyright 0 错误，pytest 226 passed（4 live 跳过），vitest 36 passed，构建通过。
- 遗留：判卷结果无事件（交给 16）；agent-browser 视口 1024×640；慢通道产出偶尔判 fail 需重置；归档目录名用 UTC；11 的语言实验显示旧帧下 D1 仍把缺部门请求判 no_match，需在 18 用新帧复核。
