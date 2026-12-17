# ADR-0011: Request limits, alerts and a budget kill switch

- **Status:** Accepted
- **Date:** 2026-12-17

## Context

Phase 6 asks for:
- dbt tests on keys, relationships, source freshness and a minimum match rate;
- structured JSON logs;
- Cloud Monitoring alerts on job failure, stale data (over 36 h) and the API's error rate;
- idempotent jobs: re-running a date makes no duplicates;
- done when a deliberately broken run fires an alert, and a re-run fixes the data without manual cleanup.

On top of that, the API is public (ADR-0009). Its owner wants to show it to recruiters, but doesn't want strangers to run up the bill or use the shared Atlas capacity. Until now, anyone with the key could send unlimited requests, and the €10 budget only sent emails.

Much of the list was already there: JSON logs since Phase 1, and dbt tests on keys, relationships and the match rate since Phase 3.

Options for capping the public API, all near zero cost:

| Option | For | Against |
|---|---|---|
| **Per-caller limits in the app** | Free, no new parts; answers 429 before any query | Counted per instance, so a caller spread over all 3 instances gets up to 3× the limit |
| **Budget kill switch** | A hard stop on what the API can cost, whatever the cause | Budget data lags by hours; it stops everyone, not only the abuser |
| API Gateway with per-key quotas | Real quotas per key | More parts; callers need Google API keys instead of ours |
| Cloud Armor rate limits | Per-IP limits at Google's edge | Needs a load balancer, about €18 a month |

## Decision

### 1. Per-caller limits in the API, and a kill switch behind them

The owner chose both.

- **Limits:** each caller gets 60 requests a minute, and 10 semantic searches. They are token buckets in each instance's memory (`katalogi.api.limits`), so short bursts pass. Over a limit, the answer is 429 with `Retry-After`, in the usual error shape, before auth or any query runs. Both values are settings, and 0 turns a limit off.
- **Who the caller is:** the last entry in `X-Forwarded-For`, which Cloud Run's front end appends. Anything to its left was sent by the caller. Checked on dev: the limiter's key matched Cloud Run's own `remoteIp` and the real public address, and requests with made-up entries to the left were limited all the same.
- **Kill switch:** the billing budget (`terraform/bootstrap`) publishes the month's cost to the `budget-notifications` topic several times a day. Pub/Sub pushes each message to `budget-guard`, a small service built from the same image.
  - Once the cost reaches `budget_guard_at` (1.0, the whole €10), it removes `allUsers` from the API's invoker role. Google then turns strangers away before they reach the API, and turned-away requests aren't billed.
  - The rest of the platform keeps running.
  - Its identity holds a custom role with exactly two permissions: `run.services.getIamPolicy` and `run.services.setIamPolicy`. It is granted on the API service only.
- **Opening the API again is deliberate:** `make plan-dev` shows the `allUsers` grant coming back, and `make apply-dev` applies it, once someone knows why the spend got there.
- **Where things live:** the topic is in bootstrap, beside the budget, so the wiring survives destroying dev. Cloud Billing granted itself publish rights on it when the budget was connected.

### 2. Alerts on Google's own metrics

Five Cloud Monitoring policies (`terraform/envs/dev/monitoring.tf`), all PromQL over metrics Cloud Run and Workflows already write, so the app reports nothing extra:

| Alert | Condition |
|---|---|
| A Cloud Run job failed | An execution ended without `result="succeeded"` (failed or cancelled), in 15 min |
| The daily pipeline failed | A `daily-pipeline` execution ended without `SUCCEEDED`, in 15 min |
| Serving data is over 36 hours old | No `publish` execution succeeded in 36 h |
| Error rate over 5% on a service | Over 5% 5xx, and at least 3, in 5 min, on `api`, `serving-sync` or `budget-guard` |
| budget-guard made the API private | Its `api_made_private` log line |

- **Stale data:** it measures the last successful `publish`. A metric-absence condition can wait at most 23.5 h, so it uses PromQL's `absent_over_time(…[36h])` instead.
- **Runbooks:** each policy carries a short one, shown on its incident.
- **No email for now:** the owner chose that. Every alert opens an incident in the console and is published to the `alerts` Pub/Sub topic. Its `alerts-log` subscription keeps each message for a week, and `make alerts-dev` lists them. Adding addresses to `alert_emails` turns on email; anything else (chat, a pager) can subscribe to the topic later.

