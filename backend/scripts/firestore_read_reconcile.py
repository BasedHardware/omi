#!/usr/bin/env python3
"""Reconcile daily billed Firestore read operations with process ledger logs."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterable, Mapping
from typing import Any

FINOPS_DIR = pathlib.Path(__file__).resolve().parent / "finops"
if str(FINOPS_DIR) not in sys.path:
    sys.path.insert(0, str(FINOPS_DIR))

import finops_config  # noqa: E402


def billing_table() -> str:
    """FINOPS_GCP_BILLING_TABLE, else the private config; never the predecessor table."""
    return finops_config.checked_billing_export_table()


PROJECT_ID = "based-hardware"
# Services we ship that read Firestore. A ledger row from any of them,
# including pusher, still sums into the scaled sample.
SHIPPED_SERVICES = frozenset(
    {
        "backend",
        "backend-sync",
        "backend-sync-backfill",
        "backend-integration",
        "desktop-backend",
        "backend-listen",
        "pusher",
    }
)
# Prod pusher is still the pre-ledger image. Its ledger promotion was
# refused because main had moved, and this measurement card must not
# qualify or ship a later main to drag pusher onto the ledger. Until a
# normal promotion is serving pusher on a ledger SHA, a missing pusher
# snapshot is a known exclusion: it does not make the day incomplete, and
# pusher is not part of the hot tail.
# Cloud Run backend-projection-pump was deleted on 2026-12-11 (SCA-8585); the
# service is out of SHIPPED_SERVICES, so it needs no completeness exclusion.
# Rollback: remove pusher from this set once serving live on a ledger SHA so a
# missing snapshot exits loud again.
COMPLETENESS_EXCLUDED = frozenset({"pusher"})
REQUIRED_SERVICES = SHIPPED_SERVICES - COMPLETENESS_EXCLUDED
# Always-on services that receive traffic through the end of a UTC day.
# Idle or cron processes flush their own final snapshot and are not required
# to emit again in the last minutes of the day.
HOT_SERVICES = frozenset({"backend", "backend-listen", "pusher"}) - COMPLETENESS_EXCLUDED
# A service required only from its first full day of ledger snapshots, so the D-2 cron does not
# score earlier days red. Empty since the backend-projection-pump retirement (2026-12-11,
# SCA-8585); a future service with a mid-window ledger start adds its first full day here.
REQUIRED_FROM: dict[str, str] = {}


def _required_on(day: str, services: frozenset[str]) -> frozenset[str]:
    return frozenset(s for s in services if day >= REQUIRED_FROM.get(s, ""))


HOT_TAIL = dt.timedelta(minutes=15)
COUNTERS = ("lookup", "not_found", "query")
ERROR_BAR = {
    "sampling": "0 (p=1)",
    "tail": (
        "bounded for backend and backend-listen when a snapshot exists in the last 15 minutes of the UTC day; "
        "pusher (pre-ledger image) is a recorded completeness exclusion; otherwise unknown"
    ),
    "bias": "index-entry and other billing-model bias is not quantified; ±2% is an operational allowance, not proof bias is under 2%",
}


def _parse_time(value: Any) -> dt.datetime | None:
    if isinstance(value, dt.datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def reduce_ledger(
    day: str, records: Iterable[Mapping[str, Any]]
) -> tuple[int, bool, set[str], dict[tuple[str, str], dt.datetime | None], dict[str, int]]:
    """Deduplicate snapshots by service/epoch/day and sum their cumulative values.

    Tier counts (schema 2) are summed from each latest snapshot exactly like the
    kind counters; schema-1 snapshots without ``tier_counts`` contribute nothing
    and leave that service's reads in the unattributed share of the day.
    """
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    for record in records:
        if record.get("event") != "firestore_read_ledger" or record.get("day") != day:
            continue
        service, epoch = record.get("service"), record.get("epoch")
        if not isinstance(service, str) or not isinstance(epoch, str):
            continue
        key = (service, epoch)
        candidate = dict(record)
        candidate["_seq"] = int(record.get("seq", 0) or 0)
        candidate["_emitted_at"] = _parse_time(record.get("emitted_at") or record.get("timestamp"))
        old = latest.get(key)
        if old is None or candidate["_seq"] > old["_seq"]:
            latest[key] = candidate
        elif candidate["_seq"] == old["_seq"]:
            for counter in COUNTERS:
                candidate[counter] = max(int(candidate.get(counter, 0) or 0), int(old.get(counter, 0) or 0))
            candidate["unscoped"] = int(bool(candidate.get("unscoped")) or bool(old.get("unscoped")))
            prior_time = old.get("_emitted_at")
            new_time = candidate.get("_emitted_at")
            candidate["_emitted_at"] = max((t for t in (prior_time, new_time) if t is not None), default=None)
            latest[key] = candidate
    instrumented = sum(int(record.get(counter, 0) or 0) for record in latest.values() for counter in COUNTERS)
    tier_totals: dict[str, int] = {}
    for record in latest.values():
        tier_counts = record.get("tier_counts")
        if not isinstance(tier_counts, Mapping):
            continue
        for tier, count in tier_counts.items():
            if isinstance(tier, str) and isinstance(count, int) and not isinstance(count, bool) and count > 0:
                tier_totals[tier] = tier_totals.get(tier, 0) + count
    unscoped = any(bool(record.get("unscoped")) for record in latest.values())
    services = {service for service, _ in latest}
    emitted = {(service, epoch): record.get("_emitted_at") for (service, epoch), record in latest.items()}
    return instrumented, unscoped, services, emitted, tier_totals


def reconcile(day: str, billed: float, records: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Pure day outcome calculation. emitted_at/timestamp values must be parseable for healthy."""
    parsed_day = dt.date.fromisoformat(day)
    day_end = dt.datetime.combine(parsed_day + dt.timedelta(days=1), dt.time(), tzinfo=dt.timezone.utc)
    instrumented, unscoped, services, emitted, tier_totals = reduce_ledger(day, records)
    billed = float(billed)
    residual = billed - instrumented
    residual_pct = residual / billed * 100 if billed else None
    hot = _required_on(day, HOT_SERVICES)
    latest_hot: dict[str, dt.datetime | None] = {}
    for (service, _epoch), stamp in emitted.items():
        if service not in hot:
            continue
        previous = latest_hot.get(service)
        if stamp is not None and (previous is None or stamp > previous):
            latest_hot[service] = stamp
    tail_ok = all((stamp := latest_hot.get(service)) is not None and stamp >= day_end - HOT_TAIL for service in hot)
    complete = _required_on(day, REQUIRED_SERVICES) <= services and not unscoped and tail_ok and billed > 0
    if not complete:
        outcome = "incomplete"
    elif -0.02 <= residual / billed <= 0.02:
        outcome = "healthy"
    elif residual / billed > 0.02:
        outcome = "audit_required"
    else:
        outcome = "accounting_failure"
    error_bar = dict(ERROR_BAR)
    if not tail_ok:
        error_bar["tail"] = "unknown"
    return {
        "day": day,
        "billed": billed,
        "instrumented": instrumented,
        "residual": residual,
        "residual_pct": residual_pct,
        "outcome": outcome,
        "reads_by_tier": dict(sorted(tier_totals.items())),
        "completeness_excluded": sorted(COMPLETENESS_EXCLUDED),
        "error_bar": error_bar,
    }


