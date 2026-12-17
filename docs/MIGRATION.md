# Migration: local "on-prem" stack → GCP

Katalogi started as a Docker stack: MariaDB for raw data, a Python build for entity resolution,
MongoDB for golden records. Phase 3 moves it to GCP: GCS and BigQuery for raw data, dbt for the
build, MongoDB Atlas for serving, all run daily by Cloud Workflows. This document records what
moved, what changed, what was rewritten, how parity was proven, and how to roll back.

## At a glance

| Concern | Local (Phase 1) | Cloud (Phase 3) |
|---|---|---|
| Raw data | MariaDB tables, one partition per `ingest_date` | GCS raw zone `raw/{source}/{date}/` + BigQuery `raw.*` tables partitioned by `ingest_date` |
| Ingest | `katalogi run` in Docker | The same code as three Cloud Run jobs, `STORAGE_BACKEND=gcp` |
| TMDB refresh | Every title, every run | Incremental: only titles TMDB's `/changes` lists, plus new ones |
| Change events | None | One `title-changed` Pub/Sub event per fetched title |
| Entity resolution | Python (`katalogi.matching`) | dbt SQL in BigQuery (`dbt/models/intermediate`) |
| Golden records | Written by the build | `marts.golden_titles`, copied to Atlas by the `publish` job |
| Serving store | MongoDB in Docker | MongoDB Atlas M0, plus `serving-sync` for events between builds |
| Orchestration | One command | Cloud Scheduler → Workflows → jobs in order ([ADR-0007](adr/0007-orchestration-with-workflows.md)) |
| Secrets | `.env` | Secret Manager, read by each job at start |

## What moved (data)

The one-off export copies every partition of every raw table from MariaDB to the cloud,
through the same `RawStore` code path a cloud ingest run uses: a gzipped NDJSON file in the
raw zone, then a BigQuery load job into that day's partition. Load jobs are free, and a re-run
replaces the same partition, so the export is idempotent.

| Table | 2026-12-15 rows |
|---|---|
| `imdb_title_basics` | 3,000 |
| `imdb_title_ratings` | 3,000 |
| `imdb_title_akas` (Finnish) | 3,222 |
| `wikidata_ids` | 3,007 |
| `tmdb_titles` | 2,998 |

