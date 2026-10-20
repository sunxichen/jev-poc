# 01 工程骨架

Status: ready-for-agent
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
