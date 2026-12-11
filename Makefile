.PHONY: install test lint format fe-lint fe-build verify up down logs sample llm-smoke dev-backend dev-frontend task-start task-done task-block task-note tracker

PY := .venv/bin
# Port for `make dev-backend`, e.g. `make dev-backend DEV_PORT=8010` if 8000 is taken.
DEV_PORT ?= 8000

install:
	python3 -m venv .venv
	$(PY)/pip install -q --upgrade pip
	$(PY)/pip install -q -r backend/requirements-dev.txt
	cd frontend && npm install
	test -f .env || cp .env.example .env

test:
	$(PY)/pytest

lint:
	$(PY)/ruff check backend tests scripts
	$(PY)/ruff format --check backend tests scripts

format:
	$(PY)/ruff format backend tests scripts
	$(PY)/ruff check --fix backend tests scripts

fe-lint:
	cd frontend && npm run lint

fe-build:
	cd frontend && npm run build

# Full quality gate: run before marking any task done.
verify: lint test fe-lint fe-build
	docker compose config -q
	@echo "verify: OK"

up:
	docker compose up --build -d

down:
	docker compose down

logs:
	docker compose logs -f backend

sample:
	$(PY)/python scripts/send_sample_webhook.py

# Manual check of the real LLM API with the key in .env (never run by tests).
llm-smoke:
	$(PY)/python scripts/llm_smoke.py

dev-backend:
	cd backend && ../$(PY)/uvicorn app.main:app --reload --port $(DEV_PORT)

dev-frontend:
	cd frontend && npm run dev

# Task tracker (docs/TASK_TRACKER.md). Example: make task-start T=T-02
task-start:
	$(PY)/python scripts/task.py start $(T) "$(R)"

task-done:
	$(PY)/python scripts/task.py done $(T) "$(R)"

task-block:
	$(PY)/python scripts/task.py block $(T) "$(R)"

task-note:
	$(PY)/python scripts/task.py note $(T) "$(R)"

tracker:
	$(PY)/python scripts/task.py status