Nothing in MariaDB is changed by the export: the local stack keeps working (that's the rollback).

## What changed (same code, new backends)

- **Storage is behind one interface.** `katalogi.storage.base.RawStore` has a MariaDB
  implementation and a GCS + BigQuery one (`storage/gcp.py`), chosen by `STORAGE_BACKEND`. The
  ingest jobs don't know which one they write to. Raw tables require a partition filter, so no
  query scans all history by accident.
- **TMDB became incremental.** In the cloud, `TMDB_INCREMENTAL=true`: a run asks `/changes`
  what changed since the last run and refetches only those titles in scope, plus titles never
  fetched. After 14 days without a run it falls back to a full refresh (TMDB's changes window).
  On day two of the cloud run, TMDB listed 11,248 changes; 491 were in scope, so the job made
  491 calls instead of 3,000 (62 s).
- **Every fetched title is announced.** After the raw row is stored, the job publishes a
  `title-changed` event carrying the parsed TMDB fields. A BigQuery subscription keeps every
  event in `raw.title_change_events`, and `serving-sync` applies them to Atlas
  ([ADR-0003](adr/0003-batch-and-event-hybrid.md)).
- **The serving store moved to Atlas.** The `publish` job reads `marts.golden_titles` with
  `list_rows` (no query, nothing billed) and upserts by `katalogi_id`, as the local build did.
  The connection string is written to Secret Manager by Terraform without passing through state
  ([ADR-0008](adr/0008-mongodb-atlas-access.md)).

## What got rewritten

**Entity resolution, from Python to SQL.** The rules of [ADR-0002](adr/0002-entity-resolution.md)
are ported to dbt:

| dbt model | Does what Python did in |
|---|---|
| `stg_imdb__titles`, `stg_tmdb__titles`, `stg_wikidata__ids` | `matching/records.py` (parsing, Finnish aka pick, translations, credits, providers) |
| `int_tmdb_id_links` | `matching/resolve.py`, id links and their rejects |
| `int_fuzzy_matches` + the `fuzzy_best_candidates` macro | `matching/fuzzy.py` |
| `int_matches`, `golden_titles`, `match_rejects` | `matching/resolve.py`, `matching/golden.py` |

`golden_titles` uses the API's record shape (STRUCTs and ARRAYs named like the Pydantic model),
so each row validates straight into a `GoldenTitle`. It's clustered by `katalogi_id`; raw tables
are partitioned by day and clustered by their keys.

Known differences, all on the fuzzy path:

1. **Title similarity:** Levenshtein (BigQuery `EDIT_DISTANCE`) instead of difflib's ratio,
   which has no SQL equivalent. Measured below.
2. **Ties** between equally good candidates go to the lowest IMDb id. Python keeps the first
   one it finds.
3. **Spacing combining marks** (category Mc, e.g. Devanagari vowel signs) are dropped by SQL's
   `\p{M}`. Python keeps them, and they then split words. Only matters for titles in those
   scripts with no id link.

## How parity was validated

Four checks, each runnable again (commands below).

**1. Raw data: row counts and checksums per partition.** Each row is turned into one canonical
text (numbers normalized, timestamps as UTC, JSON with sorted keys) and hashed. The hashes are
summed modulo 2^64, so row order doesn't matter but every value does. Computed the same way from
MariaDB and from BigQuery:

| Table | Partition | MariaDB | BigQuery | Checksum | Match |
|---|---|---|---|---|---|
| `raw_imdb_title_basics` | 2026-12-15 | 3,000 | 3,000 | `8d725942e3f632ba` | yes |
| `raw_imdb_title_ratings` | 2026-12-15 | 3,000 | 3,000 | `023b9153b31b0cb6` | yes |
| `raw_imdb_title_akas` | 2026-12-15 | 3,222 | 3,222 | `ed25c771c24412bd` | yes |
| `raw_wikidata_ids` | 2026-12-15 | 3,007 | 3,007 | `51d4e4a90ad1d9b4` | yes |
| `raw_tmdb_titles` | 2026-12-15 | 2,998 | 2,998 | `372648db006b8508` | yes |

**2. Golden records: field by field.** The local MongoDB build and the dbt build of the same
day, paired by `katalogi_id`, compared on 21 fields (everything except `lineage.updated_at`,
the build time):

- 2,998 local, 2,998 cloud, 2,998 paired; none only on one side.
- **0 differing fields.**
- Not a trivial pass: every compared field was checked to carry values on both sides (e.g.
  `title.fi` on 1,983 records, `availability_fi` on 2,895, directors on 2,969).
- `match_rejects`: 2 in both builds.

**3. The fuzzy path, stress-tested.** In this slice every title links by id (2,997 by TMDB's
IMDb cross-reference, 1 via Wikidata), so check 2 never exercises the one real algorithm change.
`katalogi migrate fuzzy-check` closes that gap. It matches *every* title fuzzily, as if no id
link existed, in Python and in BigQuery (`dbt/analyses/fuzzy_stress_test.sql`). The id links
say what the right answer is:

| | Python (difflib) | SQL (Levenshtein) |
|---|---|---|
| Correct match | 2,940 / 2,998 | 2,937 / 2,998 |
| Wrong match | 1 | 0 |
| Same accept/reject decision | 2,994 / 2,998 (99.87 %) | |

The 4 disagreements score 0.87–0.91 in Python and 0.79–0.85 in SQL, around the 0.85 threshold.
All four are Python accepting what SQL rejects (e.g. *Harry Potter and the Philosopher's Stone*:
0.886 vs 0.840), and one of them is Python's only wrong match. SQL never accepts a match
Python rejects.

**4. dbt tests on every build:** `unique` / `not_null` on keys, accepted values for every
outcome and reject reason, one-to-one matches, a minimum match rate of 95 %, and a unit test
that runs the Python matcher's test cases through `int_fuzzy_matches`.

### The tolerance

- **Id-linked titles: exact parity.** Same records, same field values. For this dataset that
  is every title.
- **Fuzzy-matched titles: the cloud build can have slightly fewer matches, never more or
  different ones.** At most about 0.13 % of the titles that need fuzzy matching, from step 3
  (4 of 2,998). Those titles land in `match_rejects` with reason `low_confidence` and their best
  candidate, so they're visible, not lost.
- **`lineage.updated_at`** always differs: it's the build time.

So for a dataset where a share *f* of titles needs fuzzy matching, the golden-record counts
should agree to within about 0.13 % × *f* (cloud ≤ local). For this one, *f* = 0 and they
match exactly.

## Run it

```bash
# Local stack up (make up); cloud access via gcloud ADC.
export GCP_PROJECT_ID=katalogi-dev RAW_BUCKET=katalogi-dev-raw

uv run katalogi migrate export      # every MariaDB raw partition -> GCS + BigQuery (--date for one)
uv run katalogi migrate reconcile   # row counts + checksums per partition; exit 1 on any mismatch
(cd dbt && uv run dbt build --vars '{run_date: "2026-12-15"}')
uv run katalogi migrate compare     # local MongoDB vs marts.golden_titles, field by field
(cd dbt && uv run dbt compile --select fuzzy_stress_test)
uv run katalogi migrate fuzzy-check --date 2026-12-15
```

Costs: the export's load jobs are free; reconcile, compare (`list_rows`) and the stress test
together scan well under 1 GB of the free 1 TB a month.

## The first cloud run

On 2026-12-16 the deployed pipeline ran end to end in the cloud: `make pipeline-dev` starts
the same workflow Cloud Scheduler starts every day at 03:00 Europe/Helsinki. It took 5 min 30 s:

| Job | Time | What it did |
|---|---|---|
| `ingest-imdb` | 55 s | Downloaded the three dumps (769 MB), kept 3,000 titles and 3,222 Finnish akas |
| `ingest-wikidata` | 75 s | 3,007 Wikidata items for the 3,000 IMDb ids |
| `ingest-tmdb` | 41 s | TMDB listed 12,110 changes since 2026-12-15. The day had been ingested once already (490 titles, from a laptop), so the job fetched only the 30 still missing: 29 saved, 1 no longer on TMDB, 29 events |
| `transform` | 41 s | `dbt build`: 8 models, 17 data tests and 1 unit test, all passing; `golden_titles` has 2,998 rows |
| `publish` | 27 s | 2,998 records in Atlas: 2,650 movies and 348 series, 1,983 with a Finnish title |

- **Golden-record counts match the local build:** 2,998 in both.
- **Re-running a day doesn't duplicate anything:** the TMDB partition for the day has 519 rows
  for 519 titles.
- **`serving-sync` received all 29 events** (29 pushes, all `204`) and skipped them, as
  designed: Atlas was still empty when TMDB ran, because `publish` comes last. From the next
  run on, events reach the previous day's records and are applied.

**The first unattended run**, started by Cloud Scheduler at 03:00 Europe/Helsinki on
2026-12-17, succeeded in 5 min 29 s on the images the deploy workflow had shipped on merge:

- TMDB listed 5,872 changes since 2026-12-16, and 275 were in scope: 274 refetched (1 is gone
  from TMDB), 274 events.
- `serving-sync` **applied** all 274 to the existing Atlas records. Each event reached
  BigQuery once.
- Two Wikidata `502`s were retried and recovered.
- dbt: 26/26 pass. `publish`: 2,998 records, all stamped with that build.

Later runs: `gcloud workflows executions list daily-pipeline --location europe-north1`.

## Rollback

The migration is additive, so rolling back means pointing things back, not restoring data.

- **The local stack is untouched.** Export only reads MariaDB. `make up && make ingest` still
  builds and serves everything locally; `STORAGE_BACKEND` defaults to `mariadb`.
- **Serving.** Until the API moves to Cloud Run (Phase 4), nothing reads Atlas but its own
  pipeline. Afterwards, rolling back the serving store is a `MONGO_URI` change: Atlas can be
  rebuilt at any time from `marts.golden_titles` (`katalogi publish`), and locally from MariaDB
  (`katalogi build`).
- **A bad cloud build.** Fix and re-run the day (`make pipeline-dev DATE=...`): every job
  replaces its own data for that date. The raw bucket is versioned (overwritten files are kept
  for 30 days) and BigQuery tables have 7 days of time travel.
- **A bad image.** Artifact Registry keeps the last 3 images per name: `gcloud run jobs update
  <job> --image <previous>`, or revert the commit and let the deploy workflow ship it.
- **All of it.** `terraform destroy` in `envs/dev` removes the environment, including the Atlas
  project; state, CI access and the budget live in `bootstrap` and stay.

## Known limitations

- **The raw zone holds filtered rows, not the original IMDb dumps.** The dumps are about
  0.8 GB a day, and only a few thousand rows of them are in scope. IMDb republishes them daily,
  so storing them would cost money without adding anything.
- **`stg_tmdb__titles` reads every TMDB partition** to find each title's latest fetch: 258 MiB
  on day two at 3,000 titles. At the full ~75k-title scope a run would read about 5 GB on day
  one and grow by up to 1 GB a day, using up the free 1 TB a month within about two months.
  Before scaling `INGEST_LIMIT` up, the model becomes incremental (merge each day's partition
  into a latest-per-title table).
- **Atlas accepts connections from anywhere**, guarded by TLS and a generated password
  ([ADR-0008](adr/0008-mongodb-atlas-access.md)).
