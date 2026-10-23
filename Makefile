SHELL := /bin/bash

BACKEND_DIR := backend
FRONTEND_DIR := frontend
BACKEND_HOST := 127.0.0.1
BACKEND_PORT := 8000
FRONTEND_PORT := 5173

.PHONY: install check lint typecheck test test-backend test-frontend build-frontend dev gen-events

## 安装两端依赖
install:
	cd $(BACKEND_DIR) && uv sync
	cd $(FRONTEND_DIR) && pnpm install

## 依次运行 ruff、pyright、pytest、vitest、pnpm build
check: lint typecheck test test-frontend build-frontend

lint:
	cd $(BACKEND_DIR) && uv run ruff check .
	cd $(BACKEND_DIR) && uv run ruff format --check .

typecheck:
	cd $(BACKEND_DIR) && uv run pyright

## 默认不联网（pytest 配置 -m "not live"）
test: test-backend
test-backend:
	cd $(BACKEND_DIR) && uv run pytest

test-frontend:
	cd $(FRONTEND_DIR) && pnpm test

build-frontend:
	cd $(FRONTEND_DIR) && pnpm build

## 由后端事件定义生成前端 TypeScript 类型（pytest 会检查生成结果是否过期）
gen-events:
	cd $(BACKEND_DIR) && uv run python -c "from habit_agent.event_schema import main; main()"

## 同时启动 FastAPI 与 Vite（Vite 把 /api 代理到后端）
dev:
	@echo "FastAPI: http://$(BACKEND_HOST):$(BACKEND_PORT)  Vite: http://localhost:$(FRONTEND_PORT)"
	@( cd $(BACKEND_DIR) && exec uv run uvicorn habit_agent.app:app --host $(BACKEND_HOST) --port $(BACKEND_PORT) --reload --timeout-graceful-shutdown 1 ) & \
	backend_pid=$$!; \
	( cd $(FRONTEND_DIR) && exec pnpm dev --port $(FRONTEND_PORT) ) & \
	frontend_pid=$$!; \
	trap "kill $$backend_pid $$frontend_pid 2>/dev/null || true" INT TERM EXIT; \
	wait
