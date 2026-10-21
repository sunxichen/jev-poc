# 13 演示服务与双栏主界面

Status: done
Type: task
Blocked by: 05, 12

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

实现演示服务（FastAPI）：提交自由请求、SSE 事件流、忙碌状态（处理中或技能工坊工作中拒绝新请求）。前后端共享一份事件类型定义。前端：事件流先经过纯函数归约成界面状态，再渲染双栏主界面（左栏快通道决策、右栏慢通道步骤）、参数来源标签、本次计量条，视觉按 12 选定的方案，用 Framer Motion 体现两栏的节奏差异。

## Acceptance criteria

- [x] HTTP/SSE seam：提交一条请求后，事件流按"收到请求 → 决策或步骤 → 结果 → 计量"的顺序输出，格式符合共享定义；忙碌时提交返回忙碌错误
- [x] 前端归约 seam：给定一段事件序列，得到预期的界面状态（vitest）
- [x] 浏览器中发出一条请求，能看到两栏实时更新（手动验证）

## Blocked by

- 05 快通道命中（S1）（`05-fast-path-hit-s1.md`）
- 12 UI 视觉原型（2 到 3 版）（`12-ui-visual-prototypes.md`）

## Comments

### 验收记录（Orchestrator，2026-10-21）

- 实现：w13（Opus），commit `6596358`（依次 rebase 到 08、06、07 之后，每次按真实发出的事件补齐共享 schema）。
- `make check`：ruff、pyright 0 errors，pytest 190 passed / 4 deselected，vitest 24 passed，前端构建通过。
- HTTP/SSE seam：`POST /api/requests` + `GET /api/events`（SSE，新连接先补发历史），事件顺序“收到请求 → 决策或步骤 → 结果 → 计量”，每条事件按 `event_schema.py` 校验；处理中或技能工坊工作中提交返回忙碌错误（“正在学习……”）。
- 共享事件定义：`backend/habit_agent/event_schema.py` 是唯一来源，`make gen-events` 生成 `frontend/src/lib/events.generated.ts`；测试走主入口 seam，逐条校验 05/06/07/08 实际发出的事件（命中、回退、归纳、修复升级/被拒、反问、暂存提交/丢弃）。
- 前端：纯函数 reducer（`demo-state.ts`）+ 视图文案（`demo-view.ts`），vitest 覆盖冷启动、命中、修复升级、反问、暂存提交/丢弃。视觉按 12 选定的 C 控制台版，浏览器手动验证两栏实时更新（截图与原始验收一致）。
- 演示运行时注册 S1 + S3（`S3Scenario.open_or_create(runtime/demo/scenarios/s3)`）。

遗留给后续 ticket：
1. 演示服务尚未接入反问回答方（`clarify=None`），快通道缺参数仍以 param_missing 回退，慢通道无 ask_user；界面输入/剧本回答由 14 接入。
2. 技能进化面板（时间线、diff）属于 15。
3. 演示服务不含录制回放层（按约定）。
