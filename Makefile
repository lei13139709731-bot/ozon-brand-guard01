PYTHON ?= python3.12
VENV := .venv
BIN := $(VENV)/bin

.PHONY: install dev test lint format typecheck migrate migration docker-up docker-down

install:
	$(PYTHON) -m venv $(VENV)
	$(BIN)/python -m pip install --upgrade pip
	$(BIN)/python -m pip install -e ".[dev]"

dev:
	$(BIN)/uvicorn app.main:app --reload

test:
	$(BIN)/pytest

lint:
	$(BIN)/ruff check .

format:
	$(BIN)/ruff format .
	$(BIN)/ruff check --fix .

typecheck:
	$(BIN)/mypy app

migrate:
	$(BIN)/alembic upgrade head

migration:
	$(BIN)/alembic revision --autogenerate -m "$(MSG)"

docker-up:
	docker compose up --build

docker-down:
	docker compose down
