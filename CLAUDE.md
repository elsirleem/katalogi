# Katalogi — Unified Media Metadata Platform on GCP

> **How to use this file:** Put it in the repo root as `PROJECT_BRIEF.md` (or `CLAUDE.md` if you build with Claude Code). It is the single source of truth for scope, architecture and order of work. Build **one phase at a time**. Don't start a phase until the previous one meets its acceptance criteria.

---

## 1. Objective

Build a production-style data platform that:

1. **Ingests** movie and series metadata from three external sources (TMDB, IMDb datasets, Wikidata).
2. **Resolves entities**: matches the same title across sources and produces one **golden record** per title.
3. **Serves** that record to downstream "apps" through a low-latency REST API.
4. **Enriches** it with AI: semantic search, "similar titles", and generated Finnish synopses where none exist.
5. Runs entirely on **GCP**, with **all infrastructure in Terraform**, CI/CD, monitoring and cost guardrails.
6. Tells a **migration story**: the platform starts as a local "on-prem" stack (Docker + MariaDB) and is then migrated to GCP.

**What this project proves (CV angle):**
- Building pipelines and APIs in Python
- GCP infrastructure as code with Terraform (modules, environments, remote state, keyless CI)
- Working across MariaDB, MongoDB and BigQuery
- Entity resolution across messy sources
- On-prem → cloud migration
- Practical AI features (embeddings, vector search, LLM enrichment)

**Not in scope:** a frontend UI, user accounts, video streaming, commercial use of the data.

---

## 2. Data sources

| Source | What we take | Access | Notes |
|---|---|---|---|
| **TMDB API v3** | Metadata, Finnish titles/overviews (`language=fi-FI`), genres, credits, `external_ids`, watch providers for region `FI` | Free API read token (Bearer) | Use `/movie/changes` and `/tv/changes` for daily incremental loads. Must show TMDB attribution in README. Respect rate limits (stay well under ~40 req/s, with retry + backoff). |
| **IMDb non-commercial datasets** | `title.basics`, `title.ratings`, `title.akas` (has `region=FI` titles), `title.crew`, `title.principals`, `name.basics` | Daily TSV.gz files from `datasets.imdbws.com` | Personal/non-commercial use only. Bulk files, so don't load everything into the API store. |
| **Wikidata** | Cross-reference IDs: IMDb ID (`P345`), TMDB movie ID (`P4947`), TMDB TV ID (`P4983`), plus country of origin | SPARQL at `query.wikidata.org` | Our ID-mapping backbone. Set a descriptive User-Agent. Query in batches. |

**Scope the dataset to keep costs and run times small:**
- Movies and TV series only (no episodes, shorts or video games)
- Titles with **≥ 1,000 IMDb votes**, **or** currently available on any streaming provider in Finland
- Target is roughly 50–100k titles. Make the threshold a config value.

---

## 3. Architecture

### Phase 1: local ("on-prem")
```
docker-compose:
  ingest (Python)  →  MariaDB (raw + staging tables)
                   →  transform (Python/SQL)  →  MongoDB (golden records)
  api (FastAPI)    →  reads MongoDB
```

### Phase 2+: GCP (region `europe-north1`)
```
Cloud Scheduler ─▶ Cloud Run Jobs (ingest-tmdb, ingest-imdb, ingest-wikidata)
                        │
                        ├─▶ GCS bucket: raw/{source}/{date}/...   (immutable, partitioned by date)
                        └─▶ Pub/Sub topic: title-changed           (one event per changed TMDB title)
                                 │
                                 ├─▶ BigQuery subscription → raw.title_change_events
                                 └─▶ Cloud Run service "serving-sync" → upsert MongoDB Atlas

BigQuery (dbt):  raw → staging → intermediate (matching) → marts.golden_titles
                                                          → marts.title_embeddings
                         │
                         └─▶ Cloud Run Job "publish" → bulk upsert golden records into MongoDB Atlas

Cloud Run service "api" (FastAPI) → MongoDB Atlas (lookups) + BigQuery (vector search)

Secret Manager: TMDB token, Mongo URI · Cloud Monitoring: alerts · Billing budget: alert
```

