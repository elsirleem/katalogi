# ADR-0010: AI features on a free-trial billing account

- **Status:** Accepted
- **Date:** 2026-12-17

## Context

Phase 5 asks for:
- embeddings of each title in `marts.title_embeddings`, made by a BigQuery ML remote model and refreshed incrementally;
- `/titles/{id}/similar` and `/search/semantic`, both with BigQuery `VECTOR_SEARCH`;
- a job that writes Finnish overviews for titles without one, with:
  - a cap on calls per run,
  - the prompt version in lineage,
  - `fi_ai_generated: true` on the result;
- the AI cost of every run, logged.

The brief names a Gemini model for the overviews. The billing account is a free trial, and the owner doesn't want to upgrade it: everything must work on what the free account can use. Probed on 2026-12-17 from `katalogi-dev`:

| Call | Result |
|---|---|
| Vertex AI `gemini-embedding-001`, `europe-north1` | Works, 10 of 10 calls. `outputDimensionality` 768 is accepted |
| Vertex AI `gemini-embedding-001`, the `eu` multi-region endpoint | 404 |
| Vertex AI Gemini text models (`generateContent`), current versions | 403 "Access requires an eligible paid billing account" |
| Vertex AI Gemini 2.5 text models | No longer served |
| Cloud Translation v3, `global` | Works |

The API is public (ADR-0009), so anything a request can trigger must also have a hard limit on what it can cost.

## Decision

### 1. Embeddings: `gemini-embedding-001` through BigQuery ML, 768 dimensions

- **The model:** `ai.embedding_model` is a remote model over the `vertex-ai` BigQuery connection in `europe-north1`, so the data and the calls stay in Finland.
- **Who creates it:** Terraform does, once (`terraform/envs/dev/ai.tf`), because creating a remote model needs admin rights on the connection (`bigquery.connections.delegate`). The workloads only use it: `transform` and `katalogi-api` get `bigquery.connectionUser`. The connection's own identity calls Vertex AI with `aiplatform.user`, the narrowest role that can, since there is no per-model IAM.
- **The text:** each title is embedded from its names, type, year, genres and overview (`embedding_text()` in `dbt/macros/ai.sql`), with task type `RETRIEVAL_DOCUMENT`. Search queries use `RETRIEVAL_QUERY`.
- **The size:** 768 dimensions, not the model's full 3,072. The model is trained so that the first dimensions carry most of the meaning. Vectors four times smaller keep the brute-force search cheap: the whole table is 18 MB.
- **Incremental:** `title_embeddings` keeps a hash of each title's text, and each build re-embeds only titles whose text changed, at most `embedding_max_per_run` (5,000). A failed call leaves the title out until the next run. Titles that leave `golden_titles` are deleted.
- **Switching models is deliberate:** vectors from different models can't be compared. Replacing the model (`dbt run-operation replace_embedding_model`) means a full refresh of the embeddings.

### 2. Similar titles: computed nightly, served from MongoDB

- **Nightly:** dbt's `title_similar` finds each title's 10 nearest neighbours with one `VECTOR_SEARCH` of the table against itself (cosine). `publish` writes them onto the title in Atlas as `similar`.
- **Plain lookup:** `/titles/{id}/similar` then reads MongoDB like any other lookup. It costs nothing per request and is as fast as an id lookup. Neighbours change only when titles do, so a day's delay doesn't matter.
- **No vector index:** brute force over a few thousand titles is exact and fast enough. An index pays off far beyond that size.

### 3. Semantic search: live, with every cost capped

Each search is one BigQuery query: it embeds the query text with the same model, then finds the nearest titles with `VECTOR_SEARCH`. The API then reads the summaries from MongoDB. Because the API is public, each layer has a limit:

