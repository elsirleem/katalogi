"""List the alerts Cloud Monitoring published in the last week (ADR-0011), newest first.

Reads the alerts-log subscription, which keeps every message for a week, acked or not. One
pull can return only part of the backlog, so it pulls until a pull brings nothing new (unacked
messages come back after their ack deadline, so "empty" never comes).

Usage: python scripts/alerts.py PROJECT_ID
"""

import base64
import datetime
import json
import subprocess
import sys
from typing import Any

PULL = ["gcloud", "pubsub", "subscriptions", "pull", "alerts-log", "--limit=100", "--format=json"]


def pull(project: str) -> list[dict[str, Any]]:
    command = [*PULL, f"--project={project}"]
    # A fixed command, with gcloud from PATH as in every Makefile target.
    out = subprocess.run(command, check=True, capture_output=True, text=True).stdout  # noqa: S603
    batch: list[dict[str, Any]] = json.loads(out or "[]")
    return batch


def decode(data: str) -> dict[str, Any]:
    message: dict[str, Any] = json.loads(base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)))
    return message


def when(seconds: object) -> str:
    if not seconds:
        return "-"
    moment = datetime.datetime.fromtimestamp(int(str(seconds)), datetime.UTC)
    return moment.strftime("%Y-%m-%d %H:%M UTC")


def main(project: str) -> None:
    incidents: dict[str, dict[str, Any]] = {}
    seen: set[str] = set()
    for _ in range(10):
        new = [m for m in pull(project) if m["message"]["messageId"] not in seen]
        if not new:
            break
        for received in new:
            seen.add(received["message"]["messageId"])
            incident = decode(received["message"]["data"])["incident"]
            key = f"{incident.get('incident_id')}/{incident.get('state')}"
            incidents[key] = incident
    if not incidents:
        print("No alerts in the last week.")
    for i in sorted(incidents.values(), key=lambda i: int(i.get("started_at") or 0), reverse=True):
        print(
            f"opened {when(i.get('started_at'))}  closed {when(i.get('ended_at')):<20}"
            f"  {i.get('state'):<6} | {i.get('policy_name')} | {i.get('summary', '')[:100]}"
        )


if __name__ == "__main__":
    main(sys.argv[1])
