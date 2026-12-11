.PHONY: help setup setup-memory frontend backend build backtest storage-up storage-down storage-ps storage-logs storage-check db-migrate db-current memory-init memory-seed

# Docker Desktop 本机运行组，运行凭证来自 backend/.env。
STORAGE_COMPOSE = docker compose --env-file backend/.env -f deploy/compose.local.yml

help:
	@echo "make setup          安装前后端依赖（首次运行）"
	@echo "make backend        启动 FastAPI：127.0.0.1:8000"
	@echo "make frontend       启动 Vue：127.0.0.1:5173"
	@echo "make build          检查 TypeScript 并构建前端"
	@echo "make backtest       离线回测 spread 方法（本地比分/盘口，不调模型）"
	@echo "make storage-up     构建并启动 DogHunt 网页、后端和 PostgreSQL + pgvector"
	@echo "make storage-down   停止 DogHunt 组，保留容器和卷"
	@echo "make storage-ps     查看存储容器状态"
	@echo "make storage-logs   跟随存储容器日志（Ctrl+C 退出）"
	@echo "make storage-check  检查网页、容器状态、数据库登录和 pgvector"
	@echo "make db-migrate     数据库迁移到最新版本（alembic upgrade head）"
	@echo "make db-current     查看数据库当前迁移版本"
	@echo "make memory-init    核对 pgvector 向量表与维度（建表走 db-migrate）"
	@echo "make memory-seed    写入固定父块目录（幂等）"
	@echo "make setup-memory   安装本机 BGE-M3 可选 Python 依赖；模型权重需另行准备"

setup:
	npm --prefix frontend ci
	cd backend && uv sync --locked

setup-memory:
	cd backend && uv sync --locked --extra embed

frontend:
	npm --prefix frontend run dev

backend:
	cd backend && uv run --locked uvicorn app.main:app --reload --reload-dir app --host 127.0.0.1 --port 8000

build:
	npm --prefix frontend run build

backtest:
	cd backend && uv run --locked python -m app.services.spread_pilot backtest

storage-up:
	$(STORAGE_COMPOSE) up -d --build --wait

storage-down:
	$(STORAGE_COMPOSE) stop

storage-ps:
	$(STORAGE_COMPOSE) ps

storage-logs:
	$(STORAGE_COMPOSE) logs -f --tail=100

storage-check:
	python3 scripts/check_storage.py

db-migrate:
	$(STORAGE_COMPOSE) exec -T backend alembic upgrade head

db-current:
	$(STORAGE_COMPOSE) exec -T backend alembic current

memory-init:
	$(STORAGE_COMPOSE) exec -T backend python -m app.services.memory init

memory-seed:
	$(STORAGE_COMPOSE) exec -T backend python -m app.services.memory seed --parents
