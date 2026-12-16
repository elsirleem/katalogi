# ADR-0005: Take people from TMDB credits, not the IMDb people datasets

- **Status:** Accepted
- **Date:** 2026-12-15

## Context

The brief lists six IMDb datasets, including `title.crew`, `title.principals` and
`name.basics`, which together give directors and cast. Those three are the largest dumps
(roughly 1 GB compressed between them, tens of millions of rows) and only make sense joined
to each other. The golden record needs just the directors and the top-billed cast.

TMDB's title endpoint returns the same information (`credits`, and `created_by` for series)
in the call we already make for Finnish text and availability.

## Decision

- People (`people.directors`, `people.top_cast`) come from TMDB credits. For series,
  "directors" holds the creators.
- The IMDb ingest downloads only `title.basics`, `title.ratings` and `title.akas`.

## Consequences

- `make ingest` downloads about 770 MB instead of roughly 2 GB, and the local run stays within
  a few minutes.
- No extra API calls: credits come in the same TMDB response.
- People carry TMDB person ids, not IMDb `nm` ids. If IMDb person ids are needed later,
  the IMDb people datasets fit better in BigQuery (Phase 3) than in the local stack.
