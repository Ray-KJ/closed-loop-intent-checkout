COMPOSE ?= docker compose

.PHONY: help env setup up down logs status db-up db-down frontend core llm \
        check frontend-check core-check llm-check smoke local-frontend-setup local-frontend-check

help:
	@echo "make up      Build and start Frontend, Core, LLM and PostgreSQL"
	@echo "make check   Run frontend checks and service boundary tests"
	@echo "make smoke   Verify live services and the frontend proxy"
	@echo "make down    Stop services; keep database and dependency volumes"

env:
	@test -f .env || cp .env.example .env
	@test -f core/.env || cp core/.env.example core/.env
	@test -f llm/.env || cp llm/.env.example llm/.env

setup: env
	$(COMPOSE) build

up: env
	$(COMPOSE) up -d --build --wait

down:
	$(COMPOSE) down

logs:
	$(COMPOSE) logs -f --tail=100 frontend core llm db

status:
	$(COMPOSE) ps -a

db-up: env
	$(COMPOSE) up -d --wait db

db-down:
	$(COMPOSE) stop db

frontend: env
	$(COMPOSE) up -d --build --wait frontend

core: env
	$(COMPOSE) up -d --build --wait core

llm: env
	$(COMPOSE) up -d --build --wait llm

check: frontend-check core-check llm-check

frontend-check: env
	$(COMPOSE) run --build --rm --no-deps frontend sh -c 'npm ci --offline --no-audit --no-fund && npm run lint && npm run test && npm run build'

core-check: env
	$(COMPOSE) up -d --wait db
	$(COMPOSE) run --build --rm --no-deps -e TEST_BRANCH=ci core sh -c 'uv sync --locked && uv run --frozen ruff check . && uv run --frozen pytest'

llm-check: env
	$(COMPOSE) run --build --rm --no-deps llm sh -c 'uv sync --locked && uv run --frozen ruff check . && uv run --frozen pytest'

smoke:
	$(COMPOSE) exec -T core uv run --frozen python - < scripts/smoke.py

local-frontend-setup:
	npm --prefix frontend ci

local-frontend-check:
	npm --prefix frontend run lint
	npm --prefix frontend run test
	npm --prefix frontend run build
