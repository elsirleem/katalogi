# Katalogi

Unified movie and series metadata platform. Katalogi ingests TMDB, IMDb and Wikidata, matches the same title across all three into one golden record, and serves it through a REST API. It starts as a local Docker stack and is then migrated to GCP with Terraform.

> **Status:** Phases 0–6 done; next is Phase 7 (showcase). The local platform from Phase 1 runs as before, the same pipeline runs on GCP every day at 03:00 Helsinki time ([docs/MIGRATION.md](docs/MIGRATION.md)), the API is on Cloud Run with semantic search and similar titles, and failures raise alerts. The full brief and build phases are in [CLAUDE.md](CLAUDE.md).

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
| `GET /titles/{katalogi_id}/similar?limit=` | The 10 nearest titles by meaning, with a score (GCP only; empty locally) |
| `GET /search/semantic?q=&limit=` | Titles closest in meaning to a description, in English or Finnish (GCP only; 503 locally) |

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

## AI features (Phase 5)

```
nightly   golden_titles ─▶ ai-overviews ─▶ Cloud Translation ─▶ ai.fi_overviews ─▶ (dbt) overview.fi, flagged
          golden_titles ─▶ title_embeddings ─▶ title_similar ─▶ publish ─▶ MongoDB "similar"
                           (Vertex AI via        (VECTOR_SEARCH,
                            BigQuery ML)          top 10 each)
per call  /search/semantic ─▶ BigQuery: embed the query + VECTOR_SEARCH ─▶ summaries from MongoDB
```

- **Embeddings:** every title's names, type, year, genres and overview, embedded by Vertex AI's `gemini-embedding-001` (768 dimensions) through a BigQuery ML remote model. dbt re-embeds only titles whose text changed.
- **Similar titles:** computed nightly for every title, so `/similar` is a plain MongoDB lookup.
- **Semantic search:** live. One BigQuery query embeds the text you send and finds the nearest titles: about 1.3 s seen from Amsterdam, 80 ms for a repeat answered from the cache. Every search is capped: at most 100 MiB billed per query, and daily BigQuery quotas for the API and the project.
- **Finnish overviews:** 145 titles had an English overview but no Finnish one from TMDB. `ai-overviews` translates them with Cloud Translation, at most 50 a night, flagged `overview.fi_ai_generated` with the method in `lineage.ai_generator` (`cloud-translation-v3/nmt@1`). All 145 are done; new titles are translated the night they arrive. TMDB's Finnish always wins.
- **Free-account constraints:** the billing account is a free trial, which can't call Gemini text models. Translation stands in for generated synopses ([ADR-0010](docs/adr/0010-ai-features-on-a-free-account.md)).

```bash
curl -s -H "X-API-Key: $KEY" --get "$URL/search/semantic" --data-urlencode "q=mafia family saga" -d limit=5
curl -s -H "X-API-Key: $KEY" "$URL/titles/kt_958c9df0c86c28c5/similar?limit=5"   # The Shawshank Redemption
make ai-costs-dev   # the last day's AI cost lines
```

### Example searches

The top 5 for each query, from the dev API on 2026-12-17 (3,000 titles, most IMDb votes first):

| Query | Top 5 (score) |
|---|---|
| `dark nordic crime series` | Dark (0.72) · The Killing (0.71) · Dept. Q (0.69) · The Sinner (0.69) · Fargo (0.68) |
| `a banker wrongly jailed for murder plans his escape` | The Shawshank Redemption (0.70) · Escape from Alcatraz (0.68) · Escape Plan (0.67) · The Fugitive (0.66) · The Great Escape (0.66) |
| `mafia family saga` | The Godfather (0.70) · The Godfather Part II (0.69) · The Family (0.68) · MobLand (0.68) · The Godfather Part III (0.67) |
| `dinosaurs brought back to life in a theme park` | Jurassic Park (0.72) · Jurassic World (0.70) · The Lost World: Jurassic Park (0.65) · Jurassic World: Fallen Kingdom (0.64) · Jurassic World: Dominion (0.64) |
| `elokuva sodasta ja ystävyydestä` (Finnish: "a film about war and friendship") | War Horse (0.73) · Saving Private Ryan (0.71) · We Were Soldiers (0.71) · Im Westen nichts Neues (0.70) · The Deer Hunter (0.70) |

- **What the results show:** a plot described without the title's name finds it (Shawshank), a Finnish query matches titles described in English, and a theme finds a whole franchise.
- **The Nordic query:** the catalogue's 3,000 most-voted titles have no Nordic crime series, so the nearest are dark crime series from elsewhere, two of them from Danish originals (*The Killing*, *Dept. Q*). Countries aren't part of the embedded text yet.

### What it costs

Every run logs an `ai_cost` line per AI step:

| Step | Measured | Cost |
|---|---|---|
| Embedding all 2,998 titles (first run) | 231,240 tokens | $0.035 |
| Nightly embeddings | only titles whose text changed | cents a month |
| Finnish overviews | at most 50 titles a night, capped at 400,000 characters a month | $0: Cloud Translation's first 500,000 characters a month are free |
| One semantic search | 20 MiB of BigQuery | $0 inside the free 1 TiB a month (about 50,000 searches) |

## Hardening (Phase 6)

- **Request limits:** each caller may send 60 requests a minute, 10 of them semantic searches; over that, 429 with `Retry-After`. The caller is the address Google's front end adds, so a made-up `X-Forwarded-For` doesn't get around it.
- **Kill switch:** the billing budget publishes the month's spend to Pub/Sub. Once it reaches the €10 budget, `budget-guard` removes public access to the API, so strangers are turned away by Google, unbilled. `make plan-dev && make apply-dev` opens it again ([ADR-0011](docs/adr/0011-limits-alerts-and-the-kill-switch.md)).
- **Alerts** (Cloud Monitoring > Alerting), each with a runbook:
  - a job failed or was cancelled;
  - the daily pipeline failed;
  - no successful publish in 36 h;
  - over 5% server errors on a service;
  - the kill switch tripped.
  - Every alert is also published to the `alerts` topic: `make alerts-dev` lists the week's alerts.
- **Fresh sources or no build:** after ingest, `dbt source freshness` fails the run if any source's newest data is over 36 h old.
- **Re-runs repair:** every job replaces its own data for the date, and `publish` makes Atlas exactly the build: it writes each title with its similar titles in one write, and removes titles the build dropped. Re-running a broken day fixes it, with nothing to clean up by hand.
- **Tested by breaking it** (2026-12-17): a run forced to fail its match-rate test fired both failure alerts, and a plain re-run of the same date restored everything with no duplicates (ADR-0011).
- **`make bench-dev`** waits out a 429 instead of failing, so its 300 lookups take about 5 minutes.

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
