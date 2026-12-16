# migration/

The one-off MariaDB → GCS → BigQuery migration and its parity checks.

- **The write-up** (what moved, what changed, how parity was proven, how to roll back):
  [docs/MIGRATION.md](../docs/MIGRATION.md).
- **The code** is part of the package, so it shares the storage backends with the ingest jobs:
  [`src/katalogi/migration/`](../src/katalogi/migration/), run as `katalogi migrate
  export | reconcile | compare | fuzzy-check`.
- **The SQL side of the fuzzy stress test:**
  [`dbt/analyses/fuzzy_stress_test.sql`](../dbt/analyses/fuzzy_stress_test.sql).
