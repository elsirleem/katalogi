import importlib
from importlib.metadata import version

import pytest

import katalogi

SUBPACKAGES = ["sources", "ingest", "matching", "serving", "api", "ai"]


def test_version_matches_installed_metadata() -> None:
    assert katalogi.__version__ == version("katalogi")


@pytest.mark.parametrize("name", SUBPACKAGES)
def test_subpackage_imports(name: str) -> None:
    importlib.import_module(f"katalogi.{name}")