| Limit | Where | Effect |
|---|---|---|
| The API key | the app | No key, no query |
| `q` of 2–200 characters, `limit` at most 20 | the app | Bounds the work per request |
| Identical searches answered from a cache for an hour (256 entries per instance) | the app | Repeats cost nothing |
| `maximum_bytes_billed` = 100 MiB per query | BigQuery job config | One query can't scan more |
| 10 GiB of queries a day per identity | BigQuery quota override | The API can't use up the nightly build's share |
| 30 GiB of queries a day for the project | BigQuery quota override | 30 GiB × 31 days stays inside BigQuery's free 1 TiB a month |

Over a limit, the search returns 503 "over its usage limit" instead of costing money.

### 4. Finnish overviews: Cloud Translation, not Gemini

Gemini text models can't be called on this billing account. Cloud Translation can, and its first 500,000 characters each month are free.

| Option | For | Against |
|---|---|---|
| Gemini, writing a synopsis | What the brief names; can write fresh text | Needs an upgraded billing account |
| **Cloud Translation (NMT), English → Finnish** | Works on the free account; 500k characters a month free; deterministic | A translation of TMDB's English overview, not new text |
| Leave them out | Nothing to run | Misses a Phase 5 goal |

- **What runs:** `ai-overviews`, a Cloud Run job before `transform` each night. It picks titles with an English overview and no Finnish one from TMDB, most-voted first. It skips any whose current English text was already translated by the same method version.
- **Caps:** at most `ai_overviews_per_run` (50) titles a run, and never past 400,000 characters a month, so it stays below the free tier. Re-running is safe: a translated text is skipped by its hash.
- **Its own identity:** `ai-overviews` may append to `ai.fi_overviews` and nothing else. It can read the marts and call Cloud Translation.
- **Into the golden record:** dbt joins the newest translation of the current English text. TMDB's own Finnish always wins. A translated overview gets `overview.fi_ai_generated: true`, and `lineage.ai_generator` names the method, `cloud-translation-v3/nmt@1`. That is the brief's "prompt version": there is no prompt, so the version marks what was sent (the model and languages). Changing it retranslates every title.
- **Gemini later:** if the account is upgraded, a Gemini generator is a new `method` and version in the same table, and the rest stays as it is.

### 5. Every run logs its AI cost

Each run writes one `ai_cost` log line per AI step, which can be searched for in Cloud Logging:
- `ai-overviews`: titles and characters translated, the month's total, what that would cost at list price, and what is billed (only characters past the free tier, so zero while the budget holds).
- dbt (`on-run-end`): titles embedded, tokens, and their cost at $0.15 per million tokens.

## Consequences

- **Cost so far:**
  - Embedding all 2,998 titles once took 231,240 tokens: **$0.035**. Nightly runs re-embed only changed titles, a few cents a month at most.
  - Translating all 145 missing overviews took 37,939 characters, $0 billed. Cloud Translation counted 66,236 characters that day: the first run translated 28,297 and then failed to save them (fixed: it lacked a permission).
- **The monthly budget counts saved translations,** so text translated in a run that then fails to save isn't counted. Stopping at 400,000, 100,000 below the free tier, leaves room for that.
  - One search reads 17.6 MiB and is billed 20 MiB (measured 2026-12-17). BigQuery's free 1 TiB a month covers about 50,000 searches; the query that embeds a search's text costs a fraction of a cent per thousand.
- **The Finnish overviews are translations,** flagged as such. They read as TMDB's English overview in Finnish, which is what most Finnish catalogues show when no local synopsis exists.
- **Searches are slower than lookups,** because each one runs a BigQuery query that calls Vertex AI: 1.2–1.4 s seen from Amsterdam, against 80 ms for a repeat from the cache (measured 2026-12-17). The cache only helps with repeats.
- **The daily caps can stop search for everyone.** At 20 MiB a search, the API's 10 GiB covers about 500 searches a day that the cache doesn't answer. A flood uses that up, and then every search gets 503 until the next day. Accepted: it fails closed, and the nightly build keeps its share.
- **The free trial ends** after 90 days or when the credits run out. The project then pauses until the account is upgraded, AI features included.
- **ADR-0004** (Phase 7) compares BigQuery vector search with a dedicated vector database. This ADR uses BigQuery because the brief asks for it.
