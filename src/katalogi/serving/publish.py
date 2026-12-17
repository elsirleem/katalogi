"""publish: copy the golden records dbt built (marts.golden_titles) into the serving store.

Upserts replace each record by katalogi_id, as the local build does, so publishing the same
build twice changes nothing. An empty mart is refused rather than published. Each record
then gets its nearest neighbours from marts.title_similar, for GET /titles/{id}/similar.
"""

import structlog
from google.cloud import bigquery

from katalogi.marts import iter_golden_titles, iter_similar_titles
from katalogi.serving.mongo import MongoTitleRepository

log = structlog.get_logger(__name__)


def run(
    client: bigquery.Client,
    table: str,
    repository: MongoTitleRepository,
    similar_table: str | None = None,
) -> int:
    rows = client.get_table(table).num_rows or 0
    if rows == 0:
        raise RuntimeError(f"{table} is empty: run dbt first; nothing was published")
    repository.ensure_indexes()
    written = repository.upsert_many(iter_golden_titles(client, table))
    # Replacing a record drops its neighbours, so they are set again right after.
    with_similar = (
        repository.set_similar(iter_similar_titles(client, similar_table)) if similar_table else 0
    )
    log.info(
        "publish_finished",
        table=table,
        records=written,
        with_similar=with_similar,
        serving_total=repository.count(),
    )
    return written
