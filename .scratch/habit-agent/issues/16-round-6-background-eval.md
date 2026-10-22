# 16 回合 6：后台评测、累计曲线与回本点

Status: done
Type: task
Blocked by: 10, 13

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

演示服务可以在后台启动一次评测运行（快通道开和基线两组），通过 eval_progress 事件推送进度。前端展示两组累计 token 和耗时曲线、回本点标记、汇总表，与设计文档 2.3 节的目标对照。评测与交互式演示使用各自独立的技能库。

## Acceptance criteria

- [x] HTTP/SSE seam：启动后台评测后能收到进度事件，结束后能取得报告；后台评测运行时交互式演示仍可使用
- [x] 前端归约 seam：给定进度事件，曲线数据和回本点正确
- [x] 浏览器中能看到曲线随进度增长（手动验证）

## Blocked by

- 10 评测集生成、评测运行与报告（`10-eval-set-run-report.md`）
- 13 演示服务与双栏主界面（`13-demo-server-two-lane-ui.md`）

## Comments

验收（Orchestrator，2026-10-22，合入 90b803b）：
- 后端：`eval_service.py`（BackgroundEval，两组各自线程与客户端并行跑；运行目录 `runtime/evals/<run_id>/`，与 `runtime/demo/` 隔离；重复启动返回 409 `eval_running` 并带进行中运行；可读回已有运行，包括命令行跑出的）。接口 `/api/evals/sets`、`POST /api/evals`（可选 set、limit）、`/api/evals/current`、`/api/evals/runs[/{id}[/report|/report.md]]`。
- 事件：`eval_started` / `eval_progress`（单条成本、学习成本、累计总账、到目前为止的汇总）/ `eval_finished`（汇总、三个口径的回本点、§2.3 目标对照）。14 遗留的判卷结果放在 `metrics_updated.check`，结论条显示“判卷：通过 / 没通过”。
- 运行器：一条用例的意外异常记为 path=error，评测继续跑完；根因（草稿 schema 里列表型 type 导致 TypeError）在 `forge/draft.py` 修复。
- 前端：`lib/eval-state.ts` / `lib/eval-view.ts` 纯函数（曲线配对、回本点、“尚未回本”等如实文案、汇总表），`EvalPanel` 为“回合 6 · 后台评测”标签页。
- 真实小评测（s1-smoke 前 8 条，两组并行 3 分 46 秒）：快通道组命中率 40%、误匹配 0%、陷阱拒绝 100%、成功率 80%（基线 100%）；学习占快通道组总金额 88%，8 条内三个口径都未回本，界面如实显示。截图 `.scratch/habit-agent/assets/round-6-{empty,running,progress,finished,loaded}.png`。
- Orchestrator rebase 到 c113b87（含 09、11、15），解决 app.py / evals/runner.py / App.tsx 冲突：保留两边的端点与错误映射；横幅改用 15 的 `verdict`（它基于 `conclusion`，判卷句照样显示）；后台评测每组的 `LaneBackends` 带上 11 的降级打分后端；15 的 evolution-fixtures 补 `check: null`。`make check` 全绿（pytest 312 passed / 4 deselected，vitest 67 passed，pyright 0 errors）。
- 遗留给 18：快通道组成功率低于基线的那条是慢通道偶发错误，§2.3“成功率 ≥ 基线”需多跑几遍看方差；回合 6 正式演示前提前跑一份完整运行，用“已有运行 → 读回”展示作备份。
