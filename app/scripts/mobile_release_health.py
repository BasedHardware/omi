#!/usr/bin/env python3
"""Unified deterministic health gate for Omi mobile releases (iOS + Android).

Used for both initial production admission (`--stage admit`) and staged
rollout hops (`--stage hop`: Android 10%->50%->100%, iOS phased->100%).

Three layers, evaluated deterministically with zero third-party dependencies:
1. Android Play Vitals (`playdeveloperreporting.googleapis.com`):
   - Reads hourly (24h) and daily (7d) userPerceivedCrashRate + userPerceivedAnrRate
     by versionCode using GCLOUD_SERVICE_ACCOUNT_CREDENTIALS (or GOOGLE_APPLICATION_CREDENTIALS).
   - Hard-breaches (`action="halt"`) when distinctUsers >= 20 and crash rate exceeds
     max(2x baseline, 2.5%) or ANR rate exceeds max(2x baseline, 1.5%), attaching
     top Play Vitals errorIssues signatures.
   - Thin-sample admission (`stage="admit"`): allows initial production admission when
     Play Vitals has <20 users yet (upstream CI smoke in `mobile-app-checks.yml`
     gates the build before upload). Clean thin hops can advance at the train deadline.
   - Any thin window (<20 users) whose observed crash/ANR rate is already above
     the absolute floor halts admission and holds hops, even when another
     window is eligible and calm.
2. iOS Crashlytics BigQuery (ready-to-enable hook):
   - When `CRASHLYTICS_BQ_PROJECT` is unset, reports `not_enabled` without blocking.
   - When `CRASHLYTICS_BQ_PROJECT` is set, queries the exported `firebase_crashlytics`
     / `firebase_sessions` tables for per-build crash-free session rate (halting on
     breach, holding on query errors, allowing thin hop samples).
3. Capture & recording health (PostHog, shared with `mobile_capture_health.py`):
   - Reweights BOTH `Capture Wedge Detected` AND `Device Session Ended` by `100 / omi_sample_pct`
     for rate comparisons while enforcing all sample-size floors on raw observed user counts.
   - Thin-sample rule (`stage="admit"`): allows initial production admission even with
     <20 observed pendant users when no regression is present; enforces statistical
     checks for diagnostics only on rollout hops (`stage="hop"`).

Overrides:
- `TRAIN_CAPTURE_HEALTH_OVERRIDE`: bypasses ONLY `capture_health` holds/halts; never
  bypasses Play Vitals or Crashlytics crash/ANR halts.
- `TRAIN_HEALTH_OVERRIDE`: explicit unified override for any check.

Verdict actions:
- `proceed`: healthy (or admitted under the thin-sample rule).
- `hold`:    required store metrics unreadable, Play sample waiting, or admission
             telemetry unavailable. PostHog read errors are advisory on hops.
- `halt`:    confirmed regression breach; block admission and auto-halt/pause live rollout.

Also provides `sync_posthog_canary_builds()` to keep the `canaryBuilds` exemption
on PostHog's 3 sampling Hog functions synchronized with active Beta / <100% rollout builds.
"""

from __future__ import annotations

import argparse
import base64
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mobile_capture_health as capture_health  # noqa: E402

PACKAGE_NAME = "com.friend.ios"
PLAY_REPORTING_BASE = f"https://playdeveloperreporting.googleapis.com/v1beta1/apps/{PACKAGE_NAME}"
PLAY_REPORTING_SCOPE = "https://www.googleapis.com/auth/playdeveloperreporting"
BQ_READONLY_SCOPE = "https://www.googleapis.com/auth/bigquery.readonly"

# Deterministic Play Vitals thresholds (calibrated against Android 1500 baseline
# ~0.7%-1.9% crash / ~0.5%-1.5% ANR vs 1682 regression 14.7% crash / 2.35% ANR).
VITALS_MIN_USERS = 20
VITALS_BASELINE_MIN_USERS = 50
CRASH_RATE_FLOOR = 0.025  # 2.5%
CRASH_RATE_MULTIPLE = 2.0
ANR_RATE_FLOOR = 0.015  # 1.5%
ANR_RATE_MULTIPLE = 2.0

# Capture-health thresholds
CAPTURE_MIN_PENDANT_USERS = 20
CAPTURE_THIN_BREACH_MIN_USERS = 5
CAPTURE_MIN_WEDGE_USERS = 3.0
CAPTURE_RATE_MULTIPLE = 2.0
CAPTURE_USERS_PER_DAY_CAP = 50.0

# Override env vars: TRAIN_HEALTH_OVERRIDE overrides all checks;
# TRAIN_CAPTURE_HEALTH_OVERRIDE only overrides capture_health (never Play Vitals/Crashlytics).
UNIFIED_OVERRIDE_ENV = "TRAIN_HEALTH_OVERRIDE"
CAPTURE_OVERRIDE_ENV = capture_health.OVERRIDE_ENV
VITALS_MAX_PAGES = 10
CRASHLYTICS_MIN_SESSIONS = 20
CRASHLYTICS_CRASH_RATE_FLOOR = 0.025  # 2.5%
CRASHLYTICS_CRASH_RATE_MULTIPLE = 2.0

# PostHog Hog functions that apply 2% sampling to mobile health events.
POSTHOG_CANARY_HOG_FUNCTIONS = (
    "01a147fe-0748-0000-6dd2-c23e39cf9a3a",  # Keep-list sampling (Device Session Ended / Recording Started)
    "01a1727c-015e-0000-4cf8-a02a1c045fba",  # Capture Wedge Detected, Local WAL Stuck, Recording Start/Upload Failed
)
POSTHOG_CANARY_INPUT_KEY = "canaryBuilds"
POSTHOG_CANARY_BUILD_WARNING_LIMIT = 6
LOGGER = logging.getLogger(__name__)

ACTION_ORDER = {"proceed": 0, "hold": 1, "halt": 2}
EXIT_CODES = {"proceed": 0, "hold": 2, "halt": 1}

BUILD_RE = re.compile(r"^[1-9][0-9]{0,11}$")


class ReleaseHealthError(Exception):
    pass


@dataclass(frozen=True)
class CheckResult:
    name: str
    action: str  # proceed | hold | halt
    reason: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class HealthVerdict:
    platform: str
    build: str
    stage: str
    action: str  # proceed | hold | halt
    summary: str
    checks: tuple[CheckResult, ...]
    overridden: bool = False
    override_reason: str = ""

    @property
    def should_halt(self) -> bool:
        return self.action == "halt"

    @property
    def should_hold(self) -> bool:
        return self.action in ("hold", "halt")

    def to_dict(self) -> dict[str, Any]:
        return {
            "platform": self.platform,
            "build": self.build,
            "stage": self.stage,
            "action": self.action,
            "summary": self.summary,
            "overridden": self.overridden,
            "override_reason": self.override_reason,
            "checks": [asdict(c) for c in self.checks],
        }


