# ADR-0003: Batch + event hybrid for keeping the serving store fresh

- **Status:** Accepted
- **Date:** 2026-12-16

## Context

Golden records are rebuilt once a day: ingest, entity resolution in dbt, then a bulk publish
to MongoDB. But TMDB data, especially Finnish streaming availability and ratings, changes
during the day, and the brief asks for `title-changed` events and a `serving-sync` service
alongside the batch. Two paths that both write the serving store can overwrite each other,
deliver late, deliver twice or deliver out of order.

## Decision

1. **The daily batch is the source of truth.** dbt rebuilds every golden record from raw data,
   and `publish` replaces each record by `katalogi_id`. Anything the event path gets wrong is
   corrected within a day.
2. **Events carry data, not just ids.** Each `title-changed` event holds the parsed TMDB
   snapshot (`katalogi.events.TitleChanged`), published only after the raw row is stored. The
   subscriber needs no call back to TMDB or BigQuery.
3. **Events update only what TMDB owns.** Under the field precedence (CLAUDE.md section 6),
   serving-sync sets overviews, people, the TMDB rating, Finnish availability, and the English
   and Finnish titles when TMDB has one. Fields IMDb or Wikidata own wait for the batch, and so
   do titles not yet in the store: a new title needs matching first.
4. **Newer wins, atomically.** The update is one conditional MongoDB `update_one`, applied only
   where `lineage.updated_at < event.fetched_at`, and it sets `updated_at` to the fetch time.
   `publish` sets `updated_at` to the dbt build time, which is after every fetch that build
   used. So replays, duplicates and late deliveries of older events are skipped, with no
   locks or reads.
5. **Every event is also kept.** A BigQuery subscription writes each message to
   `raw.title_change_events`: an audit trail, and a way to replay.

## Consequences

- The API sees TMDB changes minutes after the ingest job fetches them, not after the next
  build.
- A TMDB change to an IMDb-owned field (e.g. a corrected runtime) only shows after the batch.
  That's the precedence rule, not a lag.
- If TMDB drops a Finnish title, the record keeps the old one until the batch falls back to
  IMDb's Finnish title. Same-day, and rare.
- Unreadable messages are acked and logged rather than retried forever; anything else
  (MongoDB down) returns 500 and Pub/Sub retries with backoff for up to a day.