_HOUR_LOG_LIMIT = 20000


def _closed_day(day: str) -> dt.date:
    parsed = dt.date.fromisoformat(day)
    if parsed.isoformat() != day:
        raise ValueError("day must be YYYY-MM-DD")
    return parsed


def fetch_billing(start_dt: dt.datetime) -> tuple[float, int, int]:
    """Return billed requests and UTC hour coverage before and after the SKU filter."""
    end_dt = start_dt + dt.timedelta(days=1)
    start = start_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    end = end_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    # The ledger is project-wide. Match the same family as finops/gcp_component_classifier.sql,
    # including named databases and regional suffixes. Keep other rows for the freshness check.
    sql = f"""WITH project_usage AS (
  SELECT TIMESTAMP_TRUNC(usage_start_time, HOUR) AS usage_hour, usage.amount AS amount,
         service.description = 'App Engine'
         AND sku.description LIKE 'Cloud Firestore Read Ops%'
         AND usage.unit = 'requests' AS is_read
  FROM `{billing_table()}`
  WHERE _PARTITIONTIME >= TIMESTAMP_SUB(TIMESTAMP('{start}'), INTERVAL 2 DAY)
    AND _PARTITIONTIME < TIMESTAMP_ADD(TIMESTAMP('{end}'), INTERVAL 2 DAY)
    AND usage_start_time >= TIMESTAMP('{start}') AND usage_start_time < TIMESTAMP('{end}')
    AND project.id = '{PROJECT_ID}'
)
SELECT COALESCE(SUM(IF(is_read, amount, 0)), 0) AS billed,
       COUNT(DISTINCT usage_hour) AS project_hours,
       COUNT(DISTINCT IF(is_read, usage_hour, NULL)) AS read_hours
FROM project_usage"""
    try:
        # BigQuery REST jobs.query with a token minted in-process from the
        # ambient credential via google-auth, which reads
        # GOOGLE_APPLICATION_CREDENTIALS natively — including auth@v3's WIF
        # external-account credential. The `bq` CLI AND gcloud's own
        # print-access-token are unusable accountlessly here: both resolve an
        # "already authenticated account" from an interactive-session config
        # that federated CI never has (FC-bq-federated-quota-project: seven
        # dispatches). The REST path plus google-auth has no account layer.
        # timeoutMs is raised to the HTTP budget: jobs.query answers HTTP 200
        # with jobComplete=false and no rows when the aggregate outlives the
        # default 10s server wait, which would read as a zero bill.
        import google.auth
        import google.auth.transport.requests

        credentials, _ = google.auth.default(scopes=("https://www.googleapis.com/auth/cloud-platform",))
        credentials.refresh(google.auth.transport.requests.Request())
        token = credentials.token
        endpoint = f"https://bigquery.googleapis.com/bigquery/v2/projects/{PROJECT_ID}/queries"
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        body = json.dumps({"query": sql, "useLegacySql": False, "timeoutMs": 120000}).encode()
        last_error = "no attempt"
        payload: dict[str, Any] | None = None
        for attempt in range(3):
            request = urllib.request.Request(endpoint, data=body, headers=headers)
            try:
                with urllib.request.urlopen(request, timeout=120) as response:
                    loaded = json.load(response)
                if not isinstance(loaded, dict) or not loaded.get("jobComplete"):
                    last_error = f"jobs.query incomplete after timeoutMs: jobComplete=false (attempt {attempt + 1})"
                    continue
                payload = loaded
                break
            except urllib.error.HTTPError as exc:
                body_text = exc.read().decode(errors="replace")
                last_error = f"HTTP {exc.code}: {body_text[:400]}"
                if exc.code < 500 and exc.code != 429:
                    break
            except (urllib.error.URLError, TimeoutError) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
            time.sleep(5 * (attempt + 1))
        if payload is None or not payload.get("jobComplete"):
            raise RuntimeError(f"billing query failed after 3 attempts; last: {last_error}")
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or "").strip().splitlines()
        raise RuntimeError(
            f"bq token mint failed (rc={exc.returncode}): {detail[-1] if detail else '<no stderr>'}"
        ) from exc
    # A completed scalar aggregate always returns one row, even for an empty export.
    (row,) = payload["rows"]
    billed, project_hours, read_hours = (field["v"] for field in row["f"])
    return float(billed), int(project_hours), int(read_hours)


