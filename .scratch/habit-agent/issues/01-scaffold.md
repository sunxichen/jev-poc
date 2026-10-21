# 01 工程骨架

Status: done
Type: task
Blocked by: —

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

搭好单仓库：后端是 Python 3.12 包（uv、ruff、pyright basic、pytest），前端是 React + Vite + TypeScript 应用（pnpm、Tailwind、shadcn/ui、vitest）。`make dev` 同时启动 FastAPI 和 Vite，前端页面显示后端通过 SSE 推送的心跳，打通前后端的最小路径。提供 `.env.example`（TYPESAFE_API_KEY、DEEPSEEK_API_KEY、DEEPSEEK_BASE_URL），`.env`、运行时技能库目录和评测产物目录不入库。（仓库已在规划阶段 git init 并提交了文档。）

## Acceptance criteria

- [ ] `make check` 依次运行 ruff、pyright、pytest、vitest、`pnpm build`，全部通过
- [ ] `make dev` 启动后，浏览器页面能看到每秒刷新的 SSE 心跳
- [ ] `.env.example` 列出全部所需变量，`.gitignore` 排除 `.env`、运行时技能库和评测产物
- [ ] 默认 pytest 不联网；`pytest -m live` 标记已注册

## Blocked by

None - can start immediately

## Comments

### 2026-10-21 Orchestrator 验收

- 实现者：worker w01（deepseek-v4.1-flash）。
- `make check` 由 Orchestrator 复跑通过：ruff、ruff format、pyright 0 错误、pytest 3 passed / 1 deselected（live）、vitest 4 passed、`pnpm build` 成功。
- worker 实测：`make dev` 的 SSE 心跳每秒一条，经 Vite 代理可用，无头浏览器读到计数增长。
- 约定：运行时技能库放 `runtime/`（建议 `runtime/skills/`），评测产物放 `runs/`，两者都已被 git 忽略。`Settings` 从仓库根目录的 `.env` 读取配置。
- 留给后续 ticket：共享事件类型在引入事件总线时再定义（13）；Vite 默认只监听 `localhost`。
