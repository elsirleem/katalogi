# Katalogi

[![CI](https://github.com/elsirleem/katalogi/actions/workflows/ci.yml/badge.svg)](https://github.com/elsirleem/katalogi/actions/workflows/ci.yml)
[![Deploy](https://github.com/elsirleem/katalogi/actions/workflows/deploy.yml/badge.svg)](https://github.com/elsirleem/katalogi/actions/workflows/deploy.yml)

**A movie and series metadata platform on GCP.** Every night it pulls titles from TMDB, IMDb and Wikidata, works out which records describe the same film or series, merges them into one *golden record* per title, and serves those records through a REST API with semantic search. All infrastructure is in Terraform. It started as a local Docker stack with MariaDB, and was then migrated to BigQuery and MongoDB Atlas.

> **Status (2026-12-17):** all seven build phases are done. The pipeline runs unattended every night at 03:00 Helsinki time, and the API is live on Cloud Run.

## The problem

Three public sources each know part of the picture, and none of them agree on ids:

| Source | What it adds | Its id for *The Shawshank Redemption* |
|---|---|---|
| IMDb datasets | Titles, years, runtimes, ratings, Finnish titles | `tt0111161` |
| TMDB API | Finnish and English overviews, credits, where to stream it in Finland | `278` |
| Wikidata | The links between the other two, and country of origin | `Q172241` |

Katalogi links them by shared ids, falls back to fuzzy matching when ids are missing, and publishes one record per title. Each record says which rule matched it and how confident the match is. An app can then ask one API instead of three sources.

## At a glance

| | |
|---|---|
| Titles served | 2,998: the 3,000 most-voted IMDb movies and series (a config value), 2 left unmatched for review |
| Match rate | 99.9%: 2,997 linked through TMDB's IMDb id, 1 through Wikidata |
| Finnish coverage | Finnish overview on all 2,998 (145 machine-translated and flagged); Finnish title on 1,983 |
| API latency (id lookup) | p95 46 ms inside Cloud Run, 89 ms from Amsterdam: target was 200 ms |
| Semantic search | about 1.3 s, 80 ms when cached; five tested example queries below |
| Tests | 226 unit, 33 integration against real databases, 9 against the deployed API after every deploy |
| Cloud cost | €0.00 billed for December so far, under a €10/month budget with a kill switch |

## Architecture

```mermaid
flowchart LR
    subgraph sources [Sources]
        imdb[IMDb datasets]
        wd[Wikidata SPARQL]
        tmdb[TMDB API]
    end

    sched[Cloud Scheduler<br/>03:00] --> wf[Workflows<br/>daily-pipeline]
    wf --> ingest[Cloud Run jobs<br/>ingest-imdb · ingest-wikidata · ingest-tmdb]
    sources --> ingest
    ingest --> gcs[(GCS raw zone<br/>immutable, by date)]
    ingest --> raw[(BigQuery raw)]
    ingest -->|title-changed| ps{{"Pub/Sub"}}

    raw --> dbt[dbt in BigQuery<br/>staging → matching → golden_titles<br/>embeddings · similar titles]
    vertex[Vertex AI embeddings] <--> dbt
    dbt --> publish[publish job]
    publish --> atlas[(MongoDB Atlas)]
    ps --> sync[serving-sync] --> atlas

    atlas --> api[FastAPI on Cloud Run]
    dbt -.->|VECTOR_SEARCH| api
    api --> client(["Apps / curl"])
```

- **Nightly batch:** a workflow runs each Cloud Run job in turn. Ingest writes raw files to GCS and date-partitioned BigQuery tables. Then dbt matches, merges and tests the data, embeds it, and finds each title's similar titles. Finally `publish` copies the result to MongoDB Atlas.
- **Events in between:** each TMDB change is a Pub/Sub event. `serving-sync` applies it to Atlas straight away, and the next nightly build overwrites it with the full record ([ADR-0003](docs/adr/0003-batch-and-event-hybrid.md)).
- **Serving:** the API reads Atlas for lookups and lists, and asks BigQuery only for semantic search.
- **Around it:** Secret Manager for credentials, Cloud Monitoring alerts, a billing budget that can switch the public API off, and GitHub Actions with keyless deploys.

## Tech stack

| Layer | Tools |
|---|---|
| Language | Python 3.12, managed with uv |
| Ingestion | httpx with tenacity retries; Polars for the IMDb dumps; SPARQL for Wikidata |
| Raw storage | Google Cloud Storage (immutable, by date); BigQuery (date-partitioned tables) |
| Transformation | dbt on BigQuery: staging → entity resolution → marts, with data tests and source freshness |
| Serving | MongoDB Atlas; FastAPI, Pydantic and Uvicorn on Cloud Run |
| Events | Pub/Sub: push to a Cloud Run service, and a BigQuery subscription |
| Orchestration | Cloud Workflows and Cloud Scheduler, running Cloud Run jobs |
| AI | Vertex AI embeddings through BigQuery ML; BigQuery `VECTOR_SEARCH`; Cloud Translation |
| Infrastructure as code | Terraform (google, google-beta and mongodbatlas providers), state in GCS |
| Security | Secret Manager; Workload Identity Federation, so no service-account keys; one service account per workload |
| Observability | Structured JSON logs (structlog); Cloud Monitoring alerts in PromQL; a billing budget with a kill switch |
| CI/CD | GitHub Actions: lint, tests and Terraform plan on every PR; build, deploy and test on every merge; Artifact Registry |
| Code quality | ruff, mypy (strict), pytest, pre-commit |
| Local "on-prem" stack | Docker Compose with MariaDB 11.8 and MongoDB 8.0 |

## Try the API

The API is public but needs a key, which is shared privately. Interactive docs are at `/docs` on the API's URL.

```bash
URL=$(terraform -chdir=terraform/envs/dev output -raw api_url)
KEY=$(gcloud secrets versions access latest --secret=api-key --project=katalogi-dev)

curl -s -H "X-API-Key: $KEY" "$URL/titles/by-external/imdb/tt0111161"            # one golden record
curl -s -H "X-API-Key: $KEY" "$URL/titles?genre=Crime&year_from=2015&limit=5"      # filtered list
curl -s -H "X-API-Key: $KEY" "$URL/availability?provider=Netflix&limit=5"          # what's on a Finnish provider
curl -s -H "X-API-Key: $KEY" --get "$URL/search/semantic" --data-urlencode "q=mafia family saga"
```

| Endpoint | Purpose |
|---|---|
| `GET /health` | Liveness and MongoDB check (no key needed) |
| `GET /titles/{katalogi_id}` | Full golden record |
| `GET /titles/by-external/{source}/{id}` | Lookup by `imdb`, `wikidata`, `tmdb_movie` or `tmdb_tv` id |
| `GET /titles?q=&type=&year_from=&year_to=&genre=&limit=&cursor=` | Titles matching every filter given, most IMDb votes first. `q` matches words in the original, English or Finnish title, ignoring case and accents |
| `GET /titles/{katalogi_id}/similar?limit=` | The 10 nearest titles by meaning, with a score |
| `GET /search/semantic?q=&limit=` | Titles closest in meaning to a description, in English or Finnish |
| `GET /availability?region=FI&provider=&type=&limit=&cursor=` | Titles on a Finnish provider (`type`: `flatrate`, `rent` or `buy`) |
| `GET /availability/providers` | Provider names, with how many titles each has |

- **Paging:** lists return summaries and a `next_cursor`. Pass it back as `cursor` until it's `null`.
- **Errors:** always `{"error": {"code", "message", "request_id"}}`. Every response carries an `X-Request-ID`, which is also in the logs.
- **Limits:** each caller gets 60 requests a minute, 10 of them semantic searches. Over that, the answer is 429 with `Retry-After`.
- **A guided tour:** [`scripts/demo.sh`](scripts/demo.sh) runs these calls one step at a time, for a 2-minute demo.

## How it works

1. **Ingest** ([`src/katalogi/ingest`](src/katalogi/ingest), [`sources`](src/katalogi/sources)):
   - **IMDb:** the daily dumps, kept to movies and series with enough votes.
   - **Wikidata:** a SPARQL lookup of each IMDb id, in batches.
   - **TMDB:** each title in Finnish and English with credits and Finnish streaming providers, then only what TMDB's `/changes` feed lists each day after.
   - Clients retry with backoff and stay under the rate limits.
   - Raw data is never edited: each run writes new files, and each BigQuery partition holds the latest run of its date.
2. **Entity resolution** ([`dbt/models/intermediate`](dbt/models/intermediate), [ADR-0002](docs/adr/0002-entity-resolution.md)):
   - **Ids first:** TMDB's own IMDb cross-reference, then Wikidata's.
   - **Fuzzy fallback:** normalised title, year ±1, type and runtime ±10 min, scored and accepted above a threshold.
   - Each record keeps its `match.method` and `match.confidence`. Rejects go to `marts.match_rejects`.
   - `katalogi_id` is a stable hash of the IMDb id, or of the TMDB id when there is no IMDb id.
3. **Golden records** ([`golden_titles.sql`](dbt/models/marts/golden_titles.sql)): fields are merged by fixed precedence, e.g. the Finnish title comes from TMDB, else IMDb's Finnish alias. Ratings from IMDb and TMDB are kept side by side, never averaged.
4. **Serve:** `publish` makes Atlas exactly the build. It writes each record with its similar titles in one write, and removes titles the build dropped. The API reads Atlas through typed Pydantic schemas.
5. **AI:**
   - Vertex AI embeddings of each title's text, built incrementally in BigQuery.
   - Similar titles precomputed nightly with `VECTOR_SEARCH`.
   - Live semantic search, with every cost capped.
   - Missing Finnish overviews machine-translated and flagged `fi_ai_generated` ([ADR-0004](docs/adr/0004-bigquery-vector-search.md), [ADR-0010](docs/adr/0010-ai-features-on-a-free-account.md)).

### Example semantic searches

The top 5 for each query, from the dev API on 2026-12-17:

| Query | Top 5 (score) |
|---|---|
| `dark nordic crime series` | Dark (0.72) · The Killing (0.71) · Dept. Q (0.69) · The Sinner (0.69) · Fargo (0.68) |
| `a banker wrongly jailed for murder plans his escape` | The Shawshank Redemption (0.70) · Escape from Alcatraz (0.68) · Escape Plan (0.67) · The Fugitive (0.66) · The Great Escape (0.66) |
| `mafia family saga` | The Godfather (0.70) · The Godfather Part II (0.69) · The Family (0.68) · MobLand (0.68) · The Godfather Part III (0.67) |
| `dinosaurs brought back to life in a theme park` | Jurassic Park (0.72) · Jurassic World (0.70) · The Lost World: Jurassic Park (0.65) · Jurassic World: Fallen Kingdom (0.64) · Jurassic World: Dominion (0.64) |
| `elokuva sodasta ja ystävyydestä` (Finnish: "a film about war and friendship") | War Horse (0.73) · Saving Private Ryan (0.71) · We Were Soldiers (0.71) · Im Westen nichts Neues (0.70) · The Deer Hunter (0.70) |

- **What they show:** a plot described without its title finds it (Shawshank), Finnish queries match English text, and a theme finds a whole franchise.
- **The Nordic query:** the 3,000 most-voted titles include no Nordic crime series, so it finds dark crime series from elsewhere, two of them adapted from Danish originals (*The Killing*, *Dept. Q*).

## Reliability and data quality

- **dbt tests on every build:**
  - keys unique and not null;
  - relationships between layers;
  - source freshness, failing at 36 h;
  - a minimum match rate of 95%.
  - A failing test stops the run before `publish`, so Atlas keeps the last good build.
- **Alerts** (Cloud Monitoring, each with a runbook):
  - a job failed or was cancelled;
  - the daily pipeline failed;
  - no successful publish in 36 h;
  - over 5% server errors on a service;
  - the budget kill switch tripped.
  - Every alert is also published to Pub/Sub, and `make alerts-dev` lists the week's alerts.
- **Re-runs repair:** every job replaces its own data for the date, so running a date again fixes it with nothing to clean up by hand. `publish` refuses to delete more than 10% of the served titles in one go, because that looks like a broken build.
- **Tested by breaking it** (2026-12-17): a run was forced to fail its match-rate test. Both failure alerts fired, Atlas kept serving the previous build, and a plain re-run of the same date restored everything with no duplicates ([ADR-0011](docs/adr/0011-limits-alerts-and-the-kill-switch.md)).
- **Structured JSON logs** everywhere, with the request id on every API log line.

## Design decisions

Each choice is an Architecture Decision Record in [`docs/adr`](docs/adr):

| ADR | Decision |
|---|---|
| [0001](docs/adr/0001-serving-store-mongodb-atlas.md) | MongoDB Atlas, not Firestore, as the serving store: text search and filtered lists are native, and it runs the same locally |
| [0002](docs/adr/0002-entity-resolution.md) | Ids first, then a scored fuzzy match; stable `katalogi_id`s |
| [0003](docs/adr/0003-batch-and-event-hybrid.md) | A nightly batch for correctness, Pub/Sub events for freshness in between |
| [0004](docs/adr/0004-bigquery-vector-search.md) | Vector search in BigQuery, not a vector database: the embeddings already live there and nothing runs when idle |
| [0005](docs/adr/0005-people-from-tmdb-credits.md) | Directors and cast from TMDB credits, not IMDb's large people files |
| [0006](docs/adr/0006-terraform-layout-and-ci.md) | Terraform bootstrap and env roots; CI plans, a person applies |
| [0007](docs/adr/0007-orchestration-with-workflows.md) | Cloud Workflows to run the jobs in order, not Composer/Airflow |
| [0008](docs/adr/0008-mongodb-atlas-access.md) | Atlas credentials that never touch Terraform state |
| [0009](docs/adr/0009-api-on-cloud-run.md) | A public Cloud Run URL protected by an API key |
| [0010](docs/adr/0010-ai-features-on-a-free-account.md) | AI on a free-trial account: embeddings yes, Gemini text no, so Cloud Translation for Finnish overviews |
| [0011](docs/adr/0011-limits-alerts-and-the-kill-switch.md) | Per-caller limits, alerts on Google's own metrics, and a budget kill switch |

The on-prem to cloud migration, and how parity was proven, is in [docs/MIGRATION.md](docs/MIGRATION.md).

## Costs

Everything runs inside free tiers at this scope, and the budget reports €0.00 billed for December so far:

| Service | Use | Cost |
|---|---|---|
| Cloud Run | jobs run a few minutes a night; the services scale to zero | free tier |
| BigQuery | loads are free; queries are capped at 30 GiB a day, inside the free 1 TiB a month | free tier |
| Vertex AI embeddings | $0.035 to embed every title once; nightly, only changed titles | cents a month |
| Cloud Translation | at most 400,000 characters a month, below the free 500,000 | $0 |
| MongoDB Atlas M0 | 512 MB shared cluster | free |
| Artifact Registry | about 1.3 GB of images, over the free 0.5 GB | cents a month |
| Workflows, Scheduler, Pub/Sub, Monitoring | one run a night, a few messages | free tier |

- **Guardrails:** a €10/month budget emails at 50%, 90% and 100%. At 100%, `budget-guard` makes the public API private.
- **Per-request caps:** every semantic search is capped at 100 MiB billed.
- Details: [terraform/README.md](terraform/README.md#cost).

## Limitations

- **Small scope on purpose:** 3,000 titles, not the brief's 50–100k, to stay inside Atlas M0's 512 MB and BigQuery's free tier. The limit is one setting (`INGEST_LIMIT`). At full scope, vector search would need BigQuery's vector index (ADR-0004).
- **The fuzzy matcher is barely used** on this data: every title links by id. It has unit tests, and a stress test that matches every title as if it had no id link, in Python and in SQL, scored against the id links ([MIGRATION.md](docs/MIGRATION.md)).
- **Finnish overviews are translated, not written:** the free-trial billing account can't call Gemini text models (ADR-0010).
- **Only a dev environment.** A `prod` root would reuse the same modules.
- **Atlas is reached over the internet** with TLS and a generated password. Private networking needs a paid cluster (ADR-0008).
- **The request limits are per instance**, so a caller spread over all 3 instances gets up to 3× the limit. The budget kill switch reacts in hours, not seconds.
- **Alerts aren't emailed yet:** they open console incidents and Pub/Sub messages. Adding an address to `alert_emails` turns email on.
- **Unattended daily runs started on 2026-12-17**, so there isn't a long run history yet.

## Run it locally

The Phase 1 "on-prem" stack: MariaDB for raw data, MongoDB for golden records, the same API.

Requires Docker and `make`, plus a free [TMDB API Read Access Token](https://www.themoviedb.org/settings/api).

```bash
cp .env.example .env    # set the passwords, API_KEY and TMDB_READ_ACCESS_TOKEN
make up                 # build and start MariaDB, MongoDB and the API
make ingest             # run the pipeline once (a few minutes for 3,000 titles)

KEY=$(grep '^API_KEY=' .env | cut -d= -f2)
curl -s -H "X-API-Key: $KEY" http://127.0.0.1:8000/titles/by-external/imdb/tt0111161
```

- Interactive docs: http://127.0.0.1:8000/docs.
- Similar titles and semantic search need BigQuery, so locally they return empty and 503.
- `make down` stops everything. The data stays in Docker volumes.

## Deploy it

Everything on GCP and in Atlas is built by [Terraform](terraform/README.md), in region `europe-north1`:

- **`terraform/bootstrap`**, applied once per project:
  - the remote state bucket;
  - keyless GitHub Actions access through Workload Identity Federation;
  - a read-only CI identity, and a deploy identity only `deploy.yml` on `main` can use;
  - the budget and its notification topic.
- **`terraform/envs/dev`:** everything else, which can be destroyed and rebuilt freely:
  - storage: the raw bucket and BigQuery datasets;
  - messaging: Pub/Sub;
  - Secret Manager and Artifact Registry;
  - one service account per workload;
  - compute: the Cloud Run jobs and services, the workflow and its schedule;
  - the AI pieces, the alerts, and the Atlas cluster.

```bash
make plan-dev && make apply-dev   # review the saved plan, then apply exactly it
make deploy-dev                   # build and roll out the images (CI does this on every merge)
make pipeline-dev                 # run the nightly pipeline now
make test-dev                     # the API tests, against the deployed API
```

- **Pull requests:** CI lints and tests every one, and plans any Terraform change.
- **Merges to `main`:** each one deploys and then tests the live API.
- **Applies are run by a person** after reading the plan ([ADR-0006](docs/adr/0006-terraform-layout-and-ci.md)).
- **No service-account keys exist anywhere.**
- **First-time setup** is in [terraform/README.md](terraform/README.md#first-time-setup-once-per-gcp-project).

## Development

Requires [uv](https://docs.astral.sh/uv/).

```bash
make install            # Python 3.12 deps and pre-commit hooks
make lint test          # ruff, mypy (strict), unit tests: no network, no databases
make test-integration   # round-trips against the local databases (after `make up`)
uv run katalogi --help  # run single pipeline steps from your machine
make                    # list every target
```

```
src/katalogi/   sources/ ingest/ matching/ serving/ api/ ai/   the Python package
dbt/            staging → intermediate (matching) → marts, with tests
terraform/      bootstrap/, envs/dev/, modules/
migration/      the one-off MariaDB → GCS → BigQuery move
tests/          unit/, integration/, dev/ (against the deployed API)
docs/           adr/, MIGRATION.md
```

## Data sources and attribution

This product uses the [TMDB](https://www.themoviedb.org) API but is not endorsed or certified by TMDB.

- **TMDB:** titles, Finnish translations, credits. Streaming availability data is provided to TMDB by [JustWatch](https://www.justwatch.com).
- **IMDb:** information courtesy of IMDb (https://www.imdb.com). Used with permission, from the [non-commercial datasets](https://developer.imdb.com/non-commercial-datasets/), for personal and non-commercial use only.
- **Wikidata:** cross-reference ids and countries, [CC0](https://creativecommons.org/publicdomain/zero/1.0/).

This is a portfolio project; the data is not used commercially.
