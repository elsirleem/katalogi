import json

import pytest
import structlog

from katalogi.log import configure_logging


@pytest.mark.parametrize(
    ("method", "severity"), [("info", "INFO"), ("warning", "WARNING"), ("error", "ERROR")]
)
def test_json_logs_carry_the_severity_cloud_logging_reads(
    capsys: pytest.CaptureFixture[str], method: str, severity: str
) -> None:
    configure_logging("INFO", "json")
    getattr(structlog.get_logger(), method)("something_happened", count=3)

    line = json.loads(capsys.readouterr().err)
    assert line["severity"] == severity
    assert line["event"] == "something_happened"
    assert line["count"] == 3
