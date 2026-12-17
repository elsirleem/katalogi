"""publish: make the serving store's titles exactly the golden records dbt built.

Upserts replace each record by katalogi_id, with its nearest neighbours from
marts.title_similar in the same write (GET /titles/{id}/similar), so publishing the same build
twice changes nothing. Titles the build no longer has are then deleted, so a re-run fixes a
run that died halfway, with nothing to clean up by hand. An empty mart is refused rather than
published, and so is a build that would remove more than `max_removed_fraction` of the
served titles.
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
    max_removed_fraction: float = 0.1,
) -> int:
    rows = client.get_table(table).num_rows or 0
    if rows == 0:
        raise RuntimeError(f"{table} is empty: run dbt first; nothing was published")
    repository.ensure_indexes()
    similar = dict(iter_similar_titles(client, similar_table)) if similar_table else None
    written, removed = repository.replace_catalogue(
        iter_golden_titles(client, table), similar, max_removed_fraction
    )
    log.info(
        "publish_finished",
        table=table,
        records=written,
        with_similar=sum(1 for near in (similar or {}).values() if near),
        removed=len(removed),
        removed_ids=removed[:50],
        serving_total=repository.count(),
    )
    return written
