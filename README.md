# Katalogi

Unified movie and series metadata platform. Katalogi ingests TMDB, IMDb and Wikidata, matches the same title across all three into one golden record, and serves it through a REST API. It starts as a local Docker stack and is then migrated to GCP with Terraform.

> **Status:** Phases 0–4 done; next is Phase 5 (AI features). The local platform from Phase 1 runs as before, the same pipeline runs on GCP every day at 03:00 Helsinki time ([docs/MIGRATION.md](docs/MIGRATION.md)), and the API is on Cloud Run. The full brief and build phases are in [CLAUDE.md](CLAUDE.md).

## How it works (Phase 1)

```
make ingest:  IMDb dumps ──┐
              Wikidata ────┼─▶ MariaDB raw tables ─▶ matching ─▶ MongoDB golden records
              TMDB API ────┘   (one partition per day)            ▲
make up:                                                   FastAPI ┘  GET /titles/...
```

1. **IMDb:** download `title.basics`, `title.ratings` and `title.akas`; keep movies and series with at least `MIN_IMDB_VOTES` votes, most-voted first, up to `INGEST_LIMIT`.
2. **Wikidata:** look up each IMDb id to get its Wikidata item, TMDB id and country of origin.
3. **TMDB:** fetch each title once, with Finnish and English text, credits, IMDb cross-reference and Finnish streaming availability.
4. **Build:** link records by shared ids, fall back to fuzzy matching ([ADR-0002](docs/adr/0002-entity-resolution.md)), merge fields by the brief's precedence rules, upsert into MongoDB. Unmatched titles go to the `match_rejects` table.

Every step is idempotent for a given date: re-running replaces that date's data.

## Run it locally

