.DEFAULT_GOAL := help
.PHONY: help install lint format test test-integration up ingest logs down tf-fmt tf-validate plan-dev apply-dev deploy-dev pipeline-dev test-dev bench-dev ai-costs-dev alerts-dev

# Terraform roots and modules that tf-validate checks.
TF_DIRS := terraform/bootstrap terraform/envs/dev $(wildcard terraform/modules/*)

DEV_PROJECT ?= katalogi-dev
DEV_REGION ?= europe-north1
# Terraform for dev also manages MongoDB Atlas: its service account comes from .env.
ATLAS_ENV = set -a && . ./.env && set +a && export TF_VAR_atlas_org_id="$$MONGODB_ATLAS_ORG_ID"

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

tf-fmt: ## Format all Terraform files
	terraform fmt -recursive terraform

tf-validate: ## Check Terraform formatting and validate every root and module (no cloud access)
	terraform fmt -check -recursive terraform
	@for dir in $(TF_DIRS); do \
		echo "validate $$dir"; \
		terraform -chdir=$$dir init -backend=false -input=false > /dev/null || exit 1; \
		terraform -chdir=$$dir validate -no-color || exit 1; \
	done

plan-dev: ## terraform plan for envs/dev, saved for apply-dev (needs gcloud ADC + Atlas vars in .env)
	terraform -chdir=terraform/envs/dev init -input=false
	@$(ATLAS_ENV) && terraform -chdir=terraform/envs/dev plan -input=false -out=dev.tfplan

apply-dev: ## Apply exactly the plan plan-dev saved: review it first
	@$(ATLAS_ENV) && terraform -chdir=terraform/envs/dev apply -input=false dev.tfplan

deploy-dev: ## Build, push and roll out the images to dev (what CI does on merge to main)
	PROJECT_ID=$(DEV_PROJECT) REGION=$(DEV_REGION) scripts/deploy.sh

pipeline-dev: ## Run the daily pipeline in dev now and wait (DATE=YYYY-MM-DD for another day)
	gcloud workflows run daily-pipeline --project=$(DEV_PROJECT) --location=$(DEV_REGION) \
		--data='$(if $(DATE),{"run_date": "$(DATE)"},{})'

# The dev API's URL and key, read when a target runs. The targets are @-quiet, so the
# command lines (and the key) are never echoed.
DEV_API_ENV = KATALOGI_API_URL="$$(gcloud run services describe api --region=$(DEV_REGION) --project=$(DEV_PROJECT) --format='value(status.url)')" \
	KATALOGI_API_KEY="$$(gcloud secrets versions access latest --secret=api-key --project=$(DEV_PROJECT))"

test-dev: ## Run the API tests against the deployed dev API (read-only; CI runs them after each deploy)
	@$(DEV_API_ENV) uv run pytest -m dev

bench-dev: ## Time id lookups on the dev API, client and app side (target: p95 < 200 ms)
	@$(DEV_API_ENV) uv run katalogi bench

alerts-dev: ## Alerts opened or closed in the last week (from the alerts topic), newest first
	@gcloud pubsub subscriptions pull alerts-log --project=$(DEV_PROJECT) --limit=50 --format=json \
		| uv run python -I -c 'import base64, json, sys; rows = [json.loads(base64.b64decode(m["message"]["data"]))["incident"] for m in json.load(sys.stdin)]; [print(i.get("started_at"), i.get("state"), "|", i.get("policy_name"), "|", i.get("summary", "")[:120]) for i in sorted(rows, key=lambda i: -int(i.get("started_at") or 0))]'

ai-costs-dev: ## The AI cost lines of every run in the last day: translations, then embeddings
	@gcloud logging read 'jsonPayload.event="ai_cost"' --project=$(DEV_PROJECT) --freshness=1d \
		--format='value(timestamp, resource.labels.job_name, jsonPayload)'
	@gcloud logging read 'jsonPayload.data.msg:"ai_cost"' --project=$(DEV_PROJECT) --freshness=1d \
		--format='value(timestamp, resource.labels.job_name, jsonPayload.data.msg)'
