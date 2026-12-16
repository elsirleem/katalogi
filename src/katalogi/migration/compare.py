"""Compare golden records from two builds (local Python vs cloud dbt), field by field.

Records are paired by katalogi_id, which both builds derive the same way from the IMDb id.
lineage.updated_at is left out: it's the build time, so it always differs.
"""

from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from katalogi.models import GoldenTitle

FIELDS = (
    "type",
    "ids.imdb",
    "ids.tmdb",
    "ids.wikidata",
    "title.original",
    "title.en",
    "title.fi",
    "year",
    "runtime_min",
    "genres",
    "countries",
    "overview.en",
    "overview.fi",
    "people.directors",
    "people.top_cast",
    "ratings.imdb",
    "ratings.tmdb",
    "availability_fi",
    "match.method",
    "match.confidence",
    "lineage.sources",
)
EXAMPLES_PER_FIELD = 3


@dataclass
class ParityReport:
    local_records: int
    cloud_records: int
    matched: int
    only_local: list[str] = field(default_factory=list)
    only_cloud: list[str] = field(default_factory=list)
    field_mismatches: dict[str, int] = field(default_factory=dict)
    examples: dict[str, list[str]] = field(default_factory=dict)

    @property
    def identical(self) -> bool:
        return not (self.only_local or self.only_cloud or self.field_mismatches)


def _get(doc: dict[str, Any], path: str) -> Any:
    value: Any = doc
    for key in path.split("."):
        value = value.get(key) if isinstance(value, dict) else None
    return value


def compare(local: Iterable[GoldenTitle], cloud: Iterable[GoldenTitle]) -> ParityReport:
    local_docs = {t.katalogi_id: t.model_dump(mode="json") for t in local}
    cloud_docs = {t.katalogi_id: t.model_dump(mode="json") for t in cloud}
    shared = sorted(local_docs.keys() & cloud_docs.keys())

    mismatches: Counter[str] = Counter()
    examples: dict[str, list[str]] = defaultdict(list)
    for kid in shared:
        for path in FIELDS:
            if _get(local_docs[kid], path) != _get(cloud_docs[kid], path):
                mismatches[path] += 1
                if len(examples[path]) < EXAMPLES_PER_FIELD:
                    examples[path].append(kid)

    return ParityReport(
        local_records=len(local_docs),
        cloud_records=len(cloud_docs),
        matched=len(shared),
        only_local=sorted(local_docs.keys() - cloud_docs.keys()),
        only_cloud=sorted(cloud_docs.keys() - local_docs.keys()),
        field_mismatches=dict(mismatches.most_common()),
        examples=dict(examples),
    )
