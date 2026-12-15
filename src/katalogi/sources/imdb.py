"""IMDb non-commercial datasets: daily TSV.gz dumps from datasets.imdbws.com."""

import time
from pathlib import Path
from typing import Self

import httpx
import polars as pl
import structlog

from katalogi.sources.http import Sleep, raise_for_retryable, retrying

log = structlog.get_logger(__name__)

DATASETS = ("title.basics", "title.ratings", "title.akas")


class ImdbDatasets:
    def __init__(
        self,
        *,
        base_url: str = "https://datasets.imdbws.com",
        user_agent: str = "katalogi",
        transport: httpx.BaseTransport | None = None,
        sleep: Sleep = time.sleep,
        max_attempts: int = 5,
    ) -> None:
        self._http = httpx.Client(
            base_url=base_url,
            headers={"User-Agent": user_agent},
            timeout=httpx.Timeout(60.0, connect=10.0),
            follow_redirects=True,
            transport=transport,
        )
        self._retry = retrying(max_attempts=max_attempts, sleep=sleep)

    def download(self, dataset: str, dest_dir: Path) -> Path:
        """Download one dataset into dest_dir.

        A file already there is kept as-is: raw data is immutable, and re-runs are cheap.
        """
        target = dest_dir / f"{dataset}.tsv.gz"
        if target.exists() and target.stat().st_size > 0:
            log.info("imdb_download_skipped", dataset=dataset, path=str(target))
            return target
        dest_dir.mkdir(parents=True, exist_ok=True)
        self._retry(self._stream_to_file, f"/{dataset}.tsv.gz", target)
        log.info("imdb_downloaded", dataset=dataset, bytes=target.stat().st_size)
        return target

    def _stream_to_file(self, path: str, target: Path) -> None:
        partial = target.with_name(target.name + ".part")
        with self._http.stream("GET", path) as response:
            raise_for_retryable(response)
            response.raise_for_status()
            with partial.open("wb") as f:
                for chunk in response.iter_bytes(1 << 20):
                    f.write(chunk)
        partial.replace(target)  # atomic: a crash never leaves a half file under the real name

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def scan_tsv(path: Path) -> pl.LazyFrame:
    """Lazily read an IMDb TSV(.gz) with every column as a string.

    IMDb writes \\N for null and never quotes fields, so quote handling is off.
    """
    return pl.scan_csv(path, separator="\t", quote_char=None, null_values="\\N", infer_schema=False)
