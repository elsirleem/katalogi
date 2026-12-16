"""publish: copy the golden records dbt built (marts.golden_titles) into the serving store.

Upserts replace each record by katalogi_id, as the local build does, so publishing the same
build twice changes nothing. An empty mart is refused rather than published.
"""

import structlog
from google.cloud import bigquery

from katalogi.marts import iter_golden_titles
from katalogi.serving.mongo import MongoTitleRepository

log = structlog.get_logger(__name__)


def run(client: bigquery.Client, table: str, repository: MongoTitleRepository) -> int:
    rows = client.get_table(table).num_rows or 0
    if rows == 0:
        raise RuntimeError(f"{table} is empty: run dbt first; nothing was published")
    repository.ensure_indexes()
    written = repository.upsert_many(iter_golden_titles(client, table))
    log.info("publish_finished", table=table, records=written, serving_total=repository.count())
    return written
