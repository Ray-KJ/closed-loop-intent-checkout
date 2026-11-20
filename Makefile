COMPOSE ?= docker compose
NATIVE_COMPOSE = $(COMPOSE) -f compose.yaml -f compose.native.yaml
SETUP_CHECK = $(COMPOSE) run --build --rm --no-deps -v "$(CURDIR)/scripts:/checks:ro" core

.PHONY: help env setup up down logs status db-up db-down frontend core llm \
        check setup-check frontend-check core-check llm-check smoke db-password \
        native-up native-core native-down migrate local-frontend-setup local-frontend-check \
        llm-provider-check llm-parse-check llm-demo-parse-check llm-collect-check \
        llm-demo-judge-check llm-agent-check import-catalog demo-trap demo-funds demo-reset \
        eval-judge

help:
	@echo "make up      Build and start Frontend, Core, LLM and PostgreSQL"
	@echo "make check   Run frontend checks and service boundary tests"
	@echo "make smoke   Verify live services and the frontend proxy"
	@echo "make down    Stop services; keep database and dependency volumes"
	@echo "make native-up    Opt in to localhost DB/LLM ports for native development"
	@echo "make native-core  Also run Core with its localhost port"
	@echo "make db-password  Rotate an existing DB password without deleting data"
	@echo "make import-catalog  Load the prepared H&M catalog from data/catalog (run after make migrate)"
	@echo "make demo-trap  Plant the D40 demo trap (run after make import-catalog)"
	@echo "make demo-funds  Credit each demo user SGD 200 once from the seed account (run after make migrate)"
	@echo "make demo-reset  Empty the dev database and rebuild it ready for the demo (deletes passkeys)"

env:
	@sh scripts/setup-env.sh

db-password:
	@RELAY_COMPOSE="$(COMPOSE)" sh scripts/rotate-db-password.sh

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

native-up: env
	$(NATIVE_COMPOSE) up -d --build --wait db llm

native-core: env
	$(NATIVE_COMPOSE) up -d --build --wait core

native-down:
	$(NATIVE_COMPOSE) down

migrate: env
	$(COMPOSE) up -d --wait db
	$(COMPOSE) run --build --rm --no-deps core uv run --frozen alembic upgrade head

import-catalog: env
	$(COMPOSE) up -d --wait db
	$(COMPOSE) run --build --rm --no-deps -v "$(CURDIR)/data/catalog:/catalog:ro" core uv run --frozen python -m core.catalog_import /catalog

demo-trap: env
	$(COMPOSE) up -d --wait db
	$(COMPOSE) run --build --rm --no-deps core uv run --frozen python -m core.demo_trap

demo-funds: env
	$(COMPOSE) up -d --wait db
	$(COMPOSE) run --build --rm --no-deps core uv run --frozen python -m core.demo_seed

demo-reset: env
	$(COMPOSE) stop frontend core
	$(COMPOSE) up -d --wait db
	$(COMPOSE) run --build --rm --no-deps core uv run --frozen python -m core.demo_reset
	$(MAKE) migrate import-catalog demo-trap demo-funds
	$(COMPOSE) up -d --build --wait

check: setup-check frontend-check core-check llm-check

setup-check: env
	$(COMPOSE) config --format json | $(SETUP_CHECK) python /checks/check_compose.py
	$(NATIVE_COMPOSE) config --format json | $(SETUP_CHECK) python /checks/check_compose.py --native
	$(SETUP_CHECK) sh -c 'uv run --frozen ruff check --config /workspace/core/pyproject.toml /checks && python -m unittest discover -s /checks -p "test_setup_env.py"'

frontend-check: env
	$(COMPOSE) run --build --rm --no-deps -e VITE_API_MODE=demo frontend sh -c 'npm ci --offline --no-audit --no-fund && npm run lint && npm run test && npm run build'

core-check: env
	$(COMPOSE) up -d --wait db
	$(COMPOSE) run --build --rm --no-deps -v "$(CURDIR)/README.md:/workspace/README.md:ro" -v "$(CURDIR)/demo/README.md:/workspace/demo/README.md:ro" -v "$(CURDIR)/Makefile:/workspace/Makefile:ro" -e TEST_BRANCH=ci core sh -c 'uv sync --locked && uv run --frozen ruff check . && uv run --frozen ruff format --check . && uv run --frozen pytest'

llm-check: env
	$(COMPOSE) run --build --rm --no-deps llm sh -c 'uv sync --locked && uv run --frozen ruff check . && uv run --frozen pytest'

# Explicit live Groq request; kept out of make check and health checks.
llm-provider-check: env
	$(COMPOSE) run --build --rm --no-deps llm uv run --frozen python -m llm_service.check_provider

# Two live /parse requests (initial draft and follow-up), separate from offline checks.
llm-parse-check: llm
	$(COMPOSE) exec -T llm uv run --frozen python -m llm_service.check_parse

# Four D40 request extractions only; does not run agents, judge or checkout.
llm-demo-parse-check: llm
	$(COMPOSE) exec -T llm uv run --frozen python -m llm_service.check_demo_parse

# Four synthetic D40 soft checks only; consumes Groq quota, never creates a cart.
llm-demo-judge-check: llm
	$(COMPOSE) exec -T llm uv run --frozen python -m llm_service.check_demo_judge

# Judge agreement eval: live /judge verdicts vs eval/judge/cases.json labels; consumes
# Groq quota. Pass options with EVAL_ARGS, e.g. make eval-judge EVAL_ARGS="--runs 1 --limit 2".
eval-judge: env
	$(COMPOSE) run --build --rm --no-deps -v "$(CURDIR)/eval:/workspace/eval" llm uv run --frozen python -m llm_service.judge_eval $(EVAL_ARGS)

# Four live action proposals against synthetic history; no Core actions or purchases.
llm-agent-check: llm
	$(COMPOSE) exec -T llm uv run --frozen python -m llm_service.check_agent

# Proposed opt-in chat draft examples; consumes Groq quota, never creates mandates.
llm-collect-check: llm
	$(COMPOSE) exec -T llm uv run --frozen python -m llm_service.check_collection

smoke:
	$(COMPOSE) exec -T core uv run --frozen python - < scripts/smoke.py
	$(COMPOSE) exec -T llm python - < scripts/check_boundary.py

local-frontend-setup:
	npm --prefix frontend ci

local-frontend-check:
	npm --prefix frontend run lint
	npm --prefix frontend run test
	npm --prefix frontend run build
