"""Run independently of the support scheduler. Only timestamps and HTTP status leave Cloud Logging."""

from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
import subprocess

REQUESTS = (
    'resource.type="cloud_run_revision" AND resource.labels.service_name="omi-support-api" '
    'AND log_id("run.googleapis.com/requests") AND httpRequest.requestMethod="POST" '
    'AND httpRequest.requestUrl=~"^https://[^/]+/v1/support/session-staging/sweep$"'
)


def _receipts() -> list[dict]:
    result = subprocess.run(
        [
            "gcloud",
            "logging",
            "read",
            REQUESTS,
            "--project=based-hardware",
            "--freshness=7d",
            "--format=json(timestamp,httpRequest.status)",
        ],
        capture_output=True,
        check=True,
        timeout=60,
    )
    return json.loads(result.stdout)


def _ticket(reason: str, day: date) -> None:
    title = f"Support session staging sweep {reason} for {day} UTC"
    key = hashlib.sha256(title.encode()).hexdigest()
    subprocess.run(
        [
            os.environ["MULTICA_CLI_PATH"],
            "issue",
            "create",
            "--title",
            title,
            "--project",
            os.environ["SUPPORT_PROJECT_ID"],
            "--assignee-id",
            os.environ["SUPPORT_OWNER_ID"],
            "--priority",
            "high",
            "--status",
            "todo",
            "--client-key",
            f"sha256:{key}",
            "--description",
            "Check the session staging sweep per backend/docs/runbooks/support-api-cloud-run.md. "
            "Confirm a fresh successful run. Report counts only.",
        ],
        capture_output=True,
        check=True,
        timeout=30,
    )


def monitor(now: datetime) -> None:
    # At 04:00 the 03:00 UTC run is due. An early manual success cannot mask a missed schedule.
    slot = now.replace(hour=3, minute=0, second=0, microsecond=0)
    if now < slot + timedelta(hours=1):
        slot -= timedelta(days=1)
    try:
        receipts = [
            (datetime.fromisoformat(row["timestamp"]).astimezone(timezone.utc), int(row["httpRequest"]["status"]))
            for row in _receipts()
        ]
        last = max((at for at, code in receipts if code == 200 and at <= now), default=None)
        failures = [at for at, code in receipts if code != 200 and now - timedelta(days=1) <= at <= now]
    except Exception:
        _ticket("monitor unavailable", slot.date())
        raise SystemExit("Unable to read sweep receipts") from None

    missed = last is None or last < slot
    current = (
        not missed and last is not None and now - last < timedelta(days=1) and not any(at >= last for at in failures)
    )
    print(json.dumps({"last_success": last.isoformat() if last else None, "current": current}))
    for day in sorted({at.date() for at in failures}):
        _ticket("failed", day)
    if missed and not any(at >= slot for at in failures):
        _ticket("missed", slot.date())


if __name__ == "__main__":
    monitor(datetime.now(timezone.utc))