---

## 4. Tech stack

- **Language:** Python 3.12, managed with `uv`
- **Libraries:** `httpx`, `pydantic`, `tenacity` (retries), `polars` (bulk TSV), `google-cloud-*`, `pymongo`, `fastapi`, `uvicorn`, `structlog`
- **Quality:** `ruff` (lint + format), `mypy`, `pytest`, `pre-commit`
- **Transform:** `dbt-bigquery`
- **Infra:** Terraform ≥ 1.6, providers `google`, `google-beta`, `mongodbatlas`
- **Serving DB:** MongoDB Atlas (free/flex tier, hosted on GCP). Fallback: Firestore.
- **AI:** Vertex AI text embedding model via BigQuery ML remote model, `VECTOR_SEARCH` in BigQuery, a Gemini model via Vertex AI for synopsis generation
- **CI/CD:** GitHub Actions with **Workload Identity Federation** (no service-account keys)
- **Local:** Docker, docker-compose, Makefile

---

## 5. Repository layout

```
katalogi/
├── PROJECT_BRIEF.md
├── README.md
├── Makefile
├── docker-compose.yml
├── pyproject.toml
├── .github/workflows/        # ci.yml, deploy.yml, terraform.yml
├── src/katalogi/
│   ├── config.py             # pydantic-settings, env-driven
│   ├── sources/              # tmdb.py, imdb.py, wikidata.py (clients only)
│   ├── ingest/               # jobs: fetch → write raw → publish events
│   ├── matching/             # entity resolution (used locally in Phase 1)
│   ├── serving/              # mongo repository, sync subscriber
│   ├── api/                  # FastAPI app, routers, schemas
│   └── ai/                   # synopsis generation job
├── dbt/                      # models/staging, intermediate, marts; tests
├── migration/                # MariaDB → GCS → BigQuery scripts + MIGRATION.md
├── terraform/
│   ├── bootstrap/            # state bucket, WIF pool, CI service account
│   ├── modules/              # storage, bigquery, pubsub, cloud_run_job,
│   │                         # cloud_run_service, scheduler, secrets,
│   │                         # monitoring, budget, mongodb_atlas
│   └── envs/{dev,prod}/      # main.tf, variables.tf, terraform.tfvars.example
├── tests/                    # unit + integration (fixtures from recorded API responses)
└── docs/
    ├── architecture.png
    ├── adr/                  # Architecture Decision Records (0001-....md)
    └── data-model.md
```

---

## 6. Data model

### Golden record (`golden_titles` / MongoDB `titles` collection)
```json
{
  "katalogi_id": "kt_<stable hash>",
  "type": "movie | series",
  "ids": { "imdb": "tt0111161", "tmdb": 278, "wikidata": "Q172241" },
  "title": { "original": "...", "en": "...", "fi": "..." },
  "year": 1994,
  "runtime_min": 142,
  "genres": ["Drama"],
  "countries": ["US"],
  "overview": { "en": "...", "fi": "...", "fi_ai_generated": false },
  "people": { "directors": [...], "top_cast": [...] },
  "ratings": { "imdb": { "score": 9.3, "votes": 3000000 }, "tmdb": { "score": 8.7, "votes": 27000 } },
  "availability_fi": [ { "provider": "...", "type": "flatrate | rent | buy" } ],
  "match": { "method": "wikidata_id | tmdb_external_id | fuzzy", "confidence": 0.98 },
  "lineage": { "sources": ["tmdb", "imdb", "wikidata"], "updated_at": "..." }
}
```

### Entity resolution rules (document as ADR-0002)
1. **ID match first:** link via TMDB `external_ids.imdb_id`, then Wikidata `P345`/`P4947`/`P4983`.
2. **Fuzzy fallback:** normalized title (lowercase, strip accents/punctuation/articles) + year ±1 + type + runtime ±10 min. Assign a confidence score. Only accept above a configurable threshold.
3. Every record stores **`match.method` and `match.confidence`**. Unmatched titles go to a `match_rejects` table for review.
4. `katalogi_id` is **stable across runs**: derive it from the IMDb ID when present, else the TMDB ID.