### 3. Fresh sources, or the run stops

The daily workflow runs `dbt source freshness` after ingest and before anything builds on it. A raw table whose newest data is over 36 h old fails the run, even if its ingest job reported success. It warns at 26 h.
- The IMDb and Wikidata tables are measured by ingest date.
- `tmdb_titles` is measured by when each response arrived.

A cancelled step fails the run too. Workflows' Cloud Run connector raises when an execution fails, but not when it is cancelled, so a cancelled `publish` used to end in a `SUCCEEDED` run. Every step now checks that its execution has a succeeded task.

### 4. publish makes Atlas exactly the build

Phase 6's checks found two ways a broken or ordinary run left Atlas wrong:
- **`similar` written in a second pass.** `publish` replaced each record (dropping its `similar` list), then set the lists in a second pass. A publish that died in between left titles without similar titles until the next run. Each record is now written with its neighbours in one replace.
- **Removed titles stayed served.** Titles that left the build (the 3,000-title scope moves daily) stayed in Atlas forever: one did on 2026-12-17. `publish` now deletes them after the upserts. It refuses to delete more than `publish_max_removed_fraction` (10%) of the served titles: that looks like a broken build rather than churn, so it fails the job, which raises an alert.

## Consequences

- **The limits are per instance.** With at most 3 instances, a determined caller gets up to 180 requests a minute. That still bounds Atlas load and BigQuery spend, and the kill switch is the backstop.
- **`katalogi bench` waits out a 429** instead of failing, so 300 lookups take about 5 minutes.
- **The kill switch reacts in hours, not seconds.** Billing data lags, so spend can pass €10 a little before the API closes.
- **The kill switch closes the API for everyone.** That's the point: the owner learns about it from the alert and the budget emails.
- **Alerts reach nobody until an address is added.** Until then, someone has to look at the console.
- **Re-runs are safe for every job.** Checked on dev (see below): re-running a date leaves no duplicates in any table or in Atlas.
  - Raw files in GCS are written once per run, with a timestamp in the name, and never overwritten (raw data is immutable).
  - Each BigQuery partition holds the latest run of its date. For TMDB, that run fetches everything changed since the previous day, so it's a superset of earlier runs that day.

## Checked on dev (2026-12-17)

**The failure drill.** The done-when for Phase 6 is that a deliberately broken run fires an alert, and a re-run fixes the data without manual cleanup.

1. **Broken run:** the day's pipeline was run with an impossible match-rate threshold (`"dbt_vars": {"min_match_rate": 1.01}`).
   - Ingest and the freshness check passed.
   - dbt's `assert_min_match_rate` failed, so `transform` failed (both attempts) and the workflow failed. `publish` never ran, so Atlas kept serving the previous build.
2. **Alerts:** "A Cloud Run job failed" opened 4 minutes after the job failed, and "The daily pipeline failed" was open too. Both appeared in `make alerts-dev`. Both closed on their own about 12 minutes after the re-run below succeeded, once the 15-minute window held no failures.
3. **Plain re-run** of the same date, with nothing cleaned up first: it succeeded in 6 minutes.
   - `publish` wrote 2,998 records, all with their similar titles, and removed the title that had dropped out of the build.
   - Every BigQuery table had exactly the row counts it had before the drill, and no duplicate keys. That was after three extra runs of the same date: the raw tables, `golden_titles`, `match_rejects`, `title_embeddings`, `title_similar` and `ai.fi_overviews`.
   - Atlas held exactly the build: 2,998 titles, none without similar titles, no duplicate IMDb ids. Before the drill it had 2,999 titles, including the stale one, and one of them had no similar titles.

**What the drill found and fixed on the way:**
- **A cancelled job passed as success.** A cancelled `publish` used to end in a `SUCCEEDED` workflow. Each step now checks its execution, described in section 3.
- **The connector returns an operation, not an execution.** The first version of that check failed every job: Workflows' run connector returns the finished long-running operation, and the execution's counts sit in its `response`.
- **Alerts weren't visible without email.** That led to the `alerts` topic and `make alerts-dev`.

**The other checks:**
- **Limits:** the 64th request in a quick burst got 429 with `Retry-After: 1`. Made-up `X-Forwarded-For` entries didn't change the caller's key.
- **Kill switch:** `budget-guard` received a test message reporting €0.42 against the €10 budget. It logged it as not reached and left the API public. The real trip was not tested, because opening the API again takes an apply.
