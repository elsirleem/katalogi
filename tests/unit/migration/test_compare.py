from datetime import UTC, datetime

from katalogi.migration.compare import compare
from katalogi.models import GoldenTitle, TitleNames
from tests.unit.api.test_api import SHAWSHANK


def variant(**changes: object) -> GoldenTitle:
    return SHAWSHANK.model_copy(update=changes)


def test_identical_builds_report_no_differences_even_with_new_timestamps() -> None:
    later = variant(lineage=SHAWSHANK.lineage.model_copy(update={"updated_at": datetime.now(UTC)}))

    report = compare([SHAWSHANK], [later])

    assert report.identical
    assert (report.local_records, report.cloud_records, report.matched) == (1, 1, 1)


def test_reports_missing_records_and_differing_fields_with_examples() -> None:
    other = variant(katalogi_id="kt_00000000000000ff")
    cloud_shawshank = variant(title=TitleNames(original="The Shawshank Redemption", en=None))

    report = compare([SHAWSHANK, other], [cloud_shawshank])

    assert report.only_local == ["kt_00000000000000ff"]
    assert report.only_cloud == []
    assert report.field_mismatches == {"title.en": 1, "title.fi": 1}
    assert report.examples["title.en"] == [SHAWSHANK.katalogi_id]
    assert not report.identical
