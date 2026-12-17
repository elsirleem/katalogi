# ADR-0009: Serving the API from Cloud Run

- **Status:** Accepted
- **Date:** 2026-12-17

## Context

Phase 4 puts the FastAPI app from Phase 1 on Cloud Run. The brief asks for:
- a public dev URL;
- simple API-key auth;
- secrets from Secret Manager;
- p95 under 200 ms for id lookups;
- costs near zero.

The data is public movie metadata, but it comes under IMDb's non-commercial licence and TMDB's terms. The serving store is the free Atlas cluster in Belgium (ADR-0008). Its limits are 100 operations a second, 500 connections, and 10 GB in and 10 GB out per rolling week. It shares them with `publish` and `serving-sync`.

Who may call the service:

| Option | For | Against |
|---|---|---|
| **Private** (IAM invoker only) | Google rejects callers without permission before they reach the container, and "requests denied by IAM policy are not billed" (Cloud Run pricing) | Every caller needs a Google identity, so there's no plain URL to show someone or to call from a non-GCP app |
| **Public**, with the app's API key | Anyone with the key can use it with plain HTTPS | Anyone can reach the URL, and their requests are billed to the project |
| **API Gateway** or **load balancer + Cloud Armor** in front | Per-key quotas or per-IP rate limits | More moving parts; Cloud Armor needs a load balancer (about €18 a month) |

## Decision

1. **Public, with the key checked in the app.** `allUsers` may invoke `api`, and every data endpoint needs `X-API-Key`. The project owner wants a URL they can share with people outside the project. The key keeps the data from being republished openly.
2. **Terraform generates the key** (an ephemeral 48-character `random_password`) and writes it write-only to Secret Manager. It's in neither the plan nor the state, the same pattern as the Atlas password. Raising `api_key_version` rotates it.
   - **Who can read it:** only the API's service account (`katalogi-api`) and `ci-deploy`, which uses it to test each deploy.
   - **Where it never goes:** the README, demos, or logs. CI masks it.
3. **Strangers can't use the database:**
   - a request without the key gets a 401 before any query runs;
   - `/health` is open, but pings MongoDB at most once per 10 s per instance;
   - the service runs at most 3 instances.
4. **Lists are ordered most-voted first, with keyset cursors.** The cursor is the last title's (IMDb votes, `katalogi_id`), base64url-encoded and opaque to clients, so pages never skip or repeat a title.
   - `q` uses a MongoDB text index with `default_language: none`, because titles mix languages: no stemming and no stop words. Every word must match.
   - The API creates any missing index when it starts, in one round trip. Its queries don't have to wait for the next `publish`.
5. **Scale to zero.** Idle costs nothing, and the first request after idle waits for a cold start.

## Consequences

- **Strangers' requests are billed to the project.** The first 2 million a month are free; after that it's about $0.40 per million, plus CPU time while handling them. The instance cap limits compute, not the number of requests. The €10 budget alerts but doesn't stop spending. Accepted for now; Phase 6 adds a hard cap on what gets through, such as a budget-triggered switch that removes public access.
- **Latency is well inside the target.** Measured on 2026-12-17 over 300 warm id lookups:

  | Measured by | p50 | p95 | p99 |
  |---|---|---|---|
  | Client, from Amsterdam | 74 ms | 89 ms | 101 ms |
  | Cloud Run's request logs | 41 ms | 46 ms | 51 ms |
  | The app (`Server-Timing`) | 38 ms | 43 ms | 46 ms |

  - The app's time is mostly the round trip to Atlas in Belgium (ADR-0008).
- **The first request after idle takes about 5 s** (measured 2026-12-17, after 16 idle
  minutes):
  - 3.7 s for Cloud Run to start the container and Python. The API imports none of the
    pipeline's heavy libraries, so this is mostly the platform.
  - 0.9 s to connect to Atlas and check the indexes.

  Keeping one instance warm (`min_instances = 1`) would remove it, but at roughly $10 a month
  that's the whole budget. Before a demo, open `/health` a minute ahead instead.
- **Going private later is small:** remove `allUsers` and grant `roles/run.invoker` to the callers. The app doesn't change.
