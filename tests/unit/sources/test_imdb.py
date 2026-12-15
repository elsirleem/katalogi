import gzip
from pathlib import Path

import httpx

from katalogi.sources.imdb import ImdbDatasets, scan_tsv
from tests.conftest import no_sleep

TSV = 'tconst\tprimaryTitle\tstartYear\ntt0000001\tSay "Hello"\t\\N\ntt0000002\tPlain\t1999\n'


def test_download_writes_file_and_skips_when_present(tmp_path: Path) -> None:
    body = gzip.compress(TSV.encode())
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.url.path == "/title.basics.tsv.gz"
        return httpx.Response(200, content=body)

    with ImdbDatasets(
        base_url="https://imdb.test", transport=httpx.MockTransport(handler), sleep=no_sleep
    ) as imdb:
        first = imdb.download("title.basics", tmp_path)
        second = imdb.download("title.basics", tmp_path)

    assert first == second == tmp_path / "title.basics.tsv.gz"
    assert first.read_bytes() == body
    assert calls == 1
    assert not list(tmp_path.glob("*.part"))


def test_scan_tsv_handles_imdb_nulls_and_unquoted_text(tmp_path: Path) -> None:
    path = tmp_path / "title.basics.tsv.gz"
    path.write_bytes(gzip.compress(TSV.encode()))

    rows = scan_tsv(path).collect().to_dicts()

    assert rows == [
        {"tconst": "tt0000001", "primaryTitle": 'Say "Hello"', "startYear": None},
        {"tconst": "tt0000002", "primaryTitle": "Plain", "startYear": "1999"},
    ]
