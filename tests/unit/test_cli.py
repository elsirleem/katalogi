from datetime import date

import pytest

from katalogi.cli import parse_args
from katalogi.pipeline import STEPS


def test_run_and_every_step_are_commands() -> None:
    for command in ["run", *STEPS]:
        assert parse_args([command]).command == command


def test_date_option() -> None:
    assert parse_args(["build", "--date", "2026-12-15"]).date == date(2026, 12, 15)
    assert parse_args(["run"]).date is None


def test_unknown_command_is_an_error() -> None:
    with pytest.raises(SystemExit):
        parse_args(["deploy"])
