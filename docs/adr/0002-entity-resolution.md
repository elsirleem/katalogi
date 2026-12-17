# ADR-0002: Entity resolution across TMDB, IMDb and Wikidata

- **Status:** Accepted
- **Date:** 2026-12-15

## Context

The same film or series appears in TMDB, IMDb and Wikidata under different ids, titles and
sometimes slightly different years or runtimes. Each golden record must merge exactly one
record from each source, and a wrong merge (two different films combined) is worse than a
missing one.

## Decision

Matching runs in `katalogi.matching.resolve` and links each TMDB title to at most one IMDb
title. IMDb is the anchor because the scope is defined by IMDb vote counts.

1. **Shared ids first**, in this order:
   1. TMDB's own cross-reference, `external_ids.imdb_id` → method `tmdb_external_id`
   2. Wikidata items that carry both an IMDb id (`P345`) and a TMDB id (`P4947` movie /
      `P4983` TV) → method `wikidata_id`

   Id links get confidence `1.0`, but are still rejected if the types disagree
   (`type_mismatch`, e.g. a TMDB movie pointing at an IMDb series).
2. **Fuzzy fallback** only for TMDB titles with no id link, and only against IMDb titles
   nothing has claimed yet.
   - Hard constraints: same type, year within ±1, runtime within ±10 min (when both are known).
   - Titles are normalized: lowercase, accents and punctuation stripped, leading English
     article (`the`, `a`, `an`) removed. Similarity is `difflib.SequenceMatcher` ratio, best
     over TMDB {English, original} × IMDb {primary, original} titles.
   - `confidence = 0.8 × title_similarity + 0.1 × year_score + 0.1 × runtime_score`, where
     `year_score` is 1 for the same year and 0.5 for ±1, and `runtime_score` falls linearly
     from 1 (same) to 0.5 (10 min apart), or is 0.5 when a runtime is unknown.
   - Accepted only if `confidence ≥ MATCH_MIN_CONFIDENCE` (default `0.85`). An exact title
     needs no other evidence; a 90 % similar title needs matching year and runtime.
3. **One-to-one:** each IMDb title is linked once. Later claims are rejected as
   `duplicate_link`.
4. **Everything unmatched is kept for review** in the MariaDB `match_rejects` table, with the
   reason (`no_tmdb_match`, `no_candidate`, `low_confidence`, `duplicate_link`,
   `type_mismatch`) and the best candidate and score where there was one.
5. **Stable ids:** `katalogi_id = "kt_" + sha256("imdb:<tt id>")[:16]`, falling back to
   `"tmdb:<media>:<id>"` when there is no IMDb id. Re-runs produce the same ids.

Every golden record stores `match.method` and `match.confidence`.

## Consequences

- Precision is favoured over recall: ambiguous titles end up in `match_rejects`, not in the API.
- Because TMDB ids are looked up *from* IMDb ids during ingest, nearly all matches in
  Phase 1 are id-based. Fuzzy matching matters once TMDB titles arrive independently
  (daily `/changes` feeds, Finnish streaming catalogue).
- The fuzzy weights are a first guess. The match rate and reject reasons are logged on each
  build, so the threshold can be tuned with evidence. In Phase 3 the same rules are ported to
  SQL in dbt.

## Addendum (2026-12-16): the SQL port in dbt

The cloud build implements the same rules in BigQuery SQL (`dbt/models/intermediate`), with one
deliberate difference: **title similarity is `1 - Levenshtein distance / longer length`**
(BigQuery `EDIT_DISTANCE`) instead of difflib's ratio, which BigQuery has no equivalent for.
Both are 0–1, equal for identical titles, and treated as 0 below 0.6. Levenshtein is a little
stricter when words are inserted ("Philosopher's Stone" vs "Sorcerer's Stone"). Ties between
equally good candidates go to the lowest IMDb id, where Python keeps the first one it saw.

Measured with `katalogi migrate fuzzy-check`, which matches every one of 2,998 titles fuzzily
as if it had no id link, in both builds (details in `docs/MIGRATION.md`):

| | Python (difflib) | SQL (Levenshtein) |
|---|---|---|
| Correct match | 2,940 | 2,937 |
| Wrong match | 1 | 0 |
| Same decision as the other build | 2,994 (99.87 %) | |

The 4 disagreements are all just above the 0.85 threshold in Python and just below it in
SQL. SQL never accepts a match that Python rejects. A dbt unit test runs the Python unit
test's cases through the SQL model, so the two can't drift apart unnoticed.

## Field precedence

Once titles are matched, each field of the golden record comes from one source in a fixed order. This is implemented in `katalogi.matching.golden` and in `golden_titles.sql`.

| Field | Order |
|---|---|
| Finnish title | TMDB `fi-FI` → IMDb `akas` with region FI → none |
| Finnish overview | TMDB `fi-FI` → machine translation, flagged `fi_ai_generated` (ADR-0010) |
| Ratings | IMDb and TMDB both kept, never merged |
| Runtime, year | IMDb → TMDB |
| Availability in Finland | TMDB watch providers only |
