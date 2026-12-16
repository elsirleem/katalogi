"""`katalogi migrate export|reconcile|compare`: run the migration and prove parity."""

import json
from dataclasses import asdict
from datetime import date

from google.cloud import bigquery

from katalogi.config import Settings
from katalogi.marts import golden_titles_table, iter_golden_titles
from katalogi.migration import raw
from katalogi.migration.compare import compare
from katalogi.serving.mongo import MongoTitleRepository
from katalogi.storage.gcp import GcpRawStore
from katalogi.storage.mariadb import MariaDbStore

ACTIONS = {
    "export": "copy MariaDB raw partitions to the GCS raw zone and BigQuery",
    "reconcile": "compare row counts and checksums, MariaDB vs BigQuery",
    "compare": "compare golden records, local MongoDB vs BigQuery marts",
}


def run(action: str, settings: Settings, only: date | None) -> int:
    if not (settings.gcp_project_id and settings.raw_bucket):
        raise RuntimeError("Set GCP_PROJECT_ID and RAW_BUCKET to migrate")

    if action == "compare":
        bq = bigquery.Client(project=settings.gcp_project_id, location=settings.gcp_location)
        table = golden_titles_table(settings.gcp_project_id, settings.bigquery_marts_dataset)
        with MongoTitleRepository.from_settings(settings) as local:
            report = compare(local.iter_all(), iter_golden_titles(bq, table))
        print(json.dumps(asdict(report), indent=2))
        return 0

    with MariaDbStore.connect(settings) as maria, GcpRawStore.connect(settings) as cloud:
        if action == "export":
            written = raw.export(maria, cloud, only=only)
            print(f"exported {sum(written.values())} rows in {len(written)} partitions")
            return 0
        checks = raw.reconcile(maria, cloud, only=only)
    print(f"{'table':<24} {'partition':<11} {'mariadb':>8} {'bigquery':>8}  checksum match")
    for c in checks:
        print(
            f"{c.table:<24} {c.partition!s:<11} {c.mariadb_rows:>8} {c.bigquery_rows:>8}  "
            f"{c.mariadb_checksum} {'yes' if c.ok else 'NO: ' + c.bigquery_checksum}"
        )
    return 0 if checks and all(c.ok for c in checks) else 1
