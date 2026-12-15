.DEFAULT_GOAL := help
.PHONY: help install lint format test up down

help: ## List available targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  %-10s %s\n", $$1, $$2}'

install: ## Install dependencies and the pre-commit git hooks
	uv sync
	uv run pre-commit install

lint: ## Lint, check formatting and type-check (no changes made)
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy

format: ## Auto-fix lint issues and format the code
	uv run ruff check --fix .
	uv run ruff format .

test: ## Run the test suite
	uv run pytest

up: ## Start the local stack (MariaDB, MongoDB) and wait until healthy
	@test -f .env || { echo "Missing .env: run 'cp .env.example .env' and set the passwords."; exit 1; }
	docker compose up -d --wait

down: ## Stop the local stack (data stays in Docker volumes)
	docker compose down
