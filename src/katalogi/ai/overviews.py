"""ai-overviews: Finnish overviews for titles TMDB has none for, machine-translated from English.

Runs each night before dbt and works from the last build (marts.golden_titles):

- It picks titles that have an English overview but no Finnish one from TMDB, and whose
  current English text hasn't been translated with METHOD_VERSION yet, most-voted first.
- It translates at most `per_run` of them (the brief's per-run cap on AI calls) and appends
  them to ai.fi_overviews. dbt merges them into the golden record, flagged
  `fi_ai_generated`, with METHOD@METHOD_VERSION in `lineage.ai_generator`. TMDB's own
  Finnish always wins.
- It stops at `monthly_characters`, below Cloud Translation's free 500,000 characters a
  month, so the job never costs money.

Cloud Translation, not Gemini: Gemini text models need an upgraded billing account
(ADR-0010). Re-running is safe: a translated text is skipped by its hash.
"""

import hashlib
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

import structlog
from google.cloud import bigquery

log = structlog.get_logger(__name__)

METHOD = "cloud-translation-v3/nmt"
METHOD_VERSION = "1"  # bump when the request changes (model, languages): retranslates all
FREE_MONTHLY_CHARACTERS = 500_000
LIST_USD_PER_MILLION_CHARACTERS = 20.0  # past the free tier
REQUEST_CHARACTERS = 25_000  # Cloud Translation recommends under 30,000 per request


@dataclass(frozen=True)
class Candidate:
    katalogi_id: str
    overview_en: str


@dataclass(frozen=True)
class Result:
    translated: int
    characters: int
    month_characters: int
    stopped_by_budget: bool


class Translator(Protocol):
    def to_finnish(self, texts: Sequence[str]) -> list[str]: ...


class OverviewStore(Protocol):
    def candidates(self, limit: int) -> list[Candidate]:
        """Titles still needing a translation, most-voted first."""
        ...

    def characters_this_month(self) -> int: ...

    def append(self, rows: list[dict[str, Any]]) -> None: ...


def text_sha256(text: str) -> str:
    """The same hash as dbt's to_hex(sha256(...)), so the build can match translations."""
    return hashlib.sha256(text.encode()).hexdigest()


def within_budget(candidates: Sequence[Candidate], used: int, budget: int) -> list[Candidate]:
    picked: list[Candidate] = []
    for candidate in candidates:
        used += len(candidate.overview_en)
        if used > budget:
            break
        picked.append(candidate)
    return picked


def requests(candidates: Sequence[Candidate]) -> Iterator[list[Candidate]]:
    """Group candidates into requests of at most REQUEST_CHARACTERS."""
    batch: list[Candidate] = []
    size = 0
    for candidate in candidates:
        if batch and size + len(candidate.overview_en) > REQUEST_CHARACTERS:
            yield batch
            batch, size = [], 0
        batch.append(candidate)
        size += len(candidate.overview_en)
    if batch:
        yield batch


def run(
    store: OverviewStore,
    translator: Translator,
    per_run: int,
    monthly_characters: int,
    now: datetime | None = None,
) -> Result:
    created_at = (now or datetime.now(UTC)).isoformat()
    used = store.characters_this_month()
    candidates = store.candidates(per_run)
    picked = within_budget(candidates, used, min(monthly_characters, FREE_MONTHLY_CHARACTERS))

    rows: list[dict[str, Any]] = []
    for batch in requests(picked):
        finnish = translator.to_finnish([c.overview_en for c in batch])
        rows += [
            {
                "katalogi_id": c.katalogi_id,
                "source_sha256": text_sha256(c.overview_en),
                "method": METHOD,
                "method_version": METHOD_VERSION,
                "overview_fi": fi,
                "characters": len(c.overview_en),  # Cloud Translation bills code points sent
                "created_at": created_at,
            }
            for c, fi in zip(batch, finnish, strict=True)
        ]
    if rows:
        store.append(rows)

    characters = sum(r["characters"] for r in rows)
    result = Result(len(rows), characters, used + characters, len(picked) < len(candidates))
    log.info(
        "ai_cost",
        step="ai-overviews",
        method=f"{METHOD}@{METHOD_VERSION}",
        translated=result.translated,
        characters=characters,
        month_characters=result.month_characters,
        free_monthly_characters=FREE_MONTHLY_CHARACTERS,
        # What these characters would cost at list price, and what is billed: only the part
        # of the month past the free tier (never, while the budget stays below it).
        list_price_usd=usd(characters),
        billed_usd=usd(billable(used + characters) - billable(used)),
        stopped_by_budget=result.stopped_by_budget,
    )
    return result


def billable(month_characters: int) -> int:
    return max(0, month_characters - FREE_MONTHLY_CHARACTERS)


def usd(characters: int) -> float:
    return round(characters * LIST_USD_PER_MILLION_CHARACTERS / 1_000_000, 4)


class CloudTranslator:
    def __init__(self, project_id: str) -> None:
        from google.cloud import translate_v3  # only the cloud job needs the client

        self._client = translate_v3.TranslationServiceClient()
        self._parent = f"projects/{project_id}/locations/global"

    def to_finnish(self, texts: Sequence[str]) -> list[str]:
        response = self._client.translate_text(
            request={
                "parent": self._parent,
                "contents": list(texts),
                "mime_type": "text/plain",
                "source_language_code": "en",
                "target_language_code": "fi",
            }
        )
        return [t.translated_text for t in response.translations]


CANDIDATES_SQL = """
select g.katalogi_id, g.overview.en as overview_en
from `{golden}` as g
left join (
    select distinct katalogi_id, source_sha256
    from `{overviews}`
    where method_version = @method_version
) as done
    on done.katalogi_id = g.katalogi_id and done.source_sha256 = to_hex(sha256(g.overview.en))
where g.overview.en is not null
    and (g.overview.fi is null or g.overview.fi_ai_generated)
    and done.katalogi_id is null
order by g.ratings.imdb.votes desc nulls last, g.katalogi_id
limit @limit
"""

MONTH_SQL = """
select coalesce(sum(characters), 0) as characters
from `{overviews}`
where created_at >= timestamp_trunc(current_timestamp(), month)
"""


class BigQueryOverviewStore:
    def __init__(self, client: bigquery.Client, golden_table: str, overviews_table: str) -> None:
        self._client = client
        self._golden = golden_table
        self._overviews = overviews_table

    def candidates(self, limit: int) -> list[Candidate]:
        config = bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ScalarQueryParameter("method_version", "STRING", METHOD_VERSION),
                bigquery.ScalarQueryParameter("limit", "INT64", limit),
            ]
        )
        sql = CANDIDATES_SQL.format(golden=self._golden, overviews=self._overviews)
        rows = self._client.query_and_wait(sql, job_config=config)
        return [Candidate(row["katalogi_id"], row["overview_en"]) for row in rows]

    def characters_this_month(self) -> int:
        rows = list(self._client.query_and_wait(MONTH_SQL.format(overviews=self._overviews)))
        return int(rows[0]["characters"])

    def append(self, rows: list[dict[str, Any]]) -> None:
        config = bigquery.LoadJobConfig(
            schema=self._client.get_table(self._overviews).schema,
            write_disposition=bigquery.WriteDisposition.WRITE_APPEND,
            # Terraform owns the table. Without this, BigQuery wants permission to create
            # tables in the dataset, and the job may only append to this one.
            create_disposition=bigquery.CreateDisposition.CREATE_NEVER,
        )
        # A load job, not streaming: free, and the rows are queryable at once.
        self._client.load_table_from_json(rows, self._overviews, job_config=config).result()
