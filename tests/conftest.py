import json
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(relative_path: str) -> Any:
    return json.loads((FIXTURES / relative_path).read_text(encoding="utf-8"))


def no_sleep(_: float) -> None:
    """Stand-in for time.sleep so retry and rate-limit tests run instantly."""
