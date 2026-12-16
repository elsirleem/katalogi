# ADR-0007: Orchestrate the daily pipeline with Cloud Workflows

- **Status:** Accepted
- **Date:** 2026-12-16

## Context

The cloud pipeline is five steps that must run in order, each only after the previous one
succeeded: ingest IMDb, ingest Wikidata (it needs the IMDb ids), ingest TMDB (it needs the
Wikidata ids), dbt build, publish. The brief says Cloud Run jobs triggered by Cloud
Scheduler. The usual options:

- **One Cloud Scheduler job per step**, spaced out in time. There's no real dependency: a slow
  or failed step doesn't stop the next one, so a half-built day can be published.
- **One job that runs every step.** Simple, but one identity with every step's permissions,
  one image for both the app and dbt (their dependencies conflict), and no per-step retry.
- **Cloud Composer (Airflow).** Real dependencies and a UI, but an always-on environment that
  costs hundreds of euros a month.
- **Cloud Workflows**, started by one Cloud Scheduler job. It calls each Cloud Run job and waits
  for it, and it's serverless: the first 5,000 steps a month are free.

## Decision

Cloud Scheduler starts one workflow, `daily-pipeline`, at 03:00 Europe/Helsinki. The workflow
(`terraform/envs/dev/workflows/daily_pipeline.yaml`) runs each Cloud Run job with the run date
as an argument, waits for it, and stops at the first failure.

- **Each step keeps its own identity.** The workflow's service account can only start the jobs
  (`roles/run.jobsExecutorWithOverrides` on each one) and watch them (`roles/run.viewer`). The
  scheduler's account can only start the workflow (`roles/workflows.invoker`).
- **The scheduler job is in `europe-west1`**, the workflow and the jobs in `europe-north1`:
  Cloud Scheduler isn't offered in `europe-north1`. The scheduler only sends one request a day
  to start the workflow, so where it runs doesn't matter.
- **The run date is an argument**, today in UTC by default. `make pipeline-dev DATE=...` re-runs
  or backfills a day. Every job replaces its own data for the date, so a re-run is safe.

## Consequences

- A failed step leaves the serving store on yesterday's build instead of a partial one. Phase 6
  adds an alert on failed workflow executions.
- The order lives in one readable YAML file, not in cron times.
- No UI for history beyond the Workflows console and Cloud Logging. Enough for five steps.
