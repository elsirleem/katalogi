# Katalogi

Unified movie and series metadata platform. Katalogi ingests TMDB, IMDb and Wikidata, matches the same title across all three into one golden record, and serves it through a REST API. It starts as a local Docker stack and is then migrated to GCP with Terraform.

> **Status:** Phase 2 (Terraform foundation on GCP). The local platform from Phase 1 runs as before. The full brief and build phases are in [CLAUDE.md](CLAUDE.md).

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

`make down` stops everything; data stays in Docker volumes.

## Cloud infrastructure

All GCP infrastructure is in [Terraform](terraform/README.md), region `europe-north1`:

- **`terraform/bootstrap`:** remote state bucket, keyless GitHub Actions access through Workload Identity Federation, a read-only CI identity, and a €10/month billing budget with alerts.
- **`terraform/envs/dev`:** raw-zone bucket, BigQuery datasets per dbt layer, the `title-changed` Pub/Sub topic feeding BigQuery, and Secret Manager secrets.
- **CI:** every pull request that touches `terraform/` is validated and planned against dev. Applies are run by a person ([ADR-0006](docs/adr/0006-terraform-layout-and-ci.md)).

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