def billing_status(billed: float, project_hours: int, read_hours: int) -> str:
    if project_hours < 24:
        return "export_lag"
    if not read_hours:
        return "no_matching_reads"
    if read_hours < 24:
        return "partial_reads"
    return "ready" if billed > 0 else "zero_usage"


def fetch_ledger(start_dt: dt.datetime) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for hour in range(24):
        hour_start = start_dt + dt.timedelta(hours=hour)
        hour_end = hour_start + dt.timedelta(hours=1)
        filter_expr = (
            f'timestamp >= "{hour_start.strftime("%Y-%m-%dT%H:%M:%SZ")}" AND '
            f'timestamp < "{hour_end.strftime("%Y-%m-%dT%H:%M:%SZ")}" AND '
            '(jsonPayload.event="firestore_read_ledger" OR textPayload:"firestore_read_ledger")'
        )
        logs = subprocess.run(
            [
                "gcloud",
                "logging",
                "read",
                filter_expr,
                "--project=based-hardware",
                "--format=json",
                f"--limit={_HOUR_LOG_LIMIT}",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        entries = json.loads(logs.stdout or "[]")
        if len(entries) >= _HOUR_LOG_LIMIT:
            raise RuntimeError(
                f"ledger log page for {hour_start.isoformat()} hit {_HOUR_LOG_LIMIT}; refusing a partial day"
            )
        for entry in entries:
            payload = entry.get("jsonPayload")
            if not isinstance(payload, dict):
                text_payload = entry.get("textPayload", "")
                try:
                    payload = json.loads(text_payload)
                except (TypeError, ValueError):
                    brace = text_payload.find("{") if isinstance(text_payload, str) else -1
                    if brace < 0:
                        continue
                    try:
                        payload = json.loads(text_payload[brace:])
                    except ValueError:
                        continue
                if not isinstance(payload, dict):
                    continue
            payload["timestamp"] = entry.get("timestamp")
            records.append(payload)
    return records


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--day", required=True, help="Closed UTC day YYYY-MM-DD")
    args = parser.parse_args(argv)
    status = "query_failed"
    billed = 0.0
    coverage = {}
    try:
        start = dt.datetime.combine(_closed_day(args.day), dt.time(), tzinfo=dt.timezone.utc)
        billed, project_hours, read_hours = fetch_billing(start)
        coverage = {"project_hours": project_hours, "read_hours": read_hours}
        status = billing_status(billed, project_hours, read_hours)
        result = reconcile(args.day, billed, fetch_ledger(start))
        if status != "ready":
            result["outcome"] = "incomplete"
    except Exception as exc:
        print(f"firestore read reconciliation fetch failed: {exc}", file=sys.stderr)
        try:
            result = reconcile(args.day, billed, [])
        except ValueError:
            result = {
                "day": args.day,
                "billed": 0,
                "instrumented": 0,
                "residual": 0,
                "residual_pct": None,
                "outcome": "incomplete",
                "reads_by_tier": {},
                "completeness_excluded": sorted(COMPLETENESS_EXCLUDED),
                "error_bar": dict(ERROR_BAR),
            }
    result.update(billing_status=status, **coverage)
    print(json.dumps(result, separators=(",", ":"), sort_keys=True))
    return {"healthy": 0, "audit_required": 2, "accounting_failure": 3, "incomplete": 4}[result["outcome"]]


if __name__ == "__main__":
    raise SystemExit(main())
