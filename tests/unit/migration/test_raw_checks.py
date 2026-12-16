from datetime import UTC, date, datetime
from decimal import Decimal

from katalogi.migration.raw import canonical, checksum

COLUMNS = ("tconst", "average_rating", "fetched_at", "payload", "end_year")


def test_same_row_from_each_database_has_the_same_canonical_text() -> None:
    # What MariaDB hands back vs what BigQuery hands back for one migrated row.
    mariadb_row = {
        "tconst": "tt0111161",
        "average_rating": Decimal("9.3"),
        "fetched_at": datetime(2026, 12, 15, 10, 30, 0, 123456),  # naive UTC
        "payload": {"vote_average": 8.0, "title": "Shawshank", "genres": [{"id": 18}]},
        "end_year": None,
    }
    bigquery_row = {
        "tconst": "tt0111161",
        "average_rating": Decimal("9.30"),  # NUMERIC keeps trailing zeros
        "fetched_at": datetime(2026, 12, 15, 10, 30, 0, 123456, tzinfo=UTC),
        "payload": {"genres": [{"id": 18}], "title": "Shawshank", "vote_average": 8},  # JSON type
        "end_year": None,
    }

    assert checksum([mariadb_row], COLUMNS) == checksum([bigquery_row], COLUMNS)


def test_checksum_ignores_row_order_but_not_values() -> None:
    a = {"tconst": "tt1", "average_rating": 1.5, "fetched_at": None, "payload": {}, "end_year": 1}
    b = {**a, "tconst": "tt2"}

    assert checksum([a, b], COLUMNS) == checksum([b, a], COLUMNS)
    assert checksum([a, b], COLUMNS) != checksum([a, {**b, "end_year": 2}], COLUMNS)
    assert checksum([a, b], COLUMNS)[0] == 2


def test_missing_and_empty_values_stay_distinct() -> None:
    assert canonical(None) != canonical("")
    assert canonical(date(2026, 12, 15)) == "2026-12-15"
    assert canonical(Decimal("10.0")) == canonical(10) == "10"