# ----------------------------------------------------------------- GCP OAuth2


def _b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def load_gcp_service_account(env: Mapping[str, str]) -> dict[str, Any] | None:
    """Load service account JSON from GCLOUD_SERVICE_ACCOUNT_CREDENTIALS or GOOGLE_APPLICATION_CREDENTIALS."""
    raw = (env.get("GCLOUD_SERVICE_ACCOUNT_CREDENTIALS") or "").strip()
    if raw:
        if raw.startswith("{"):
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ReleaseHealthError("GCLOUD_SERVICE_ACCOUNT_CREDENTIALS is not valid JSON") from exc
        else:
            path = Path(raw).expanduser()
            if not path.is_file():
                raise ReleaseHealthError(f"GCLOUD_SERVICE_ACCOUNT_CREDENTIALS path not found: {path}")
            data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not data.get("client_email") or not data.get("private_key"):
            raise ReleaseHealthError("GCLOUD_SERVICE_ACCOUNT_CREDENTIALS missing client_email/private_key")
        return data

    gac = (env.get("GOOGLE_APPLICATION_CREDENTIALS") or "").strip()
    if gac:
        path = Path(gac).expanduser()
        if not path.is_file():
            raise ReleaseHealthError(f"GOOGLE_APPLICATION_CREDENTIALS path not found: {path}")
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("client_email") and data.get("private_key"):
            return data
    return None


