.DEFAULT_GOAL := help
.PHONY: help install lint format test test-integration up ingest logs down

help: ## List available targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  %-17s %s\n", $$1, $$2}'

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

test: ## Run the unit tests (no network, no databases)
	uv run pytest

test-integration: ## Run tests against the local databases (needs `make up`)
	uv run pytest -m integration

up: ## Build and start MariaDB, MongoDB and the API; wait until healthy
	@test -f .env || { echo "Missing .env: run 'cp .env.example .env' and fill it in."; exit 1; }
	docker compose up -d --build --wait

ingest: ## Run the whole pipeline once (IMDb, Wikidata, TMDB, build)
	docker compose run --rm --build ingest

logs: ## Follow the API logs
	docker compose logs -f api

down: ## Stop everything (data stays in Docker volumes)
	docker compose --profile jobs down