Requires Docker and `make`. You also need a free [TMDB API Read Access Token](https://www.themoviedb.org/settings/api).

```bash
cp .env.example .env    # set the passwords, API_KEY and TMDB_READ_ACCESS_TOKEN
make up                 # build and start MariaDB, MongoDB and the API
make ingest             # run the pipeline once (a few minutes with the default 3,000 titles)
```

Then query the API (interactive docs at http://127.0.0.1:8000/docs):

```bash
KEY=$(grep '^API_KEY=' .env | cut -d= -f2)
curl -s -H "X-API-Key: $KEY" http://127.0.0.1:8000/titles/by-external/imdb/tt0111161
```

| Endpoint | Purpose |
|---|---|
| `GET /health` | Liveness and MongoDB check (no key needed) |
| `GET /titles/{katalogi_id}` | Full golden record |
| `GET /titles/by-external/{source}/{id}` | Lookup by `imdb`, `wikidata`, `tmdb_movie` or `tmdb_tv` id |
| `GET /titles?q=&type=&year_from=&year_to=&genre=&limit=&cursor=` | Titles matching every filter given, most IMDb votes first. `q` matches words in the original, English or Finnish title, ignoring case and accents |
| `GET /availability?region=FI&provider=&type=&limit=&cursor=` | Titles on a Finnish provider (`type`: `flatrate`, `rent` or `buy`) |
| `GET /availability/providers` | Provider names, with how many titles each has |

Lists return summaries and a `next_cursor`: pass it back as `cursor` for the next page, until it's `null`.

`make down` stops everything; data stays in Docker volumes.

## On GCP (Phase 3)

```
Cloud Scheduler 03:00 ─▶ Workflows "daily-pipeline", one Cloud Run job after another:
  ingest-imdb ─▶ ingest-wikidata ─▶ ingest-tmdb ─▶ transform (dbt) ─▶ publish
       │                                  │              │                │
       └──── GCS raw/{source}/{date}/ ────┤     BigQuery raw ─▶ staging ─▶ intermediate ─▶ marts.golden_titles
             + BigQuery raw.* partitions  │                                                       │
                                          └─▶ Pub/Sub title-changed ─┬─▶ raw.title_change_events  ▼
                                                                     └─▶ serving-sync ─▶ MongoDB Atlas
```

- **Same ingest code, cloud storage:** with `STORAGE_BACKEND=gcp` the jobs write gzipped NDJSON to the raw bucket and load it into date-partitioned BigQuery tables. TMDB is incremental: only titles its `/changes` feed lists are refetched, and each one is announced as a `title-changed` event.
- **Entity resolution in dbt:** the Python matching rules, ported to SQL (`dbt/`). The cloud build matches the local one exactly on this dataset; the fuzzy path is stress-tested against Python to bound the tolerance ([docs/MIGRATION.md](docs/MIGRATION.md)).
- **Batch + events:** `publish` copies the day's golden records to Atlas; between builds, `serving-sync` applies TMDB changes from the events, newest wins ([ADR-0003](docs/adr/0003-batch-and-event-hybrid.md)).
- **One identity per workload**, each with roles on the resources it touches; secrets from Secret Manager, read at start.

## The API on Cloud Run (Phase 4)

The same image serves the API from Cloud Run, scaling to zero when idle. Every merge to `main` deploys it and then runs [`tests/dev`](tests/dev/test_api.py) against it with the real data.

```bash
URL=$(terraform -chdir=terraform/envs/dev output -raw api_url)
KEY=$(gcloud secrets versions access latest --secret=api-key --project=katalogi-dev)
curl -s -H "X-API-Key: $KEY" "$URL/titles?q=shawshank&limit=1"
make test-dev    # the deployed API's tests, from your machine
make bench-dev   # id-lookup latency, client and app side
```

- **Public URL, private key.** Anyone can reach the URL, but every data endpoint needs the key, which Terraform generates into Secret Manager. Share it privately; don't publish it. Why public, and what that costs: [ADR-0009](docs/adr/0009-api-on-cloud-run.md).
- **Latency:** p95 is 46 ms in Cloud Run and 89 ms seen from Amsterdam, against a 200 ms target. Most of it is the round trip to Atlas.
- **Cold start:** after a while idle, the first request takes about 5 s while an instance starts. Before showing it to someone, open `/health` a minute ahead.

## Cloud infrastructure

All GCP infrastructure, and the Atlas cluster, is in [Terraform](terraform/README.md), region `europe-north1`:

- **`terraform/bootstrap`:** remote state bucket, keyless GitHub Actions access through Workload Identity Federation, a read-only CI identity, a deploy identity only `deploy.yml` on `main` can use, and a €10/month billing budget with alerts.
- **`terraform/envs/dev`:** raw-zone bucket, BigQuery datasets per dbt layer, Pub/Sub, Secret Manager, Artifact Registry, the Cloud Run jobs, `serving-sync` and the API, the daily workflow and its schedule, and MongoDB Atlas.
- **CI:** every pull request that touches `terraform/` is validated and planned against dev; applies are run by a person ([ADR-0006](docs/adr/0006-terraform-layout-and-ci.md)). Every merge to `main` that changes code builds the images and rolls them out (`make deploy-dev` does the same by hand).

No service-account keys exist anywhere.

## Development

Requires [uv](https://docs.astral.sh/uv/).

```bash
make install            # Python 3.12 deps and pre-commit hooks
make lint test          # ruff, mypy (strict), unit tests: no network, no databases
make test-integration   # round-trips against the local databases (after `make up`)
uv run katalogi --help  # run single pipeline steps from your machine
```

Run `make` on its own to list every target.

## Data sources and attribution

This product uses the [TMDB](https://www.themoviedb.org) API but is not endorsed or certified by TMDB.

- **TMDB:** titles, Finnish translations, credits. Streaming availability data is provided to TMDB by [JustWatch](https://www.justwatch.com).
- **IMDb:** information courtesy of IMDb (https://www.imdb.com). Used with permission, from the [non-commercial datasets](https://developer.imdb.com/non-commercial-datasets/), for personal and non-commercial use only.
- **Wikidata:** cross-reference ids and countries, [CC0](https://creativecommons.org/publicdomain/zero/1.0/).

This is a portfolio project; the data is not used commercially.
