"""Read golden records from the BigQuery marts that dbt builds.

marts.golden_titles has the same shape as the golden record (STRUCTs and ARRAYs named like
the model's fields), so each row validates straight into a GoldenTitle.
"""

from collections.abc import Iterator

from google.cloud import bigquery

from katalogi.models import GoldenTitle
from katalogi.serving.mongo import Neighbour


def golden_titles_table(project_id: str, dataset: str) -> str:
    return f"{project_id}.{dataset}.golden_titles"


def similar_titles_table(project_id: str, dataset: str) -> str:
    return f"{project_id}.{dataset}.title_similar"


def iter_golden_titles(client: bigquery.Client, table: str) -> Iterator[GoldenTitle]:
    # list_rows reads the table directly: no query, so no bytes billed.
    for row in client.list_rows(table, page_size=1000):
        yield GoldenTitle.model_validate(dict(row.items()))


def iter_similar_titles(
    client: bigquery.Client, table: str
) -> Iterator[tuple[str, list[Neighbour]]]:
    """Each title's nearest neighbours, nearest first (marts.title_similar, Phase 5)."""
    for row in client.list_rows(table, page_size=1000):
        yield row["katalogi_id"], [Neighbour(n["katalogi_id"], n["score"]) for n in row["similar"]]
