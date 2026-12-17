# ADR-0001: Serving store: MongoDB Atlas, not Firestore

- **Status:** Accepted
- **Date:** 2026-12-17 (the choice was made in Phase 1; written down in Phase 7)

## Context

The API serves golden records: nested documents of a few KB each (ids, titles in three languages, people, ratings, Finnish availability, similar titles). BigQuery holds them too, but a BigQuery query takes about a second to start, and the brief asks for p95 under 200 ms on id lookups. So the API needs a serving store in front of the warehouse.

What the API asks of that store (`src/katalogi/serving/mongo.py`):
- get a record by `katalogi_id`, or by any of four external ids (IMDb, TMDB movie, TMDB TV, Wikidata);
- list titles matching any mix of type, a year range, a genre and words in the title, most-voted first, with cursor paging;
- full-text matching on titles in three languages, ignoring case and accents;
- titles on a given Finnish provider, and a count of titles per provider;
- the same code running locally (Phase 1, Docker) and in the cloud.

It must also cost nothing at this size: about 3,000 records, rewritten every night.

| Option | For | Against |
|---|---|---|
| **MongoDB Atlas (M0, free)** | Every query above is a native feature: secondary indexes, a text index, compound filters with range and sort, `$group`. The same driver and code run against MongoDB in Docker locally. Hosted on GCP. | Outside GCP's IAM: a password, and an IP access list Cloud Run can't satisfy without a paid NAT ([ADR-0008](0008-mongodb-atlas-access.md)). The free tier is shared, 512 MB, and has no private networking. Hosted in Belgium, not Finland. |
| Firestore (native mode) | GCP-native: IAM auth, no password, no network setup. A daily free quota (reads, writes, 1 GiB), serverless. | No full-text search: title search would need another service. Each filter-and-sort combination needs its own composite index, and range filters on more than one field are limited. No group-by for the provider counts. Locally only an emulator, so Phase 1 would run different code. |
| Cloud SQL (Postgres) | SQL, full-text search, JSONB | No free tier: the smallest instance costs money every hour it runs |
| Serve from BigQuery directly | Nothing to sync | About a second a query, and billed per query: misses the latency goal |

## Decision

MongoDB Atlas, on the free M0 cluster, as the brief proposes. Firestore stays the fallback.

- **The deciding points:** title search and the filtered, sorted list are one indexed query each in MongoDB. In Firestore they'd need a search service on the side and an index per filter combination. Running the same store locally and in the cloud keeps one repository class and lets the integration tests run against Docker.
- **What it costs:** M0 is free. Writing 3,000 records a night is well inside its limits.
- **The weak spot, security:** Atlas is reached over the internet with a password. [ADR-0008](0008-mongodb-atlas-access.md) records how that is contained: TLS only, a generated password that never touches Terraform state, and a user limited to one database.

## Consequences

- **Latency:** id lookups are 46 ms p95 inside Cloud Run, most of it the round trip from Finland to Belgium (ADR-0009). An Atlas cluster in `europe-north1` would cut that, but M0 isn't offered there.
- **Two stores to keep in step:** BigQuery is the source of truth and Atlas a copy. `publish` rewrites the copy each night and removes titles the build dropped, and `serving-sync` applies TMDB changes in between ([ADR-0003](0003-batch-and-event-hybrid.md), ADR-0011).
- **Moving to Firestore later** means rewriting `MongoTitleRepository` and adding a search service. Firestore's MongoDB-compatible edition would be the first thing to check, since it accepts the same driver.
- **Outgrowing M0** (512 MB, shared throughput) is a change of tier in Terraform, not a migration.
