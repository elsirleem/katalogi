# ADR-0004: Vector search in BigQuery, not a dedicated vector database

- **Status:** Accepted
- **Date:** 2026-12-17 (decided in Phase 5, with [ADR-0010](0010-ai-features-on-a-free-account.md); written down in Phase 7)

## Context

Phase 5 adds two features that compare embeddings:
- **Similar titles:** the 10 nearest titles to each title.
- **Semantic search:** the titles nearest to a sentence someone types, in English or Finnish.

The embeddings are made in BigQuery: dbt calls Vertex AI's `gemini-embedding-001` through a BigQuery ML remote model and keeps them in `marts.title_embeddings`. That is 2,998 titles × 768 dimensions, about 18 MB. The brief's target scope is 50–100k titles. Everything must cost close to nothing when idle.

| Option | For | Against |
|---|---|---|
| **BigQuery `VECTOR_SEARCH`** | The vectors are already there. One SQL query embeds the search text and finds the nearest titles. Nothing runs between queries. Exact at this size (brute force). | About 1.3 s a query: a BigQuery job, not a lookup. Billed per byte read, so each query needs a cost cap. |
| Vertex AI Vector Search | Millisecond queries at any scale | The index must stay deployed on an endpoint, billed per node-hour even when idle |
| Atlas Vector Search, next to the records | One store for records and vectors; faster per query | Copies the vectors into the shared free cluster each night. The API would have to call Vertex AI itself to embed the search text: one more identity, credential path and failure mode. |
| A hosted vector database (Pinecone, Qdrant, …) | Built for it; free tiers exist | A new vendor, a new secret, and the data leaves GCP, all for 18 MB of vectors |
| pgvector on Cloud SQL | SQL and vectors together | No free tier: the instance costs money every hour |

## Decision

Search in BigQuery with `VECTOR_SEARCH`, cosine distance, no index.

- **Similar titles are computed nightly:** one `VECTOR_SEARCH` of the table against itself (`title_similar` in dbt). `publish` copies the neighbours into MongoDB, so `/titles/{id}/similar` is a plain lookup with no per-request cost.
- **Semantic search runs live:** one query embeds the text with `RETRIEVAL_QUERY` and searches. The API then fetches the summaries from MongoDB. Each query is capped at 100 MiB billed, with daily BigQuery quotas for the API and the project ([ADR-0010](0010-ai-features-on-a-free-account.md)). Identical searches are cached for an hour.
- **No vector index:** brute force over 3,000 vectors is exact and reads 18 MB. An index only pays off at many times this size.

## Consequences

- **Measured on dev (2026-12-17):**
  - A search reads 17.6 MiB and bills 20 MiB, so about 50,000 searches fit in BigQuery's free 1 TiB a month.
  - It takes 1.2–1.4 s, or 80 ms from the cache.
  - The five example searches in the README return the expected titles.
- **The latency is the price:** fine for a search box, too slow for a lookup. That's why similar titles are precomputed rather than searched per request.
- **At the brief's full scope** (100k titles), the vectors are about 600 MB: 768 FLOAT64 values each.
  - Brute force would read that much per search: past the 100 MiB cap, and only about 1,700 searches a month in the free tier.
  - The next step is BigQuery's own `CREATE VECTOR INDEX`, which keeps the same query and reads far less.
  - A separate vector database comes after that, if millisecond search is ever needed.
- **One place for the AI data:** embeddings, neighbours and the model all sit in BigQuery and are built by dbt, so they're tested, versioned and refreshed with the rest of the pipeline.