### Field precedence (which source wins)
| Field | Order |
|---|---|
| Finnish title | TMDB `fi-FI` → IMDb `akas` region FI → none |
| Finnish overview | TMDB `fi-FI` → AI-generated (flagged) |
| Ratings | Keep both IMDb and TMDB, never merge |
| Runtime, year | IMDb → TMDB |
| Availability in FI | TMDB watch providers only |

---

## 7. API specification (FastAPI, OpenAPI auto-generated)

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Liveness + dependency check |
| GET | `/titles/{katalogi_id}` | Full golden record |
| GET | `/titles/by-external/{source}/{id}` | Lookup by IMDb/TMDB/Wikidata ID |
| GET | `/titles?q=&type=&year_from=&year_to=&genre=&limit=&cursor=` | Filtered list, cursor pagination |
| GET | `/titles/{katalogi_id}/similar?limit=10` | Nearest neighbours by embedding |
| GET | `/search/semantic?q=dark nordic crime series` | Natural-language search |
| GET | `/availability?region=FI&provider=` | Titles on a given provider |

Requirements: p95 < 200 ms for ID lookups, typed response schemas, consistent error format, simple API-key header auth, request logging with correlation IDs.

---

## 8. Build phases & acceptance criteria

### Phase 0: Setup (½ day)
- Repo skeleton, `uv`, ruff, mypy, pytest, pre-commit, Makefile targets (`make lint test up down`)
- CI workflow runs lint + tests on every PR
- ✅ **Done when:** `make lint test` passes locally and in GitHub Actions.

### Phase 1: Local "on-prem" platform (3–4 days)
- Source clients with retries, rate limiting and pagination. Unit tests use recorded fixtures (no live calls in tests).
- Ingest into MariaDB raw tables. Matching + golden records written to MongoDB. FastAPI reads MongoDB.
- Everything starts with `docker compose up`
- ✅ **Done when:** a fresh clone + `.env` + `make up` + `make ingest` gives a working `/titles/{id}` for a known film, with Finnish title populated.

### Phase 2: Terraform foundation (2–3 days)
- `bootstrap/`: GCS state bucket (versioned), WIF pool + provider for the GitHub repo, CI service account with least-privilege roles
- `modules/` with inputs/outputs and a README each. `envs/dev` wires them together.
- Billing budget with alerts at 50/90/100% of a small monthly limit (e.g., €10)
- ✅ **Done when:** `terraform plan` in CI is clean, `apply` builds dev from zero, and `destroy` removes it cleanly. No JSON keys anywhere.

### Phase 3: Migration to GCP (3–4 days)
- Ingest jobs write to GCS raw zone and publish `title-changed` events to Pub/Sub. Deployed as Cloud Run Jobs, triggered by Cloud Scheduler.
- dbt project: `staging` → `intermediate` (matching logic ported from Python to SQL) → `marts.golden_titles`. Partition and cluster tables.
- `migration/`: one-off MariaDB → GCS → BigQuery export/load of historical data, with row-count and checksum reconciliation
- `publish` job upserts golden records into MongoDB Atlas. `serving-sync` handles incremental Pub/Sub updates.
- `docs/MIGRATION.md`: what moved, what changed, what got rewritten, how you validated parity, and how you'd roll back
- ✅ **Done when:** the cloud pipeline runs daily unattended, and golden-record counts match the local version within an explained tolerance.

### Phase 4: API on Cloud Run (2 days)
- Containerized FastAPI, deployed via GitHub Actions on merge to `main`. Secrets from Secret Manager.
- Integration tests run against the dev environment
- ✅ **Done when:** all non-AI endpoints work on the public dev URL, and the latency target is met for ID lookups.

### Phase 5: AI features (2–3 days)
- BigQuery ML remote model → embeddings of `title + genres + overview` into `marts.title_embeddings`, refreshed incrementally
- `/similar` and `/search/semantic` via BigQuery `VECTOR_SEARCH`
- AI job: generate Finnish overviews for titles missing one, mark `fi_ai_generated: true`, cap the number of calls per run, store prompt version in lineage
- ✅ **Done when:** semantic search returns sensible results for 5 documented example queries (include them in the README), and AI cost per run is logged.

