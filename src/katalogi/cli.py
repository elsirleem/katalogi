"""Command line: ``katalogi run`` for the whole pipeline, or one step by name."""

import argparse
import os
import time
from collections.abc import Sequence
from datetime import UTC, date, datetime

import structlog

from katalogi.config import get_settings
from katalogi.log import configure_logging
from katalogi.migration.commands import ACTIONS as MIGRATE_ACTIONS
from katalogi.pipeline import LOCAL_RUN, STEPS

log = structlog.get_logger("katalogi.cli")


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--date",
        type=date.fromisoformat,
        default=None,
        help="run date, YYYY-MM-DD (default: today in UTC). Re-running a date replaces its data.",
    )
    parser = argparse.ArgumentParser(prog="katalogi", description="Katalogi pipeline jobs.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    commands.add_parser("run", parents=[common], help="the local pipeline: " + ", ".join(LOCAL_RUN))
    for name, (_, description) in STEPS.items():
        commands.add_parser(name, parents=[common], help=description)

    migrate = commands.add_parser(
        "migrate", help="one-off MariaDB -> GCS -> BigQuery migration and parity checks"
    )
    migrate.add_argument("action", choices=list(MIGRATE_ACTIONS))
    migrate.add_argument(
        "--date", type=date.fromisoformat, default=None, help="only this partition (default: all)"
    )
    bench = commands.add_parser(
        "bench",
        help="time the API's id lookups (key from KATALOGI_API_KEY); exit 1 if p95 >= 200 ms",
    )
    bench.add_argument("--url", default=os.environ.get("KATALOGI_API_URL"), help="API base URL")
    bench.add_argument("--requests", type=int, default=300, help="lookups to time")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_format)
    if args.command == "bench":
        from katalogi import bench

        api_key = os.environ.get("KATALOGI_API_KEY", "")
        if not (args.url and api_key):
            log.error("bench_needs_url_and_key", hint="set KATALOGI_API_URL and KATALOGI_API_KEY")
            return 2
        return bench.main(args.url, api_key, args.requests)
    if args.command == "migrate":
        from katalogi.migration import commands as migration  # needs the GCP clients

        return migration.run(args.action, settings, args.date)

    run_date: date = args.date or datetime.now(UTC).date()
    steps = list(LOCAL_RUN) if args.command == "run" else [args.command]

    for name in steps:
        step, _ = STEPS[name]
        started = time.perf_counter()
        log.info("step_started", step=name, run_date=run_date.isoformat())
        try:
            step(settings, run_date)
        except Exception:
            log.exception("step_failed", step=name, run_date=run_date.isoformat())
            return 1
        log.info("step_finished", step=name, seconds=round(time.perf_counter() - started, 1))
    return 0