def mint_gcp_access_token(sa_info: Mapping[str, Any], scopes: Sequence[str], *, timeout: int = 20) -> str:
    """Mint an OAuth2 access token using stdlib + openssl CLI (zero pip dependencies)."""
    now = int(time.time())
    header = _b64u(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode())
    claims = _b64u(
        json.dumps(
            {
                "iss": sa_info["client_email"],
                "scope": " ".join(scopes),
                "aud": "https://oauth2.googleapis.com/token",
                "iat": now,
                "exp": now + 3600,
            },
            separators=(",", ":"),
        ).encode()
    )
    signing_input = f"{header}.{claims}".encode("ascii")
    pem = str(sa_info["private_key"])
    with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False) as key_file:
        key_file.write(pem)
        key_path = key_file.name
    try:
        sig = subprocess.check_output(
            ["openssl", "dgst", "-sha256", "-sign", key_path],
            input=signing_input,
            stderr=subprocess.PIPE,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ReleaseHealthError(f"failed to sign GCP JWT via openssl: {exc}") from exc
    finally:
        try:
            os.unlink(key_path)
        except OSError:
            pass

    assertion = f"{header}.{claims}.{_b64u(sig)}"
    body = urllib.parse.urlencode(
        {"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion}
    ).encode()
    req = urllib.request.Request("https://oauth2.googleapis.com/token", data=body, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode())
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise ReleaseHealthError(f"GCP token exchange failed: {exc}") from exc
    token = payload.get("access_token")
    if not isinstance(token, str) or not token:
        raise ReleaseHealthError("GCP token exchange returned no access_token")
    return token


# -------------------------------------------------------------- Play Vitals


@dataclass(frozen=True)
class VitalsMetrics:
    crash_rate: float | None
    anr_rate: float | None
    distinct_users: int
    granularity: str  # DAILY | HOURLY


@dataclass(frozen=True)
class VitalsErrorIssue:
    issue_type: str
    error_count: int
    distinct_users: int
    location: str
    cause: str


class PlayVitalsClient:
    """Thin HTTP client for Google Play Developer Reporting API."""

    def __init__(self, token: str, *, base_url: str = PLAY_REPORTING_BASE, timeout: int = 25):
        self.token = token
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Authorization": f"Bearer {self.token}"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            raise ReleaseHealthError(f"Play Vitals HTTP {exc.code} on {path}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise ReleaseHealthError(f"Play Vitals request failed on {path}: {exc}") from exc

    def metric_set(self, name: str) -> dict[str, Any]:
        return self._request("GET", f"/{name}")

    def query_metric_set(self, name: str, body: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", f"/{name}:query", body)

    def search_error_issues(self, version_code: str, start_date: date, end_date: date, *, limit: int = 3) -> list[VitalsErrorIssue]:
        params = urllib.parse.urlencode(
            {
                "pageSize": str(limit),
                "interval.startTime.year": str(start_date.year),
                "interval.startTime.month": str(start_date.month),
                "interval.startTime.day": str(start_date.day),
                "interval.endTime.year": str(end_date.year),
                "interval.endTime.month": str(end_date.month),
                "interval.endTime.day": str(end_date.day),
                "filter": f"versionCode = {int(version_code)}",
            }
        )
        payload = self._request("GET", f"/errorIssues:search?{params}")
        issues: list[VitalsErrorIssue] = []
        for row in payload.get("errorIssues") or []:
            if not isinstance(row, dict):
                continue
            issues.append(
                VitalsErrorIssue(
                    issue_type=str(row.get("type") or "UNKNOWN"),
                    error_count=int(row.get("errorReportCount") or 0),
                    distinct_users=int(row.get("distinctUsers") or 0),
                    location=str(row.get("location") or ""),
                    cause=str(row.get("cause") or ""),
                )
            )
        return issues


def _freshness_end(meta: Mapping[str, Any], period: str) -> dict[str, Any] | None:
    freshnesses = ((meta.get("freshnessInfo") or {}).get("freshnesses")) or []
    for item in freshnesses:
        if isinstance(item, dict) and item.get("aggregationPeriod") == period:
            end = item.get("latestEndTime")
            if isinstance(end, dict) and {"year", "month", "day"} <= set(end):
                return end
    return None


def _parse_vitals_rows(rows: Iterable[Mapping[str, Any]], rate_metric: str) -> dict[str, tuple[float, int]]:
    """Aggregate Play Vitals rows into {versionCode: (user_weighted_rate, peak_distinct_users)}."""
    weighted_sum: dict[str, float] = {}
    weight_total: dict[str, float] = {}
    peak_users: dict[str, int] = {}
    for row in rows:
        dims = row.get("dimensions") or []
        vc = None
        for dim in dims:
            if isinstance(dim, dict) and dim.get("dimension") == "versionCode":
                vc = dim.get("stringValue") or dim.get("int64Value")
                break
        if vc is None:
            continue
        vc_str = str(vc)
        metrics = {
            m.get("metric"): float((m.get("decimalValue") or {}).get("value"))
            for m in (row.get("metrics") or [])
            if isinstance(m, dict) and isinstance((m.get("decimalValue") or {}).get("value"), (str, int, float))
        }
        if rate_metric not in metrics or "distinctUsers" not in metrics:
            continue
        users = int(round(metrics["distinctUsers"]))
        if users <= 0:
            continue
        weighted_sum[vc_str] = weighted_sum.get(vc_str, 0.0) + metrics[rate_metric] * users
        weight_total[vc_str] = weight_total.get(vc_str, 0.0) + users
        peak_users[vc_str] = max(peak_users.get(vc_str, 0), users)
    return {
        vc: (weighted_sum[vc] / weight_total[vc], peak_users[vc])
        for vc in weight_total
        if weight_total[vc] > 0
    }


def _query_all_vitals_rows(client: PlayVitalsClient, metric_set: str, body: dict[str, Any]) -> list[dict[str, Any]]:
    """Query Play Vitals following nextPageToken up to VITALS_MAX_PAGES."""
    rows: list[dict[str, Any]] = []
    req_body = dict(body)
    for _ in range(VITALS_MAX_PAGES):
        resp = client.query_metric_set(metric_set, req_body)
        rows.extend(r for r in (resp.get("rows") or []) if isinstance(r, dict))
        token = resp.get("nextPageToken")
        if not token:
            break
        req_body = {**body, "pageToken": token}
    return rows


def fetch_play_vitals_stats(client: PlayVitalsClient) -> tuple[dict[str, VitalsMetrics], dict[str, VitalsMetrics], date]:
    """Fetch DAILY (7d) and HOURLY (24h) Play Vitals per versionCode."""
    crash_meta = client.metric_set("crashRateMetricSet")
    anr_meta = client.metric_set("anrRateMetricSet")

    daily_stats: dict[str, VitalsMetrics] = {}
    hourly_stats: dict[str, VitalsMetrics] = {}
    latest_day = datetime.now(timezone.utc).date()

    # DAILY (trailing 7 days up to each metric set's freshness)
    crash_daily: dict[str, tuple[float, int]] = {}
    anr_daily: dict[str, tuple[float, int]] = {}
    crash_daily_end = _freshness_end(crash_meta, "DAILY")
    if crash_daily_end:
        end_d = date(int(crash_daily_end["year"]), int(crash_daily_end["month"]), int(crash_daily_end["day"]))
        latest_day = end_d
        start_d = end_d - timedelta(days=7)
        rows = _query_all_vitals_rows(
            client,
            "crashRateMetricSet",
            {
                "timelineSpec": {
                    "aggregationPeriod": "DAILY",
                    "startTime": {"year": start_d.year, "month": start_d.month, "day": start_d.day},
                    "endTime": {"year": end_d.year, "month": end_d.month, "day": end_d.day},
                },
                "dimensions": ["versionCode"],
                "metrics": ["userPerceivedCrashRate", "distinctUsers"],
                "pageSize": 250,
            },
        )
        crash_daily = _parse_vitals_rows(rows, "userPerceivedCrashRate")

    anr_daily_end = _freshness_end(anr_meta, "DAILY")
    if anr_daily_end:
        end_d = date(int(anr_daily_end["year"]), int(anr_daily_end["month"]), int(anr_daily_end["day"]))
        start_d = end_d - timedelta(days=7)
        rows = _query_all_vitals_rows(
            client,
            "anrRateMetricSet",
            {
                "timelineSpec": {
                    "aggregationPeriod": "DAILY",
                    "startTime": {"year": start_d.year, "month": start_d.month, "day": start_d.day},
                    "endTime": {"year": end_d.year, "month": end_d.month, "day": end_d.day},
                },
                "dimensions": ["versionCode"],
                "metrics": ["userPerceivedAnrRate", "distinctUsers"],
                "pageSize": 250,
            },
        )
        anr_daily = _parse_vitals_rows(rows, "userPerceivedAnrRate")

    for vc in set(crash_daily) | set(anr_daily):
        c_rate, c_users = crash_daily.get(vc, (None, 0))
        a_rate, a_users = anr_daily.get(vc, (None, 0))
        daily_stats[vc] = VitalsMetrics(c_rate, a_rate, max(c_users, a_users), "DAILY")

    # HOURLY (trailing 24 hours up to freshness — catches bad rollouts within hours)
    crash_hourly: dict[str, tuple[float, int]] = {}
    anr_hourly: dict[str, tuple[float, int]] = {}
    crash_hourly_end = _freshness_end(crash_meta, "HOURLY")
    if crash_hourly_end:
        tz = crash_hourly_end.get("timeZone") or {"id": "UTC"}
        end_dt = datetime(
            int(crash_hourly_end["year"]),
            int(crash_hourly_end["month"]),
            int(crash_hourly_end["day"]),
            int(crash_hourly_end.get("hours", 0)),
            tzinfo=timezone.utc,
        )
        start_dt = end_dt - timedelta(hours=24)
        rows = _query_all_vitals_rows(
            client,
            "crashRateMetricSet",
            {
                "timelineSpec": {
                    "aggregationPeriod": "HOURLY",
                    "startTime": {
                        "year": start_dt.year,
                        "month": start_dt.month,
                        "day": start_dt.day,
                        "hours": start_dt.hour,
                        "timeZone": tz,
                    },
                    "endTime": {
                        "year": end_dt.year,
                        "month": end_dt.month,
                        "day": end_dt.day,
                        "hours": end_dt.hour,
                        "timeZone": tz,
                    },
                },
                "dimensions": ["versionCode"],
                "metrics": ["userPerceivedCrashRate", "distinctUsers"],
                "pageSize": 250,
            },
        )
        crash_hourly = _parse_vitals_rows(rows, "userPerceivedCrashRate")

    anr_hourly_end = _freshness_end(anr_meta, "HOURLY")
    if anr_hourly_end:
        tz = anr_hourly_end.get("timeZone") or {"id": "UTC"}
        end_dt = datetime(
            int(anr_hourly_end["year"]),
            int(anr_hourly_end["month"]),
            int(anr_hourly_end["day"]),
            int(anr_hourly_end.get("hours", 0)),
            tzinfo=timezone.utc,
        )
        start_dt = end_dt - timedelta(hours=24)
        rows = _query_all_vitals_rows(
            client,
            "anrRateMetricSet",
            {
                "timelineSpec": {
                    "aggregationPeriod": "HOURLY",
                    "startTime": {
                        "year": start_dt.year,
                        "month": start_dt.month,
                        "day": start_dt.day,
                        "hours": start_dt.hour,
                        "timeZone": tz,
                    },
                    "endTime": {
                        "year": end_dt.year,
                        "month": end_dt.month,
                        "day": end_dt.day,
                        "hours": end_dt.hour,
                        "timeZone": tz,
                    },
                },
                "dimensions": ["versionCode"],
                "metrics": ["userPerceivedAnrRate", "distinctUsers"],
                "pageSize": 250,
            },
        )
        anr_hourly = _parse_vitals_rows(rows, "userPerceivedAnrRate")

    for vc in set(crash_hourly) | set(anr_hourly):
        c_rate, c_users = crash_hourly.get(vc, (None, 0))
        a_rate, a_users = anr_hourly.get(vc, (None, 0))
        hourly_stats[vc] = VitalsMetrics(c_rate, a_rate, max(c_users, a_users), "HOURLY")

    return daily_stats, hourly_stats, latest_day


def _pick_vitals_baseline(
    daily_stats: Mapping[str, VitalsMetrics], build: str, explicit_baseline: str | None
) -> tuple[str | None, VitalsMetrics | None]:
    if explicit_baseline:
        row = daily_stats.get(str(explicit_baseline))
        return (str(explicit_baseline), row) if row is not None else (None, None)
    target_num = int(build)
    candidates = [
        (vc, row)
        for vc, row in daily_stats.items()
        if vc.isdigit() and int(vc) < target_num and row.distinct_users >= VITALS_BASELINE_MIN_USERS
    ]
    if not candidates:
        return None, None
    return max(candidates, key=lambda item: (item[1].distinct_users, int(item[0])))


def judge_play_vitals(
    daily_stats: Mapping[str, VitalsMetrics],
    hourly_stats: Mapping[str, VitalsMetrics],
    build: str,
    *,
    stage: str,
    baseline_build: str | None = None,
    issues_fetcher: Callable[[str], list[VitalsErrorIssue]] | None = None,
) -> CheckResult:
    """Pure judge for Android Play Vitals crash + ANR rates.

    Evaluates BOTH eligible windows (DAILY and HOURLY with >= VITALS_MIN_USERS)
    and halts if EITHER confirms a crash or ANR breach, so a recent hourly
    spike cannot be masked by a calm 7-day daily average.
    """
    build = str(build)
    daily_row = daily_stats.get(build)
    hourly_row = hourly_stats.get(build)
    eligible = [r for r in (daily_row, hourly_row) if r is not None and r.distinct_users >= VITALS_MIN_USERS]
    base_vc, base_row = _pick_vitals_baseline(daily_stats, build, baseline_build)

    if not eligible:
        # Inspect EVERY thin window: a calm DAILY row (data through yesterday)
        # must not mask a breaching HOURLY row from today.
        observed = [r for r in (daily_row, hourly_row) if r is not None]
        breaching = [
            r for r in observed
            if (r.crash_rate is not None and r.crash_rate > CRASH_RATE_FLOOR)
            or (r.anr_rate is not None and r.anr_rate > ANR_RATE_FLOOR)
        ]
        fallback = breaching[0] if breaching else (observed[0] if observed else None)
        users = max((r.distinct_users for r in observed), default=0)
        obs_crash = fallback.crash_rate if fallback is not None else None
        obs_anr = fallback.anr_rate if fallback is not None else None
        obs_note = "".join(
            f" ({r.granularity} observed crash={100 * r.crash_rate:.1f}%"
            + (f", ANR={100 * r.anr_rate:.1f}%" if r.anr_rate is not None else "")
            + f", {r.distinct_users} users)"
            for r in observed
            if r.crash_rate is not None
        )
        # Never admit a thin build whose observed crash/ANR rate already breaches the floor (F10).
        if breaching:
            if stage == "admit":
                return CheckResult(
                    name="play_vitals",
                    action="halt",
                    reason=(
                        f"Android {build} Play Vitals thin-sample BREACH ({users} users){obs_note}; "
                        f"refusing admission above crash/ANR floor"
                    ),
                    details={"build": build, "distinct_users": users, "crash_rate": obs_crash, "anr_rate": obs_anr, "stage": stage},
                )
        if stage == "admit":
            return CheckResult(
                name="play_vitals",
                action="proceed",
                reason=f"Android {build} Play Vitals thin sample ({users} users < {VITALS_MIN_USERS}){obs_note}; admitted for initial rollout",
                details={"build": build, "distinct_users": users, "baseline_build": base_vc, "stage": stage},
            )
        return CheckResult(
            name="play_vitals",
            action="hold",
            reason=f"Android {build} Play Vitals thin sample ({users} users < {VITALS_MIN_USERS}){obs_note}; holding hop until Play Vitals has >= {VITALS_MIN_USERS} users",
            details={"build": build, "distinct_users": users, "baseline_build": base_vc, "stage": stage,
                     "thin_only": not breaching},
        )

    crash_limit = max((base_row.crash_rate or 0.0) * CRASH_RATE_MULTIPLE, CRASH_RATE_FLOOR) if base_row else CRASH_RATE_FLOOR
    anr_limit = max((base_row.anr_rate or 0.0) * ANR_RATE_MULTIPLE, ANR_RATE_FLOOR) if base_row else ANR_RATE_FLOOR

    chosen = eligible[0]
    breaches: list[str] = []
    for candidate_row in eligible:
        row_breaches: list[str] = []
        if candidate_row.crash_rate is not None and candidate_row.crash_rate > crash_limit:
            row_breaches.append(
                f"{candidate_row.granularity} crash {100 * candidate_row.crash_rate:.2f}% > limit {100 * crash_limit:.2f}%"
            )
        if candidate_row.anr_rate is not None and candidate_row.anr_rate > anr_limit:
            row_breaches.append(
                f"{candidate_row.granularity} ANR {100 * candidate_row.anr_rate:.2f}% > limit {100 * anr_limit:.2f}%"
            )
        if row_breaches:
            if not breaches:
                chosen = candidate_row
            breaches.extend(row_breaches)

    base_text = (
        f"vs baseline {base_vc} (crash {100 * (base_row.crash_rate or 0.0):.2f}%, ANR {100 * (base_row.anr_rate or 0.0):.2f}%)"
        if base_row and base_vc
        else "vs absolute floors"
    )
    summary = (
        f"Android {build} Play Vitals ({chosen.granularity}, ~{chosen.distinct_users} users): "
        f"crash={f'{100 * chosen.crash_rate:.2f}%' if chosen.crash_rate is not None else 'n/a'}, "
        f"ANR={f'{100 * chosen.anr_rate:.2f}%' if chosen.anr_rate is not None else 'n/a'} {base_text}"
    )

    details: dict[str, Any] = {
        "build": build,
        "granularity": chosen.granularity,
        "distinct_users": chosen.distinct_users,
        "crash_rate": chosen.crash_rate,
        "anr_rate": chosen.anr_rate,
        "crash_limit": crash_limit,
        "anr_limit": anr_limit,
        "baseline_build": base_vc,
        "baseline_crash_rate": base_row.crash_rate if base_row else None,
        "baseline_anr_rate": base_row.anr_rate if base_row else None,
    }

    if breaches:
        top_issues: list[dict[str, Any]] = []
        if issues_fetcher is not None:
            try:
                for iss in issues_fetcher(build):
                    top_issues.append(asdict(iss))
            except Exception:  # noqa: BLE001 - best-effort enrichment on an already-confirmed breach
                pass
        if top_issues:
            details["top_issues"] = top_issues
            sigs = ", ".join(
                f"{i['issue_type']}:{i['location']}({i['distinct_users']}u) {i['cause'][:60]}" for i in top_issues[:2]
            )
            summary += f" — BREACH ({'; '.join(breaches)}); top issues: {sigs}"
        else:
            summary += f" — BREACH ({'; '.join(breaches)})"
        return CheckResult(name="play_vitals", action="halt", reason=summary, details=details)

    # A calm eligible window (e.g. DAILY, data through yesterday) must not mask
    # a thin window (e.g. today's HOURLY, < VITALS_MIN_USERS) that already
    # breaches the absolute floors: refuse admission, hold a hop.
    thin_breaches = [
        r for r in (daily_row, hourly_row)
        if r is not None and r not in eligible
        and ((r.crash_rate is not None and r.crash_rate > CRASH_RATE_FLOOR)
             or (r.anr_rate is not None and r.anr_rate > ANR_RATE_FLOOR))
    ]
    if thin_breaches:
        thin = thin_breaches[0]
        over = []
        if thin.crash_rate is not None and thin.crash_rate > CRASH_RATE_FLOOR:
            over.append(f"crash {100 * thin.crash_rate:.1f}% > floor {100 * CRASH_RATE_FLOOR:.1f}%")
        if thin.anr_rate is not None and thin.anr_rate > ANR_RATE_FLOOR:
            over.append(f"ANR {100 * thin.anr_rate:.1f}% > floor {100 * ANR_RATE_FLOOR:.1f}%")
        note = f"{thin.granularity} thin window ({thin.distinct_users} users): {', '.join(over)}"
        details["thin_breach"] = {"granularity": thin.granularity, "distinct_users": thin.distinct_users,
                                  "crash_rate": thin.crash_rate, "anr_rate": thin.anr_rate}
        if stage == "admit":
            return CheckResult(name="play_vitals", action="halt",
                               reason=f"{summary} — thin-sample BREACH ({note}); refusing admission", details=details)
        return CheckResult(name="play_vitals", action="hold",
                           reason=f"{summary} — {note}; holding hop until it clears or reaches {VITALS_MIN_USERS} users",
                           details=details)

    return CheckResult(name="play_vitals", action="proceed", reason=f"{summary} — OK", details=details)


def check_play_vitals(
    build: str,
    *,
    stage: str,
    baseline_build: str | None = None,
    env: Mapping[str, str] | None = None,
    client: PlayVitalsClient | None = None,
) -> CheckResult:
    env = os.environ if env is None else env
    try:
        if client is None:
            sa = load_gcp_service_account(env)
            if sa is None:
                return CheckResult(
                    name="play_vitals",
                    action="hold",
                    reason="Play Vitals unavailable: no GCLOUD_SERVICE_ACCOUNT_CREDENTIALS or GOOGLE_APPLICATION_CREDENTIALS configured",
                )
            token = mint_gcp_access_token(sa, [PLAY_REPORTING_SCOPE])
            client = PlayVitalsClient(token)
        daily_stats, hourly_stats, latest_day = fetch_play_vitals_stats(client)
        return judge_play_vitals(
            daily_stats,
            hourly_stats,
            build,
            stage=stage,
            baseline_build=baseline_build,
            issues_fetcher=lambda vc: client.search_error_issues(vc, latest_day - timedelta(days=3), latest_day + timedelta(days=1)),
        )
    except Exception as exc:  # noqa: BLE001 - fail closed as HOLD, never crash or false-halt
        return CheckResult(
            name="play_vitals",
            action="hold",
            reason=f"Play Vitals read error ({exc}); holding without halting live rollout",
        )


# --------------------------------------------------- iOS Crashlytics BQ Hook


def check_crashlytics_bq(
    platform: str,
    build: str,
    *,
    stage: str = "hop",
    baseline_build: str | None = None,
    env: Mapping[str, str] | None = None,
    bq_query: Callable[[str, str], list[dict[str, Any]]] | None = None,
) -> CheckResult:
    """iOS Crashlytics BigQuery reader (ready-to-enable).

    Stays non-blocking (`enabled=False`) while `CRASHLYTICS_BQ_PROJECT` is unset.
    Once `CRASHLYTICS_BQ_PROJECT` is configured, queries exported Crashlytics
    sessions & fatal crashes by build_number:
    - halts on crash-rate breach (> max(2x baseline, 2.5%) with >= 20 sessions),
    - holds on query errors, but a thin sample alone never holds a hop,
    - compares hops with the nearest sampled older build.
    """
    env = os.environ if env is None else env
    project = (env.get("CRASHLYTICS_BQ_PROJECT") or "").strip()
    if not project:
        return CheckResult(
            name="crashlytics_bq",
            action="proceed",
            reason=f"{platform} {build} Crashlytics BigQuery export not configured yet (set CRASHLYTICS_BQ_PROJECT once linked)",
            details={"enabled": False},
        )
    table = (env.get("CRASHLYTICS_BQ_TABLE") or "firebase_crashlytics.com_friend_app_with_wearable_ios12_IOS").strip()
    sessions_table = (
        env.get("CRASHLYTICS_BQ_SESSIONS_TABLE") or "firebase_sessions.com_friend_app_with_wearable_ios12_IOS"
    ).strip()
    for tbl in (table, sessions_table):
        if not re.fullmatch(r"[A-Za-z0-9_]+\.[A-Za-z0-9_]+", tbl):
            return CheckResult(
                name="crashlytics_bq",
                action="hold",
                reason=f"Crashlytics BigQuery invalid table identifier {tbl!r}; holding",
                details={"enabled": True, "project": project},
            )

    def _default_bq_query(proj: str, sql: str) -> list[dict[str, Any]]:
        sa = load_gcp_service_account(env)
        if sa is None:
            raise ReleaseHealthError("no GCP service account credentials found for Crashlytics BigQuery")
        token = mint_gcp_access_token(sa, [BQ_READONLY_SCOPE])
        url = f"https://bigquery.googleapis.com/bigquery/v2/projects/{urllib.parse.quote(proj)}/queries"
        req = urllib.request.Request(
            url,
            data=json.dumps({"query": sql, "useLegacySql": False, "timeoutMs": 20000}).encode(),
            method="POST",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                payload = json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:250]
            raise ReleaseHealthError(f"BigQuery HTTP {exc.code}: {detail}") from exc
        if not payload.get("jobComplete"):
            raise ReleaseHealthError("BigQuery Crashlytics query did not finish within timeout")
        fields = [f["name"] for f in ((payload.get("schema") or {}).get("fields") or [])]
        out: list[dict[str, Any]] = []
        for row in payload.get("rows") or []:
            vals = [cell.get("v") for cell in (row.get("f") or [])]
            out.append(dict(zip(fields, vals)))
        return out

    # Join firebase_sessions (all active installations denominator, documented schema:
    # application.build_version + instance_id) LEFT JOIN firebase_crashlytics
    # (fatal crashes: application.build_version + installation_uuid).
    sql = (
        f"WITH sessions AS ("
        f"  SELECT application.build_version AS build_version, COUNT(DISTINCT instance_id) AS total_installs "
        f"  FROM `{project}.{sessions_table}` "
        f"  WHERE event_timestamp >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 7 DAY) "
        f"  GROUP BY build_version"
        f"), crashes AS ("
        f"  SELECT application.build_version AS build_version, COUNT(DISTINCT installation_uuid) AS crashed_installs "
        f"  FROM `{project}.{table}` "
        f"  WHERE is_fatal = TRUE AND event_timestamp >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 7 DAY) "
        f"  GROUP BY build_version"
        f") "
        f"SELECT s.build_version, s.total_installs, COALESCE(c.crashed_installs, 0) AS crashed_installs "
        f"FROM sessions s LEFT JOIN crashes c ON s.build_version = c.build_version"
    )
    try:
        rows = (bq_query or _default_bq_query)(project, sql)
    except Exception as exc:  # noqa: BLE001
        return CheckResult(
            name="crashlytics_bq",
            action="hold",
            reason=f"Crashlytics BigQuery metrics unavailable ({exc}); holding",
            details={"enabled": True, "project": project},
        )

    by_build: dict[str, tuple[int, int]] = {}
    for row in rows:
        bv = str(row.get("build_version") or "").strip()
        if not bv:
            continue
        total = int(row.get("total_installs") or 0)
        crashed = int(row.get("crashed_installs") or 0)
        by_build[bv] = (crashed, total)

    cand = by_build.get(str(build))
    if cand is None or cand[1] < CRASHLYTICS_MIN_SESSIONS:
        seen = cand[1] if cand else 0
        if stage == "hop":
            return CheckResult("crashlytics_bq", "proceed", f"iOS {build}: thin sample ({seen} installs), no confirmed regression")
        # Admission still requires usable metrics when configured.
        return CheckResult(
            name="crashlytics_bq",
            action="hold",
            reason=f"iOS {build} Crashlytics BQ thin sample ({seen} installs < {CRASHLYTICS_MIN_SESSIONS}); holding until session metrics populate",
            details={"enabled": True, "project": project, "total_installs": seen, "stage": stage},
        )

    cand_crashed, cand_total = cand
    cand_rate = cand_crashed / cand_total
    base_b: str | None = None
    base_rate: float | None = None
    if baseline_build and str(baseline_build) in by_build and by_build[str(baseline_build)][1] >= CRASHLYTICS_MIN_SESSIONS:
        base_b = str(baseline_build)
        bc, bt = by_build[base_b]
        base_rate = bc / bt
    else:
        older = [
            (bv, c / t, t)
            for bv, (c, t) in by_build.items()
            if bv.isdigit() and int(bv) < int(build) and t >= CRASHLYTICS_MIN_SESSIONS
        ]
        if older:
            base_b, base_rate, _ = max(older, key=lambda item: int(item[0]))

    limit = max((base_rate or 0.0) * CRASHLYTICS_CRASH_RATE_MULTIPLE, CRASHLYTICS_CRASH_RATE_FLOOR)
    details = {
        "enabled": True,
        "project": project,
        "build": str(build),
        "crashed_installs": cand_crashed,
        "total_installs": cand_total,
        "crash_rate": cand_rate,
        "baseline_build": base_b,
        "baseline_crash_rate": base_rate,
        "limit": limit,
    }
    if stage == "hop" and base_rate is None:
        return CheckResult("crashlytics_bq", "proceed", f"iOS {build}: no sampled previous build for comparison", details)
    if cand_rate > limit:
        return CheckResult(
            name="crashlytics_bq",
            action="halt",
            reason=f"iOS {build} Crashlytics BQ BREACH: crash={100 * cand_rate:.2f}% ({cand_crashed}/{cand_total}) > limit {100 * limit:.2f}% (baseline {base_b})",
            details=details,
        )
    return CheckResult(
        name="crashlytics_bq",
        action="proceed",
        reason=f"iOS {build} Crashlytics BQ OK: crash={100 * cand_rate:.2f}% ({cand_crashed}/{cand_total}) <= limit {100 * limit:.2f}%",
        details=details,
    )


# ----------------------------------------------------------- Capture Health


def judge_capture_health(
    stats: capture_health.Stats,
    os_name: str,
    build: str,
    *,
    stage: str,
    hours: int = capture_health.WINDOW_HOURS,
) -> CheckResult:
    """Unified capture-health judge with thin-sample admission and halt-vs-hold split."""
    build = str(build)
    row = stats.get((os_name, build))
    observed = row.raw_pendant_users if row is not None else 0
    weighted_pendant = row.pendant_users if row is not None else 0.0
    weighted_wedge = row.wedge_users if row is not None else 0.0
    observed_wedge = row.raw_wedge_users if row is not None else 0
    sampled_events = row.sampled_events if row is not None else 0
    details = {
        "build": build,
        "stage": stage,
        "observed_pendant_users": observed,
        "observed_wedge_users": observed_wedge,
        "sampled_events": sampled_events,
    }
    if stage in ("hop", "admit") and sampled_events:
        warning = (
            f"CANARY_SAMPLING_DRIFT {os_name} build {build} ({stage}): "
            f"{sampled_events} health events with omi_sample_pct < 100 in the last {hours}h"
        )
        LOGGER.warning("%s", warning)
        details["warning"] = warning

    if row is None or weighted_pendant <= 0:
        if observed_wedge >= int(CAPTURE_MIN_WEDGE_USERS):
            return CheckResult(
                name="capture_health",
                action="hold",
                reason=(
                    f"{os_name} {build}: {observed_wedge} observed capture-wedge users with 0 ended pendant "
                    f"sessions in last {hours}h; holding until denominator is available"
                ),
                details=details,
            )
        if stage == "admit":
            return CheckResult(
                name="capture_health",
                action="proceed",
                reason=f"{os_name} {build}: 0 pendant users in last {hours}h (thin-sample admitted for initial rollout)",
                details=details,
            )
        return CheckResult(
            name="capture_health",
            action="hold",
            reason=f"{os_name} {build}: no pendant sessions in last {hours}h; waiting before expanding rollout",
            details=details,
        )

    rate = row.rate or 0.0
    per_day = weighted_wedge * 24.0 / hours
    prev_build, prev = capture_health.previous_build(stats, os_name, build)
    prev_rate = (prev.rate or 0.0) if prev is not None else None

    parts = [
        f"{os_name} {build} ({row.version}): {per_day:.0f} wedge users/day, "
        f"rate {100 * rate:.1f}% (obs {observed_wedge}/{observed} pendant users, weighted {weighted_wedge:.1f}/{weighted_pendant:.0f})"
    ]
    if prev_build is not None and prev_rate is not None:
        parts.append(f"baseline {prev_build} rate {100 * prev_rate:.1f}%")

    breach_reasons: list[str] = []
    # Require >=3 raw observed wedge users AND >=5 observed pendant users so a single
    # 2%-sampled user (weighted = 50) cannot false-trigger the 50/day cap, and do not
    # auto-halt on the absolute cap when the candidate is actively better than baseline.
    enough_for_cap = observed >= CAPTURE_THIN_BREACH_MIN_USERS and observed_wedge >= int(CAPTURE_MIN_WEDGE_USERS)
    worse_than_baseline = prev_rate is None or rate > prev_rate
    if per_day > CAPTURE_USERS_PER_DAY_CAP and enough_for_cap and worse_than_baseline:
        breach_reasons.append(f"over {CAPTURE_USERS_PER_DAY_CAP:.0f}/day cap")

    enough_for_ratio = (
        prev is not None
        and prev_rate is not None
        and observed >= CAPTURE_MIN_PENDANT_USERS
        and observed_wedge >= int(CAPTURE_MIN_WEDGE_USERS)
    )
    if enough_for_ratio and prev_rate is not None and rate > CAPTURE_RATE_MULTIPLE * prev_rate:
        breach_reasons.append(f"more than {CAPTURE_RATE_MULTIPLE:.0f}x baseline {prev_build}")

    details.update({
        "version": row.version,
        "weighted_pendant_users": weighted_pendant,
        "weighted_wedge_users": weighted_wedge,
        "rate": rate,
        "per_day": per_day,
        "baseline_build": prev_build,
        "baseline_rate": prev_rate,
    })

    if breach_reasons:
        parts.append("BREACH: " + ", ".join(breach_reasons))
        return CheckResult(name="capture_health", action="halt", reason="; ".join(parts), details=details)

    if observed < CAPTURE_MIN_PENDANT_USERS:
        if stage == "hop":
            parts.append(
                f"thin sample (obs {observed} < {CAPTURE_MIN_PENDANT_USERS}); holding hop until sample meets floor"
            )
            return CheckResult(name="capture_health", action="hold", reason="; ".join(parts), details=details)
        parts.append(f"thin sample (obs {observed} < {CAPTURE_MIN_PENDANT_USERS}); no regression observed")
    return CheckResult(name="capture_health", action="proceed", reason="; ".join(parts), details=details)


def check_capture_health(
    platform: str,
    build: str,
    *,
    stage: str,
    env: Mapping[str, str] | None = None,
    runner: capture_health.QueryRunner | None = None,
) -> CheckResult:
    env = os.environ if env is None else env
    os_name = capture_health.PLATFORM_OS.get(platform.lower())
    if os_name is None:
        return CheckResult(name="capture_health", action="hold", reason=f"unknown platform {platform!r}")
    try:
        if runner is None:
            key = (env.get(capture_health.KEY_ENV) or "").strip()
            if not key:
                # If PostHog key isn't wired into this workflow yet:
                # - Android still has Play Vitals; hold on hop unless overridden, admit only if Play Vitals passed?
                # Fail closed as `hold` so missing config is never silently invisible.
                return CheckResult(
                    name="capture_health",
                    action="hold",
                    reason=f"{capture_health.KEY_ENV} is not configured; capture health unreadable",
                )
            runner = capture_health.posthog_runner(
                key,
                host=(env.get("POSTHOG_HOST") or "").strip() or capture_health.DEFAULT_HOST,
                project_id=(env.get("POSTHOG_PROJECT_ID") or "").strip() or capture_health.DEFAULT_PROJECT_ID,
            )
        stats = capture_health.build_stats(runner)
        return judge_capture_health(stats, os_name, build, stage=stage)
    except Exception as exc:  # noqa: BLE001
        return CheckResult(
            name="capture_health",
            action="hold",
            reason=f"capture health unreadable ({exc}); holding without halting live rollout",
        )


# -------------------------------------------- PostHog Canary Build Exemption


def sync_posthog_canary_builds(
    active_builds: Iterable[str],
    *,
    platform: str | None = None,
    preserve_existing: bool = False,
    read_only: bool = False,
    env: Mapping[str, str] | None = None,
    http_request: Callable[..., dict[str, Any]] | None = None,
) -> tuple[bool, str]:
    """Idempotently sync `canaryBuilds` on PostHog's 3 sampling Hog functions.

    Beta and <100% rollout builds get 100% unsampled telemetry on the critical
    mobile health events; once a build reaches 100% prod it is removed and
    immediately reverts to 2% sampling.

    When `platform` ("ios" or "android") is supplied, entries are stored as
    `ios:<build>` / `android:<build>` and only that platform's entries are
    replaced, so iOS and Android trains never overwrite each other.
    """
    env = os.environ if env is None else env
    plat_norm = platform.lower().strip() if platform else None
    cleaned = sorted({str(b).strip() for b in active_builds if BUILD_RE.fullmatch(str(b).strip())})
    key = (env.get(capture_health.KEY_ENV) or "").strip()
    if not key and http_request is None:
        return False, "skipped (POSTHOG_PERSONAL_API_KEY not set)"

    host = ((env.get("POSTHOG_HOST") or "").strip() or capture_health.DEFAULT_HOST).rstrip("/")
    project = (env.get("POSTHOG_PROJECT_ID") or "").strip() or capture_health.DEFAULT_PROJECT_ID

    def _default_req(method: str, url: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode()
            return json.loads(raw) if raw else {}

    def _merge_csv(current_csv: str) -> str:
        prefix = f"{plat_norm}:" if plat_norm else ""
        preserved = [
            item.strip()
            for item in current_csv.split(",")
            if item.strip() and (preserve_existing or not item.strip().lower().startswith(prefix))
        ]
        replacement = [f"{prefix}{b}" for b in cleaned]
        return ",".join(sorted(set(preserved + replacement)))

    call = http_request or _default_req
    updated = 0
    required = {f"{plat_norm}:{b}" if plat_norm else b for b in cleaned}

    def read_inputs(url: str) -> tuple[dict[str, Any], str]:
        fn = call("GET", url)
        schema_keys = {item.get("key") for item in (fn.get("inputs_schema") or []) if isinstance(item, dict)}
        if POSTHOG_CANARY_INPUT_KEY not in schema_keys:
            raise ReleaseHealthError("canaryBuilds input missing from schema")
        live_inputs = fn.get("inputs") or {}
        value = (live_inputs.get(POSTHOG_CANARY_INPUT_KEY) or {}).get("value")
        if value is not None and not isinstance(value, str):
            raise ReleaseHealthError("invalid canaryBuilds value")
        return live_inputs, (value or "").strip()

    urls = [f"{host}/api/projects/{project}/hog_functions/{fid}/" for fid in POSTHOG_CANARY_HOG_FUNCTIONS]
    try:
        if not read_only:
            for url in urls:
                live_inputs, current_csv = read_inputs(url)
                desired_csv = _merge_csv(current_csv)
                if current_csv == desired_csv:
                    continue
                new_inputs = {k: dict(v) for k, v in live_inputs.items() if isinstance(v, dict)}
                prev = new_inputs.get(POSTHOG_CANARY_INPUT_KEY) or {}
                kept = {k: v for k, v in prev.items() if k not in ("value", "bytecode", "bytecode_contract")}
                new_inputs[POSTHOG_CANARY_INPUT_KEY] = dict(kept, value=desired_csv)
                call("PATCH", url, {"inputs": new_inputs})
                updated += 1
        would_add: set[str] = set()
        platform_counts = dict.fromkeys(capture_health.PLATFORM_OS, 0)
        for url in urls:
            _, current_csv = read_inputs(url)
            entries = {item.strip() for item in current_csv.split(",") if item.strip()}
            merged_entries = set(filter(None, _merge_csv(current_csv).split(",")))
            resulting_entries = merged_entries if read_only else entries
            for os_key in platform_counts:
                # An unprefixed build exempts both platforms in Hog.
                builds = {entry.lower().removeprefix(f"{os_key}:") for entry in resulting_entries}
                count = sum(bool(BUILD_RE.fullmatch(build)) for build in builds)
                platform_counts[os_key] = max(platform_counts[os_key], count)
            if read_only:
                # A dry run cannot PATCH, so a not-yet-exempted candidate is a
                # planned add, not a failure; the live run still verifies it.
                would_add |= required - entries
                continue
            if not required <= entries or entries != merged_entries:
                raise ReleaseHealthError("canaryBuilds readback differs from the required configuration")
    except Exception as exc:  # noqa: BLE001
        return False, f"failed syncing/verifying {url}: {exc}"
    for os_key, count in platform_counts.items():
        if count > POSTHOG_CANARY_BUILD_WARNING_LIMIT:
            LOGGER.warning(
                "CANARY_PRUNE_DRIFT %s canaryBuilds %s %d entries in one sampler (expected at most %d)",
                os_key,
                "would retain" if read_only else "retains",
                count,
                POSTHOG_CANARY_BUILD_WARNING_LIMIT,
            )
    if read_only:
        planned = f"; dry run would add {','.join(sorted(would_add))}" if would_add else ""
        return True, f"read canaryBuilds on all {len(urls)} functions (read-only){planned}"
    return True, f"verified canaryBuilds on all {len(urls)} functions (updated={updated})"


# ----------------------------------------------------------- Top-Level Gate


def evaluate_build(
    platform: str,
    build: str | None,
    *,
    stage: str = "hop",
    baseline_build: str | None = None,
    env: Mapping[str, str] | None = None,
    vitals_client: PlayVitalsClient | None = None,
    posthog_runner: capture_health.QueryRunner | None = None,
    bq_query: Callable[[str, str], list[dict[str, Any]]] | None = None,
) -> HealthVerdict:
    """Evaluate a single mobile build and return a deterministic HealthVerdict."""
    env = os.environ if env is None else env
    platform_norm = platform.lower().strip()
    if platform_norm not in ("android", "ios"):
        return HealthVerdict(platform_norm, str(build or ""), stage, "hold", f"unknown platform {platform!r}", ())
    if not build or not BUILD_RE.fullmatch(str(build).strip()):
        return HealthVerdict(platform_norm, str(build or ""), stage, "hold", f"invalid build number {build!r}", ())
    build_str = str(build).strip()
    if stage not in ("admit", "hop"):
        return HealthVerdict(platform_norm, build_str, stage, "hold", f"unknown stage {stage!r}", ())

    checks: list[CheckResult] = []
    if platform_norm == "android":
        checks.append(check_play_vitals(build_str, stage=stage, baseline_build=baseline_build, env=env, client=vitals_client))
    else:
        checks.append(
            check_crashlytics_bq(platform_norm, build_str, stage=stage, baseline_build=baseline_build, env=env, bq_query=bq_query)
        )

    cap_result = check_capture_health(platform_norm, build_str, stage=stage, env=env, runner=posthog_runner)
    capture_override = (env.get(CAPTURE_OVERRIDE_ENV) or "").strip()
    capture_overridden = False
    if cap_result.action != "proceed" and capture_override:
        capture_overridden = True
        cap_result = CheckResult(
            name=cap_result.name,
            action="proceed",
            reason=f"OVERRIDDEN ({CAPTURE_OVERRIDE_ENV}={capture_override!r}): {cap_result.reason}",
            details={**cap_result.details, "overridden": True},
        )
    checks.append(cap_result)

    # Preserve capture telemetry for operators. Only crash/ANR checks
    # govern exposure after admission.
    store_result = checks[0]
    worst = store_result.action if stage == "hop" else max((c.action for c in checks), key=lambda a: ACTION_ORDER[a])
    summary = " | ".join(f"[{c.name}:{c.action}] {c.reason}" for c in checks)
    unified_override = (env.get(UNIFIED_OVERRIDE_ENV) or "").strip()
    if worst != "proceed" and unified_override:
        override_tag = f"{UNIFIED_OVERRIDE_ENV}={unified_override!r}"
        return HealthVerdict(
            platform=platform_norm,
            build=build_str,
            stage=stage,
            action="proceed",
            summary=f"OVERRIDDEN ({override_tag}): {summary}",
            checks=tuple(checks),
            overridden=True,
            override_reason=override_tag,
        )
    return HealthVerdict(
        platform=platform_norm,
        build=build_str,
        stage=stage,
        action=worst,
        summary=summary,
        checks=tuple(checks),
        overridden=capture_overridden,
        override_reason=f"{CAPTURE_OVERRIDE_ENV}={capture_override!r}" if capture_overridden else "",
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--platform", required=True, choices=("android", "ios"))
    parser.add_argument("--build", required=True, help="Exact store build number (Android versionCode or iOS CFBundleVersion)")
    parser.add_argument("--stage", default="hop", choices=("admit", "hop"))
    parser.add_argument("--baseline-build", default=None, help="Optional explicit baseline build number")
    parser.add_argument("--json", action="store_true", help="Emit JSON verdict")
    args = parser.parse_args(argv)

    verdict = evaluate_build(args.platform, args.build, stage=args.stage, baseline_build=args.baseline_build)
    if args.json:
        print(json.dumps(verdict.to_dict(), indent=2, sort_keys=True))
    else:
        print(f"VERDICT={verdict.action.upper()} {verdict.summary}")
    return EXIT_CODES[verdict.action]


if __name__ == "__main__":
    raise SystemExit(main())