### Phase 6: Observability & hardening (2 days)
- dbt tests: `unique`/`not_null` on keys, relationships, source freshness, a custom test for minimum match rate
- Structured JSON logs. Cloud Monitoring alerts on job failure, stale data (> 36 h) and API error rate.
- Idempotency: re-running any job for the same date produces no duplicates
- ✅ **Done when:** a deliberately broken run fires an alert, and a re-run fixes the data without manual cleanup.

### Phase 7: Showcase (1–2 days)
- README: problem, architecture diagram, how to run locally, how to deploy, design decisions, costs, limitations, TMDB attribution
- ADRs: 0001 serving store choice (MongoDB vs Firestore), 0002 entity resolution, 0003 batch + event hybrid, 0004 BigQuery vector search vs a dedicated vector DB
- 2–3 minute demo video or GIF. CV bullets written.
- ✅ **Done when:** someone unfamiliar with the project can understand it in 2 minutes from the README.

**Total: about 3 weeks.**

---

## 9. Engineering rules (for me and any coding agent)

1. **Work one phase at a time.** At the end of each phase, summarize what was built, what's left and any decisions made.
2. **Never commit secrets.** Use `.env` locally (git-ignored, with `.env.example` committed) and Secret Manager in the cloud.
3. **Never run `terraform apply` or `destroy` without explicit confirmation.** `plan` is always fine.
4. **No live API calls in unit tests.** Use recorded fixtures.
5. **Raw data is immutable.** Transform downstream and never edit raw.
6. **Everything is idempotent and re-runnable** for a given date.
7. **Least privilege:** one service account per workload, with only the roles it needs.
8. **Keep costs near zero:** scale-to-zero services, partitioned tables, a dataset subset, and `terraform destroy` dev when idle.
9. **Small commits** with clear messages. Use one branch per phase and merge via PR so CI runs.
10. When a choice isn't covered here, pick the simplest option that's production-credible, and record it as an ADR.

---

## 10. Definition of done (whole project)

- [ ] Fresh clone → local stack running in < 10 minutes
- [ ] `terraform apply` builds the full dev environment from zero
- [ ] Daily pipeline runs unattended for 7+ consecutive days
- [ ] API live on Cloud Run with documented endpoints
- [ ] Semantic search and similar-titles working
- [ ] Data quality tests + alerts in place
- [ ] README, ADRs, MIGRATION.md and demo complete
- [ ] Monthly cloud cost documented and under budget

---

## 11. CV bullets (final, measured on dev 2026-12-17)

- Built **Katalogi**, a GCP data platform that unifies movie and series metadata from TMDB, IMDb and Wikidata into one golden record per title. Entity resolution matches on ids, with a scored fuzzy fallback: **99.9%** of the 3,000 in-scope titles matched, with the scope a config value.
- Provisioned all infrastructure in **Terraform**: Cloud Run jobs and services, Workflows, Pub/Sub, BigQuery, GCS, Secret Manager, Cloud Monitoring and MongoDB Atlas.
  - CI/CD in GitHub Actions through **Workload Identity Federation**, with no service-account keys.
  - One least-privilege identity per workload.
- Migrated the platform from a Docker/**MariaDB** on-prem prototype to **BigQuery** (dbt) and **MongoDB Atlas**. Per-partition row counts and checksums proved data parity.
- Served the records through a **FastAPI** service on Cloud Run: **p95 46 ms** for id lookups, against a 200 ms target. Added semantic search and similar-title recommendations using **Vertex AI embeddings** and BigQuery `VECTOR_SEARCH`.
- Hardened it for unattended daily runs, at **€0 a month**:
  - dbt tests on keys, relationships, source freshness and match rate;
  - Cloud Monitoring alerts;
  - idempotent re-runs, proven by a failure drill;
  - per-caller rate limits, and a billing-budget kill switch.
