# ADR-0008: MongoDB Atlas network access and credentials

- **Status:** Accepted
- **Date:** 2026-12-16

## Context

The serving store is MongoDB Atlas on the free M0 tier (the brief's choice; [ADR-0001](0001-serving-store-mongodb-atlas.md) compares it with Firestore), reached from Cloud Run (the
publish job, serving-sync, later the API). Atlas only accepts connections from its IP access
list. Cloud Run has no fixed outbound IP unless traffic goes through a VPC and Cloud NAT with a
reserved address (about €30 a month), and private connectivity (VPC peering or Private Service
Connect) needs a paid M10+ cluster. The connection string contains a password, which must not
be in the repo, in Terraform state, or in CI logs.

## Decision

1. **Dev allows `0.0.0.0/0`, protected by TLS and a strong generated password.** Atlas always
   requires TLS. The database user can only `readWrite` one database, on one cluster.
2. **The password is never stored outside Atlas and Secret Manager.** Terraform generates it as
   an `ephemeral` `random_password` and passes it as a write-only argument to both the Atlas
   user (`password_wo`) and the `mongo-uri` secret version (`secret_data_wo`), in the same
   apply. It isn't in the plan or the state. Raising `password_version` rotates it. This
   refines ADR-0006's "secret values stay out of Terraform": they still stay out of state.
3. **Terraform authenticates to Atlas as an Atlas service account** (OAuth client credentials,
   from `MONGODB_ATLAS_CLIENT_ID` / `_SECRET`), not a personal API key. Locally it is the
   *Organization Project Creator* account in `.env`; CI uses a separate *Organization Read
   Only* account, so CI can plan Atlas but not change it, as on GCP. The organization's
   "Require IP Access List for the Atlas Administration API" setting is off: GitHub-hosted
   runners have no fixed IP, so an access list would block CI plans. The service accounts'
   secrets are what protect the Admin API.
4. **Only the workloads that need the database can read the secret:** `publish` and
   `serving-sync` (and the API in Phase 4).

## Consequences

- Anyone on the internet can attempt a connection; only the password stops them. Acceptable for
  public movie metadata in a dev environment. A production setup would use an M10+ cluster with
  Private Service Connect, or Cloud NAT with a fixed IP on the access list.
- The Admin API, too, accepts calls from any IP holding a service account's secret. A leaked CI
  secret can only read; the secret that can create projects lives only in a local `.env`. A
  production setup would plan from self-hosted runners with a fixed IP and keep the access list
  on.
- The cluster is in Atlas's `WESTERN_EUROPE` (Belgium, GCP `europe-west1`), not next to Cloud
  Run in Finland: Atlas refuses M0 clusters in `EUROPE_NORTH_1` (`REGION_UNAVAILABLE`). Each
  database round trip adds about 30 ms, which matters for the Phase 4 API's latency target, not
  for the batch jobs. The region is a variable, so a paid tier could move it back.
- Rotating the password is one variable change and an apply; workloads pick up the new secret
  version on their next start.
