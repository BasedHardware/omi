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
     top Play Vitals errorIssues signatures. Independently check all recent
     issues for the candidate and veto native crashes even on a thin sample.
   - Require Firebase Android fatal and ANR reads, including NDK signals.
   - Thin-sample admission (`stage="admit"`): allows initial production admission when
     Play Vitals has <20 users yet (upstream CI smoke in `mobile-app-checks.yml`
     gates the build before upload). For hops with quiet, thin Vitals, require
     fresh Firebase data from at least 20 clean installs of the exact build.
   - Any thin window (<20 users) whose observed crash/ANR rate is already above
     the absolute floor halts admission and holds hops, even when another
     window is eligible and calm.
2. iOS Crashlytics BigQuery:
   - Read realtime sessions and fatal crashes for the exact build.
   - Hold on missing configuration, missing data, stale exports or query errors.
3. Capture & recording health (PostHog, shared with `mobile_capture_health.py`):
   - Reweights BOTH `Capture Wedge Detected` AND `Device Session Ended` by `100 / omi_sample_pct`
     for rate comparisons while enforcing all sample-size floors on raw observed user counts.
   - Confirmed capture loss stops admission and expansion. A thin sample alone
     does not stop a hop. PostHog errors hold until the train's shared deadline.

Overrides:
- Android store and Crashlytics failures cannot be overridden.
- `TRAIN_CAPTURE_HEALTH_OVERRIDE` applies to capture admission only.
- Neither override bypasses a hop capture breach or its unreadable-data wait.

Verdict actions:
- `proceed`: healthy (or admitted under the thin-sample rule).
- `hold`:    required store metrics unreadable, Play sample waiting, or admission
             telemetry unavailable. Only explicitly bounded hop holds expire.
- `halt`:    confirmed regression breach; block admission and auto-halt/pause live rollout.

Also provides `sync_posthog_canary_builds()` to keep the `canaryBuilds` exemption
on PostHog's keep-list Hog function synchronized with the builds under rollout,
capped at POSTHOG_CANARY_BUILD_HARD_CAP per platform.
"""

from __future__ import annotations

import argparse
import base64
import json
import logging
import math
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

# Overrides never bypass Android store or Crashlytics checks.
# TRAIN_CAPTURE_HEALTH_OVERRIDE only overrides capture_health (never Play Vitals/Crashlytics).
UNIFIED_OVERRIDE_ENV = "TRAIN_HEALTH_OVERRIDE"
CAPTURE_OVERRIDE_ENV = capture_health.OVERRIDE_ENV
VITALS_MAX_PAGES = 10
SHERPA_DECODE_ISSUE = "94919e2bb34fa4c41345e3a2f0120cd3"
CRASHLYTICS_MIN_SESSIONS = 20
# Later Android builds: a crash or ANR on one phone holds until a person decides, two phones with one cause halt.
ONE_PHONE_HALT_LAST_BUILD = 1927
ISSUE_HISTORY_DAYS = 28
HOLD_DECISION_ENV = "ANDROID_HOLD_DECISION"  # <build>:<issue id>[,<issue id>]
RELEASED_USE_SHARE = 0.1  # An earlier version counts as released from this part of the most used one's use.
HALTED_BUILDS = {"1815", "1851", "1927"}  # Never a version to compare with, however many people keep them.
# A share grew when chance alone gives such a difference less often than this. The check runs every
# two hours for every cause, so 5% would halt a healthy build in about one rollout of three.
GROWTH_CHANCE = 0.01
ANDROID_FIREBASE_MAX_AGE_MINUTES = 120
CRASHLYTICS_CRASH_RATE_FLOOR = 0.025  # 2.5%
CRASHLYTICS_CRASH_RATE_MULTIPLE = 2.0

# The one PostHog Hog function whose canaryBuilds input keeps the mobile health
# denominators (Device Session Ended / Recording Started) at 100% for builds under
# rollout. Failure events never get a canary exemption (SCA-3665): they stay at 2%.
POSTHOG_CANARY_HOG_FUNCTIONS = ("01a147fe-0748-0000-6dd2-c23e39cf9a3a",)
POSTHOG_CANARY_INPUT_KEY = "canaryBuilds"
# At most this many builds per platform, highest build numbers first. The Hog
# ignores the whole list above this cap, so a longer PATCH would only lose coverage.
POSTHOG_CANARY_BUILD_HARD_CAP = 2
POSTHOG_CANARY_ENTRY_RE = re.compile(r"^(ios|android):([1-9][0-9]{0,11})$")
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
    # Fewest phones one row proves. Rows of different days or hours can hold the same phone.
    crash_phones: int = 0
    anr_phones: int = 0
    use: int = 0  # Users summed over the rows


@dataclass(frozen=True)
class VitalsErrorIssue:
    issue_type: str
    error_count: int
    distinct_users: int
    location: str
    cause: str
    issue_id: str = ""

    @property
    def native_crash(self) -> bool:
        signature = f"{self.cause} {self.location}".lower()
        return self.issue_id == SHERPA_DECODE_ISSUE or (
            self.issue_type == "CRASH" and (
                "sherpaonnxdecodeofflinestream" in signature
                or "libsherpa-onnx-c-api.so" in signature
                or re.search(r"\bsig(?:abrt|segv|ill|bus|fpe|trap)\b", signature) is not None
            )
        )


class IssueSearchError(ReleaseHealthError):
    """The search failed; `issues` holds what it had already read, so a failure never hides a halt."""

    def __init__(self, message: str, issues: list[VitalsErrorIssue]):
        super().__init__(message)
        self.issues = issues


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
        retry = method == "GET" or (method == "POST" and path.endswith(":query"))
        while True:
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    raw = resp.read().decode()
                    return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as exc:
                if retry and exc.code in (502, 503, 504) and not (exc.headers or {}).get("Retry-After"):
                    retry = False
                    exc.close()
                    LOGGER.warning("Play Vitals HTTP %s, retrying the read once", exc.code)
                    time.sleep(2)
                    continue
                detail = exc.read().decode("utf-8", errors="replace")[:300]
                raise ReleaseHealthError(f"Play Vitals HTTP {exc.code} on {path}: {detail}") from exc
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                raise ReleaseHealthError(f"Play Vitals request failed on {path}: {exc}") from exc

    def metric_set(self, name: str) -> dict[str, Any]:
        return self._request("GET", f"/{name}")

    def query_metric_set(self, name: str, body: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", f"/{name}:query", body)

    def search_error_issues(self, version_code: str, start_date: date, end_date: date) -> list[VitalsErrorIssue]:
        params = {"pageSize": "100", "filter": f"versionCode = {int(version_code)}"}
        for key, stamp in (("start", start_date), ("end", end_date)):
            prefix = f"interval.{key}Time."
            for field in ("year", "month", "day"):
                params[prefix + field] = str(getattr(stamp, field))
            params[prefix + "timeZone.id"] = "UTC"
        issues: list[VitalsErrorIssue] = []
        try:
            for _ in range(VITALS_MAX_PAGES):
                payload = self._request("GET", "/errorIssues:search?" + urllib.parse.urlencode(params))
                rows = payload.get("errorIssues", [])
                if not isinstance(rows, list) or ("errorIssues" not in payload and payload):
                    raise ReleaseHealthError("Invalid Play errorIssues response")
                for row in rows:
                    issue_id = row["name"].rsplit("/", 1)[-1]
                    if not issue_id or not row["type"]:
                        raise ReleaseHealthError("Incomplete Play error issue")
                    issues.append(VitalsErrorIssue(
                        issue_type=row["type"],
                        error_count=int(row["errorReportCount"]),
                        distinct_users=int(row["distinctUsers"]),
                        location=str(row.get("location") or ""),
                        cause=str(row.get("cause") or ""),
                        issue_id=issue_id,
                    ))
                token = payload.get("nextPageToken")
                if not token:
                    return issues
                params["pageToken"] = token
            raise ReleaseHealthError("Play errorIssues pagination incomplete")
        except Exception as exc:
            raise IssueSearchError(str(exc), issues) from exc


def _freshness_end(meta: Mapping[str, Any], period: str) -> dict[str, Any] | None:
    freshnesses = ((meta.get("freshnessInfo") or {}).get("freshnesses")) or []
    for item in freshnesses:
        if isinstance(item, dict) and item.get("aggregationPeriod") == period:
            end = item.get("latestEndTime")
            if isinstance(end, dict) and {"year", "month", "day"} <= set(end):
                return end
    return None


def _fewest_phones(rate: float, users: int) -> int:
    """Fewest phones behind a rate. Play rounds the rate to 4 decimals and the users to tens, hundreds or thousands."""
    fewest_users = users - (5 if users <= 100 else 50 if users <= 1000 else 500)
    return max(1, math.ceil((rate - 0.00005) * fewest_users)) if rate else 0


def _parse_vitals_rows(rows: Iterable[Mapping[str, Any]], rate_metric: str) -> dict[str, tuple[float, int, int, int]]:
    """Aggregate Play Vitals rows into {versionCode: (user_weighted_rate, peak_distinct_users, proven_phones, use)}."""
    weighted_sum: dict[str, float] = {}
    weight_total: dict[str, float] = {}
    peak_users: dict[str, int] = {}
    proven: dict[str, int] = {}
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
        proven[vc_str] = max(proven.get(vc_str, 0), _fewest_phones(metrics[rate_metric], users))
    return {
        vc: (weighted_sum[vc] / weight_total[vc], peak_users[vc], proven[vc], int(weight_total[vc]))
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
    else:
        raise ReleaseHealthError("Incomplete Play Vitals pagination")
    return rows


def fetch_play_vitals_stats(client: PlayVitalsClient) -> tuple[dict[str, VitalsMetrics], dict[str, VitalsMetrics], date | None]:
    """Fetch DAILY (7d) and HOURLY (24h) Play Vitals per versionCode."""
    crash_meta = client.metric_set("crashRateMetricSet")
    anr_meta = client.metric_set("anrRateMetricSet")

    daily_stats: dict[str, VitalsMetrics] = {}
    hourly_stats: dict[str, VitalsMetrics] = {}
    latest_day = None

    # DAILY (trailing 7 days up to each metric set's freshness)
    crash_daily: dict[str, tuple[float, int, int, int]] = {}
    anr_daily: dict[str, tuple[float, int, int, int]] = {}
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
        c_rate, c_users, c_phones, c_use = crash_daily.get(vc, (None, 0, 0, 0))
        a_rate, a_users, a_phones, a_use = anr_daily.get(vc, (None, 0, 0, 0))
        daily_stats[vc] = VitalsMetrics(
            c_rate, a_rate, max(c_users, a_users), "DAILY", c_phones, a_phones, max(c_use, a_use))

    # HOURLY (trailing 24 hours up to freshness — catches bad rollouts within hours)
    crash_hourly: dict[str, tuple[float, int, int, int]] = {}
    anr_hourly: dict[str, tuple[float, int, int, int]] = {}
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
        c_rate, c_users, c_phones, c_use = crash_hourly.get(vc, (None, 0, 0, 0))
        a_rate, a_users, a_phones, a_use = anr_hourly.get(vc, (None, 0, 0, 0))
        hourly_stats[vc] = VitalsMetrics(
            c_rate, a_rate, max(c_users, a_users), "HOURLY", c_phones, a_phones, max(c_use, a_use))

    complete = crash_daily_end and anr_daily_end and crash_hourly_end and anr_hourly_end
    return daily_stats, hourly_stats, latest_day if complete else None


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


def _share_grew(phones: int, use: float, old_phones: int, old_use: float) -> bool:
    """One-sided binomial test, so that two or three phones by chance are not growth. Nothing to compare with is growth."""
    if not use or not old_use:
        return True
    total, part = phones + old_phones, use / (use + old_use)

    def chance(k: int) -> float:
        ways = math.lgamma(total + 1) - math.lgamma(k + 1) - math.lgamma(total - k + 1)
        return math.exp(ways + k * math.log(part) + (total - k) * math.log(1 - part))
    return sum(chance(k) for k in range(phones, total + 1)) < GROWTH_CHANCE


def _released(build: str, use: Mapping[str, int]) -> list[str]:
    """Earlier versions that enough people used, oldest first. A build halted early never gets there."""
    earlier = {v: n for v, n in use.items() if v.isdigit() and int(v) < int(build) and v not in HALTED_BUILDS}
    floor = max(earlier.values(), default=0) * RELEASED_USE_SHARE
    return sorted((v for v, n in earlier.items() if n >= floor), key=int)


def _old_issues(
    build: str, phones: Mapping[str, int], use: Mapping[str, int], unit: str, issues_of: Callable[[str], Mapping[str, int]]
) -> dict[str, str]:
    """Issues on several phones that the last two released versions had and that did not grow, with the numbers.

    A rare cause can miss one version, so two show that it exists. The growth is against the newest of them.
    """
    repeated = {issue: count for issue, count in phones.items() if count >= 2 and issue != "unknown"}
    released = _released(build, use)[-2:]
    found = {version: issues_of(version) for version in released} if repeated else {}
    old = {}
    for issue, count in repeated.items():
        counts = [found[version].get(issue, 0) for version in released]
        if not any(counts):
            continue
        before = ", ".join(f"{n} in {use[version]} on {version}" for n, version in zip(counts, released))
        if not use.get(build):
            old[issue] = f"{count} phones, no {unit} yet, {before}"
        elif not _share_grew(count, use[build], counts[-1], use[released[-1]]):
            old[issue] = f"{count} in {use[build]} {unit}, {before}"
    return old


def judge_incidents(
    name: str, build: str, phones: Mapping[str, int], env: Mapping[str, str], old: Mapping[str, str]
) -> CheckResult:
    """Halt when one issue is on two phones, unless it is an old one. Hold on the rest until HOLD_DECISION_ENV names it.

    An old issue on several phones needs its own decision, `<issue>-repeated`: one phone was accepted before the second came.
    """
    decided_build, _, ids = (env.get(HOLD_DECISION_ENV) or "").replace(" ", "").partition(":")
    decided = set(ids.split(",")) if decided_build == build else set()
    spread = [f"{issue} on {count} phones" for issue, count in sorted(phones.items()) if count >= 2 and issue not in old]
    if spread:
        return CheckResult(name, "halt", f"Android {build} same crash or ANR on several phones: {', '.join(spread)}")
    needed = {f"{issue}-repeated" if issue in old else issue: old.get(issue) for issue in phones}
    undecided = sorted(set(needed) - decided)
    if undecided:
        named = [f"{i} ({needed[i]})" if needed[i] else i for i in undecided]
        return CheckResult(name, "hold", f"Android {build} crash or ANR without a decision: {', '.join(named)}",
                           {"undecided": undecided})
    return CheckResult(name, "proceed", f"Android {build}: " + (
        f"{len(phones)} issues, all decided" if phones else "no crash or ANR"))


def _old_play_issues(client: PlayVitalsClient, build: str, phones: Mapping[str, int], start: date, end: date) -> dict[str, str]:
    """Play has no count of phones for a whole life, so its unit of use is one phone in one hour."""
    latest = _freshness_end(client.metric_set("anrRateMetricSet"), "HOURLY")
    if not latest:
        raise ReleaseHealthError("no hourly freshness")
    zone = latest.get("timeZone") or {"id": "UTC"}
    use: dict[str, int] = {}
    for row in _query_all_vitals_rows(client, "anrRateMetricSet", {
        "timelineSpec": {
            "aggregationPeriod": "HOURLY",
            "startTime": {"year": start.year, "month": start.month, "day": start.day, "hours": 0, "timeZone": zone},
            "endTime": {**latest, "timeZone": zone},
        },
        "dimensions": ["versionCode"],
        "metrics": ["distinctUsers"],
        "pageSize": 5000,
    }):
        version = str(row["dimensions"][0].get("stringValue") or row["dimensions"][0].get("int64Value"))
        use[version] = use.get(version, 0) + sum(
            int(float(m["decimalValue"]["value"])) for m in row["metrics"] if m["metric"] == "distinctUsers")
    return _old_issues(build, phones, use, "phone-hours", lambda version: {
        i.issue_id: i.distinct_users for i in client.search_error_issues(version, start, end)})


def _check_play_phones(
    client: PlayVitalsClient, build: str, *, stage: str, baseline_build: str | None, env: Mapping[str, str]
) -> CheckResult:
    """Play rule for builds after ONE_PHONE_HALT_LAST_BUILD."""
    today = datetime.now(timezone.utc).date()
    history = today - timedelta(days=ISSUE_HISTORY_DAYS), today + timedelta(days=1)
    daily, hourly, latest_day, problems = {}, {}, None, []
    try:
        issues = client.search_error_issues(build, *history)
    except Exception as exc:
        issues = getattr(exc, "issues", [])
        problems.append(f"Play errorIssues unreadable ({type(exc).__name__})")
    try:
        daily, hourly, latest_day = fetch_play_vitals_stats(client)
    except Exception as exc:
        problems.append(f"Play Vitals read error ({exc})")
    else:
        if latest_day is None:
            problems.append("Play Vitals read error (no freshness date)")

    windows = [stats[build] for stats in (daily, hourly) if build in stats]
    users = max((w.distinct_users for w in windows), default=0)
    _, base = _pick_vitals_baseline({v: row for v, row in daily.items() if v not in HALTED_BUILDS}, build, baseline_build)
    phones, breaches = {}, []
    for kind, name, floor, multiple in (
        ("CRASH", "crash", CRASH_RATE_FLOOR, CRASH_RATE_MULTIPLE),
        ("APPLICATION_NOT_RESPONDING", "anr", ANR_RATE_FLOOR, ANR_RATE_MULTIPLE),
    ):
        listed = {i.issue_id: i.distinct_users for i in issues if i.issue_type == kind}
        proven = max((getattr(w, f"{name}_phones") for w in windows), default=0)
        known = sum(max(1, count) for count in listed.values())
        phones.update(listed)
        if proven > known:
            # Play can count a crash before it lists the issue. A higher count needs a new decision.
            phones[f"play-unlisted-{name}-{proven - known}"] = 1
        base_rate, base_use = (getattr(base, f"{name}_rate") or 0, base.use) if base else (0, 0)
        for window in windows:
            rate = getattr(window, f"{name}_rate") or 0
            if (
                proven >= 2 and rate > max(base_rate * multiple, floor)
                and (stage == "admit" or window.distinct_users >= VITALS_MIN_USERS)
                and _share_grew(round(rate * window.use), window.use, round(base_rate * base_use), base_use)
            ):
                breaches.append(f"{name} {100 * rate:.1f}% of {window.distinct_users} users ({window.granularity})")
    old: dict[str, str] = {}
    repeated = [issue for issue, count in phones.items() if count >= 2]
    if repeated:
        try:
            old = _old_play_issues(client, build, phones, *history)
        except Exception as exc:
            # A failed read holds, here as everywhere: these issues may be new, and the next run decides.
            problems.append(f"Android {build}: {', '.join(repeated)} on several phones, "
                            f"earlier versions unreadable ({type(exc).__name__})")
            phones = {issue: count for issue, count in phones.items() if count < 2}
    verdict = judge_incidents("play_vitals", build, phones, env, old)
    details = {**verdict.details, "distinct_users": users, "issues_checked": len(issues)}
    if verdict.action == "halt" or breaches:
        breach = [f"Play Vitals BREACH: {', '.join(breaches)}"] if breaches else []
        return CheckResult("play_vitals", "halt", ". ".join([verdict.reason, *breach, *problems]), details)
    if problems:
        return CheckResult("play_vitals", "hold", ". ".join([*problems, verdict.reason]), details)
    if stage == "hop" and users < VITALS_MIN_USERS:
        # Firebase can stand in for the missing users once every issue is decided.
        return CheckResult(
            "play_vitals", "hold", f"{verdict.reason}. Play Vitals thin sample ({users} users < {VITALS_MIN_USERS})",
            {**details, "thin_only": True, "quiet": verdict.action == "proceed"},
        )
    return CheckResult("play_vitals", verdict.action, f"{verdict.reason} (Play Vitals: {users} users)", details)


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
    except Exception as exc:
        return CheckResult("play_vitals", "hold", f"Play authentication failed ({type(exc).__name__})")

    if int(build) > ONE_PHONE_HALT_LAST_BUILD:
        return _check_play_phones(client, build, stage=stage, baseline_build=baseline_build, env=env)

    # Rate sets may lag a release. Query through today even if yesterday is
    # the latest DAILY bucket. A broken feed must not hide the other feed's halt.
    today = datetime.now(timezone.utc).date()
    try:
        issues = client.search_error_issues(build, today - timedelta(days=6), today + timedelta(days=1))
        native = [i for i in issues if i.native_crash]
    except Exception as exc:
        issues = getattr(exc, "issues", [])
        native = [i for i in issues if i.native_crash]
        issue_error = f"Play errorIssues unreadable ({type(exc).__name__})"
    else:
        # A native crash is recognized by its text here.
        untold = any(not (i.cause or i.location or i.issue_id == SHERPA_DECODE_ISSUE) for i in issues)
        issue_error = "Play errorIssues unreadable (IssueSearchError)" if untold else ""
    try:
        daily_stats, hourly_stats, latest_day = fetch_play_vitals_stats(client)
        quiet = latest_day is not None and not issues and all(
            value in (None, 0)
            for row in (daily_stats.get(build), hourly_stats.get(build)) if row
            for value in (row.crash_rate, row.anr_rate)
        )
        rates = judge_play_vitals(
            daily_stats, hourly_stats, build, stage=stage, baseline_build=baseline_build,
            issues_fetcher=lambda _: issues[:3],
        )
    except Exception as exc:
        quiet = False
        rates = CheckResult("play_vitals", "hold", f"Play Vitals read error ({exc})")
    if native:
        hit = native[0]
        return CheckResult(
            "play_vitals", "halt",
            f"Android {build} native crash in Play errorIssues ({hit.issue_id}, "
            f"reports={hit.error_count}, users={hit.distinct_users}). {rates.reason}",
            {**rates.details, "thin_only": False, "native_issue_ids": [i.issue_id for i in native]},
        )
    if issue_error:
        return CheckResult("play_vitals", "halt" if rates.action == "halt" else "hold",
                           f"{issue_error}. {rates.reason}", {"thin_only": False})
    return CheckResult("play_vitals", rates.action, f"{rates.reason} (errorIssues: {len(issues)}, native: 0)",
                       {**rates.details, "issues_checked": len(issues), "quiet": quiet})


# -------------------------------------------------------- Crashlytics exports


def _query_crashlytics(proj: str, sql: str, env: Mapping[str, str]) -> list[dict[str, Any]]:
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
    if not payload.get("jobComplete") or payload.get("pageToken"):
        raise ReleaseHealthError("BigQuery Crashlytics query did not finish within timeout")
    fields = [f["name"] for f in ((payload.get("schema") or {}).get("fields") or [])]
    out: list[dict[str, Any]] = []
    for row in payload.get("rows") or []:
        vals = [cell.get("v") for cell in (row.get("f") or [])]
        out.append(dict(zip(fields, vals)))
    return out


def _known_1795_sherpa_install(query: Callable[[str, str], list[dict[str, Any]]], native: int) -> bool:
    """Prove the original two aborts and all 1795 fatals belong to one prior incident.

    Resolve identity inside BigQuery. Missing history, a different stack or a
    second installation/account must leave the native veto in force.
    """
    sql = """
        WITH evidence AS (
          SELECT installation_uuid AS install, NULLIF(user.id, '') AS account,
                 application.build_version AS build, event_timestamp,
                 is_fatal OR error_type='FATAL' AS fatal,
                 IFNULL(issue_id='0ed4c7d4f8bb92cea9674e95511fa2c8'
                   AND device.model='SM-F741U' AND operating_system.display_version='17'
                   AND blame_frame.symbol='SherpaOnnxOfflineSpeakerDiarizationProcessWithCallbackNoArg'
                   AND (SELECT COUNT(*) FROM UNNEST(threads) t WHERE t.crashed)=1
                   AND EXISTS (SELECT 1 FROM UNNEST(threads) t, UNNEST(t.frames) f
                               WHERE t.crashed AND t.signal_name='SIGABRT'
                                 AND REGEXP_EXTRACT(f.library, r'[^/!]+$')='libsherpa-onnx-c-api.so'
                                 AND f.symbol='SherpaOnnxDecodeOfflineStream'), FALSE) AS matches_stack
          FROM `based-hardware.firebase_crashlytics.com_friend_ios_ANDROID_REALTIME`
          WHERE event_timestamp >= TIMESTAMP '2026-12-14 00:00:00+00'
            AND application.build_version IN ('1771', '1795')
        ), affected AS (
          SELECT DISTINCT install FROM evidence WHERE build='1795' AND fatal
        )
        SELECT COUNT(DISTINCT install) AS installs, COUNT(DISTINCT account) AS accounts,
               COUNT(DISTINCT IF(build='1771',account,NULL)) AS prior_accounts,
               COUNTIF(build='1771' AND fatal AND matches_stack) AS prior_matches,
               COUNTIF(build='1795' AND fatal AND (NOT matches_stack OR NULLIF(install,'') IS NULL)) AS other_fatals,
               COUNTIF(build='1795' AND fatal) AS events,
               COUNT(DISTINCT IF(build='1795' AND fatal AND
                 TIMESTAMP_TRUNC(event_timestamp, SECOND) IN (TIMESTAMP '2026-12-16 09:18:07+00', TIMESTAMP '2026-12-16 09:19:27+00'),
                 TIMESTAMP_TRUNC(event_timestamp, SECOND), NULL)) AS anchors
        FROM evidence
        WHERE install IN (SELECT install FROM affected) OR (build='1795' AND fatal)
    """
    try:
        (row,) = query("based-hardware", sql)
        return (
            int(row["installs"]) == int(row["accounts"]) == int(row["prior_accounts"]) == 1
            and int(row["anchors"]) == 2 and int(row["prior_matches"]) > 0
            and int(row["events"]) >= native and int(row["other_fatals"]) == 0
        )
    except Exception:
        return False


def _judge_android_phones(
    query: Callable[[str, str], list[dict[str, Any]]], project: str, build: str, baseline: str | None,
    stats: Mapping[str, Mapping[str, Any]], test_device: str, native_fatal: str, env: Mapping[str, str],
) -> tuple[CheckResult, list[str]]:
    """Rule for builds after ONE_PHONE_HALT_LAST_BUILD: (verdict per issue, share breaches).

    Shares cover the last 24 hours and the build's whole life. The whole-life read keeps an incident visible
    after 24 hours, so neither time nor new installs end a hold.
    """
    def over_limit(phones: Mapping[tuple[str, str], int]) -> list[str]:
        breaches = []
        installs, base_installs = (phones.get((b or "", "session"), 0) for b in (build, baseline))
        for kind, floor in (("anr", ANR_RATE_FLOOR), ("fatal", CRASH_RATE_FLOOR)):
            count = phones.get((build, kind), 0)
            base_count = phones.get((baseline or "", kind), 0)
            limit = max(floor, 2 * base_count / base_installs if base_installs else 0)
            if count >= 2 and count > installs * limit and _share_grew(count, installs, base_count, base_installs):
                breaches.append(f"{kind}_installs={count}/{installs}")
        return breaches

    columns = {"session": "installs", "anr": "anr_installs", "fatal": "fatal_installs"}
    breaches = over_limit({(b, kind): int(row[column]) for b, row in stats.items() for kind, column in columns.items()})
    recent = (f"event_timestamp >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL {ISSUE_HISTORY_DAYS} DAY) "
              f"AND SAFE_CAST(application.build_version AS INT64) <= {build}")
    try:
        rows = query(project, f"""
            WITH events AS (
              SELECT application.build_version AS build, 'session' AS kind, 'none' AS issue, instance_id AS install,
                     event_timestamp AS seen
              FROM `{project}.firebase_sessions.com_friend_ios_ANDROID_REALTIME`
              WHERE {recent} AND NOT {test_device}
              UNION ALL
              SELECT application.build_version, IF(error_type='ANR', 'anr', 'fatal'),
                     IFNULL(NULLIF(issue_id, ''), 'unknown'), installation_uuid, event_timestamp
              FROM `{project}.firebase_crashlytics.com_friend_ios_ANDROID_REALTIME`
              WHERE {recent} AND ({native_fatal} OR (NOT {test_device} AND (is_fatal OR error_type IN ('FATAL', 'ANR'))))
            )
            SELECT build, kind, issue AS one_issue, COUNT(DISTINCT IF(seen >= life.start, install, NULL)) AS phones,
                   COUNT(DISTINCT install) AS all_phones,
                   COUNT(DISTINCT CONCAT(install, CAST(DATE(seen) AS STRING))) AS phone_days
            FROM events CROSS JOIN (
              SELECT LEAST(MIN(seen), TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 24 HOUR)) AS start
              FROM events WHERE build='{build}'
            ) life
            GROUP BY GROUPING SETS ((build, kind), (build, kind, issue))
        """)
        totals = {(str(r["build"]), str(r["kind"])): int(r["phones"]) for r in rows if r["one_issue"] is None}
        issues: dict[str, dict[str, int]] = {}
        for row in rows:
            if row["kind"] != "session" and row["one_issue"] is not None:
                found, issue = issues.setdefault(str(row["build"]), {}), str(row["one_issue"])
                found[issue] = max(found.get(issue, 0), int(row["all_phones"]))
        phones = issues.get(build, {})
        # A phone that just updated has had less time to fail, so the unit of use is one phone on one day.
        use = {str(r["build"]): int(r["phone_days"]) for r in rows if r["kind"] == "session"}
        old = _old_issues(build, phones, use, "phone-days", lambda version: issues.get(version, {}))
    except Exception as exc:
        return CheckResult("crashlytics_bq", "hold", f"Android {build} issue history unreadable ({type(exc).__name__})"), breaches
    return judge_incidents("crashlytics_bq", build, phones, env, old), breaches or over_limit(totals)


def check_android_crashlytics(
    build: str, *, stage: str, baseline_build: str | None, env: Mapping[str, str],
    play_quiet: bool = False,
    bq_query: Callable[[str, str], list[dict[str, Any]]] | None = None,
) -> CheckResult:
    """Check native signals directly, even if the candidate has no session row yet."""
    project = env.get("CRASHLYTICS_BQ_PROJECT") or "based-hardware"
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", project) or not BUILD_RE.fullmatch(build):
        return CheckResult("crashlytics_bq", "hold", "Invalid Android project or build")
    # Keep the incident comparison stable until 1783 has cleared the ladder.
    baseline = baseline_build or ("1727" if build in {"1776", "1783"} else None)
    # Play pre-launch emulators must not supply a hop denominator. Keep all
    # native errors, including on test devices, in the veto.
    test_device = """IFNULL((device.model IN ('OnePlus8Pro', 'Pixel 8 Pro') AND operating_system.display_version='11')
                     OR (device.model='sdk_gphone16k_arm64' AND operating_system.display_version='16'), FALSE)"""
    native_fatal = """(is_fatal OR error_type='FATAL') AND (
                   REGEXP_CONTAINS(CONCAT(IFNULL(issue_title,''), ' ', IFNULL(blame_frame.library,'')),
                                   r'(?i)SherpaOnnx|libsherpa-onnx|SIGABRT|SIGILL')
                   OR EXISTS (SELECT 1 FROM UNNEST(threads) t WHERE t.crashed AND STARTS_WITH(t.signal_name, 'SIG'))
                 )"""
    sql = f"""
        WITH sessions AS (
          SELECT application.build_version AS build, COUNT(DISTINCT IF({test_device}, NULL, instance_id)) AS installs,
                 MAX(IF({test_device} OR instance_id IS NULL, NULL, event_timestamp)) AS latest_install
          FROM `{project}.firebase_sessions.com_friend_ios_ANDROID_REALTIME`
          WHERE event_timestamp >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 24 HOUR)
          GROUP BY build
        ), errors AS (
          SELECT application.build_version AS build,
                 COUNTIF({native_fatal}) AS native_fatals,
                 COUNTIF((is_fatal OR error_type IN ('FATAL', 'ANR')) AND NOT {test_device}
                         AND installation_uuid IS NULL) AS unattributed_errors,
                 COUNT(DISTINCT IF((is_fatal OR error_type='FATAL') AND NOT {test_device}, installation_uuid, NULL)) AS fatal_installs,
                 COUNT(DISTINCT IF(error_type='ANR' AND NOT {test_device}, installation_uuid, NULL)) AS anr_installs
          FROM `{project}.firebase_crashlytics.com_friend_ios_ANDROID_REALTIME`
          WHERE event_timestamp >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 24 HOUR)
          GROUP BY build
        )
        SELECT build, COALESCE(installs,0) AS installs, COALESCE(native_fatals,0) AS native_fatals,
               COALESCE(fatal_installs,0) AS fatal_installs, COALESCE(anr_installs,0) AS anr_installs,
               COALESCE(unattributed_errors,0) AS unattributed_errors,
               TIMESTAMP_DIFF(CURRENT_TIMESTAMP(), latest_install, MINUTE) AS session_age_minutes,
               -- Late uploads prove delivery even when the incident predates the rate window.
               TIMESTAMP_DIFF(CURRENT_TIMESTAMP(), LEAST(
                 (SELECT MAX(received_timestamp) FROM `{project}.firebase_sessions.com_friend_ios_ANDROID_REALTIME`
                  WHERE received_timestamp BETWEEN TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 24 HOUR) AND CURRENT_TIMESTAMP()),
                 (SELECT MAX(received_timestamp) FROM `{project}.firebase_crashlytics.com_friend_ios_ANDROID_REALTIME`
                  WHERE received_timestamp BETWEEN TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 24 HOUR) AND CURRENT_TIMESTAMP())
               ), MINUTE) AS age_minutes
        FROM sessions FULL JOIN errors USING (build)
    """
    try:
        query = bq_query or (lambda proj, statement: _query_crashlytics(proj, statement, env))
        rows = query(project, sql)
        stats = {str(r["build"]): r for r in rows}
        candidate = stats.get(build)
        incident = ""
        if not baseline:
            used = {k: int(row["installs"]) for k, row in stats.items() if k.isdigit() and int(k) < int(build)
                    and int(row["installs"]) >= VITALS_BASELINE_MIN_USERS}
            if int(build) > ONE_PHONE_HALT_LAST_BUILD:
                baseline = max(used.keys() - HALTED_BUILDS, key=lambda k: (used[k], int(k)), default=None)
            else:
                baseline = max(used, key=int, default=None)
        verdict, breaches, undecided = None, [], {}
        if int(build) > ONE_PHONE_HALT_LAST_BUILD:
            verdict, breaches = _judge_android_phones(query, project, build, baseline, stats, test_device, native_fatal, env)
            if verdict.action == "halt":
                return verdict
            undecided = verdict.details
        elif candidate and int(candidate["native_fatals"]):
            if not (
                project == "based-hardware" and build == "1795" and stage == "hop" and play_quiet
                and str(candidate.get("fatal_installs")) == "1"
                and _known_1795_sherpa_install(query, int(candidate["native_fatals"]))
            ):
                return CheckResult("crashlytics_bq", "halt", f"Android {build}: Crashlytics NDK fatal")
            # Retain the raw fatal install in the ordinary rate gate below.
            incident = "known Sherpa recurrence on one install, "
        age = rows[0].get("age_minutes") if rows else None
        if age is None or not 0 <= int(age) <= ANDROID_FIREBASE_MAX_AGE_MINUTES:
            return CheckResult("crashlytics_bq", "hold", "Android Firebase exports unavailable or stale", undecided)
        n = int(candidate["installs"]) if candidate else 0
        if verdict and not n:
            return verdict if stage == "admit" and not breaches else CheckResult(
                "crashlytics_bq", "hold", f"Android {build}: no Firebase sessions. {verdict.reason}", undecided)
        if not n:
            if stage == "hop" or (candidate and (int(candidate["fatal_installs"]) or int(candidate["anr_installs"]))):
                return CheckResult("crashlytics_bq", "hold", f"Android {build}: no Firebase sessions")
            return CheckResult("crashlytics_bq", "proceed", f"Android {build}: no non-test Firebase sessions before initial exposure")
        base = stats.get(baseline) if baseline else None
        details = {"installs": n, "baseline": baseline,
                   "session_age_minutes": int(candidate["session_age_minutes"]),
                   "unattributed_errors": int(candidate["unattributed_errors"])}
        for metric, floor in (("anr_installs", ANR_RATE_FLOOR), ("fatal_installs", CRASH_RATE_FLOOR)):
            count = int(candidate[metric])
            details[metric] = count
            if verdict:
                continue
            base_rate = int(base[metric]) / int(base["installs"]) if base and int(base["installs"]) else 0
            if count / n > max(floor, 2 * base_rate):
                breaches.append(f"{metric}={count}/{n}")
        if breaches:
            return CheckResult("crashlytics_bq", "halt" if verdict or n >= CRASHLYTICS_MIN_SESSIONS else "hold",
                               f"Android {build} {incident}Firebase breach: {', '.join(breaches)}", details)
        if verdict:
            return CheckResult("crashlytics_bq", verdict.action, f"{verdict.reason} ({n} installs)", {**details, **undecided})
        return CheckResult("crashlytics_bq", "proceed", f"Android {build}: {incident}no NDK or ANR breach ({n} installs)", details)
    except Exception as exc:
        return CheckResult("crashlytics_bq", "hold", f"Android Firebase unavailable ({type(exc).__name__})")


def check_crashlytics_bq(
    platform: str,
    build: str,
    *,
    stage: str = "hop",
    baseline_build: str | None = None,
    env: Mapping[str, str] | None = None,
    bq_query: Callable[[str, str], list[dict[str, Any]]] | None = None,
) -> CheckResult:
    """Require a measured build for each hop and at least 20 installs for admission."""
    env = os.environ if env is None else env
    project = (env.get("CRASHLYTICS_BQ_PROJECT") or "").strip()
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", project):
        return CheckResult(
            "crashlytics_bq", "hold", f"{platform} {build} missing or invalid CRASHLYTICS_BQ_PROJECT",
            {"enabled": False},
        )
    table = (env.get("CRASHLYTICS_BQ_TABLE") or "firebase_crashlytics.com_friend_app_with_wearable_ios12_IOS_REALTIME").strip()
    sessions_table = (
        env.get("CRASHLYTICS_BQ_SESSIONS_TABLE") or "firebase_sessions.com_friend_app_with_wearable_ios12_IOS_REALTIME"
    ).strip()
    for tbl in (table, sessions_table):
        if not re.fullmatch(r"[A-Za-z0-9_]+\.[A-Za-z0-9_]+", tbl):
            return CheckResult(
                name="crashlytics_bq",
                action="hold",
                reason=f"Crashlytics BigQuery invalid table identifier {tbl!r}; holding",
                details={"enabled": True, "project": project},
            )

    # Join firebase_sessions (all active installations denominator, documented schema:
    # application.build_version + instance_id) LEFT JOIN firebase_crashlytics
    # (fatal crashes: application.build_version + installation_uuid).
    sql = (
        f"WITH sessions AS ("
        f"  SELECT application.build_version AS build_version, COUNT(DISTINCT instance_id) AS total_installs, "
        f"         MAX(event_timestamp) AS latest "
        f"  FROM `{project}.{sessions_table}` "
        f"  WHERE event_timestamp >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 7 DAY) "
        f"  GROUP BY build_version"
        f"), crashes AS ("
        f"  SELECT application.build_version AS build_version, COUNT(DISTINCT IF(is_fatal, installation_uuid, NULL)) AS crashed_installs, "
        f"         MAX(event_timestamp) AS latest "
        f"  FROM `{project}.{table}` "
        f"  WHERE event_timestamp >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 7 DAY) "
        f"  GROUP BY build_version"
        f") "
        f"SELECT s.build_version, s.total_installs, COALESCE(c.crashed_installs, 0) AS crashed_installs "
        f"FROM sessions s LEFT JOIN crashes c ON s.build_version = c.build_version "
        # Quiet builds need no crash events. Check both feeds across all builds.
        f"WHERE (SELECT MAX(latest) FROM sessions) >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 2 HOUR) "
        f"AND (SELECT MAX(latest) FROM crashes) >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 2 HOUR)"
    )
    try:
        rows = bq_query(project, sql) if bq_query else _query_crashlytics(project, sql, env)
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
        try:
            total = int(row["total_installs"])
            crashed = int(row["crashed_installs"])
        except (KeyError, TypeError, ValueError):
            return CheckResult("crashlytics_bq", "hold", f"iOS {build}: incomplete Crashlytics counts")
        by_build[bv] = (crashed, total)

    cand = by_build.get(str(build))
    if not cand or cand[1] <= 0:
        return CheckResult("crashlytics_bq", "hold", f"iOS {build}: no sessions or stale Firebase exports")
    if cand[1] < CRASHLYTICS_MIN_SESSIONS:
        crashed, seen = cand
        return CheckResult(
            "crashlytics_bq", "hold" if stage == "admit" else "proceed",
            f"iOS {build} Crashlytics BQ thin sample ({seen} installs < {CRASHLYTICS_MIN_SESSIONS}, {crashed} affected)",
            {"enabled": True, "project": project, "total_installs": seen, "crashed_installs": crashed, "stage": stage},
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
        if stage == "admit" and observed_wedge >= int(CAPTURE_MIN_WEDGE_USERS):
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
            action="proceed",
            reason=f"{os_name} {build}: no pendant sessions in last {hours}h; thin capture sample",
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
                return CheckResult(
                    name="capture_health",
                    action="hold",
                    reason=f"{capture_health.KEY_ENV} is not configured; capture health unreadable",
                    details={"unreadable": True},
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
            details={"unreadable": True},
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
    """Idempotently sync `canaryBuilds` on PostHog's keep-list Hog function.

    Builds under rollout get 100% of the mobile health denominators; once a
    build reaches 100% prod it is removed and reverts to 2% sampling.

    Entries are stored as `ios:<build>` / `android:<build>` and only the given
    platform's entries are replaced, so iOS and Android trains never overwrite
    each other. Every write keeps at most POSTHOG_CANARY_BUILD_HARD_CAP of the
    highest build numbers per platform, `preserve_existing` included, and drops
    malformed or unprefixed entries (the Hog would ignore the whole list).
    """
    env = os.environ if env is None else env
    plat_norm = platform.lower().strip() if platform else None
    if plat_norm not in capture_health.PLATFORM_OS:
        return False, f"platform must be one of {', '.join(capture_health.PLATFORM_OS)}"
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

    def _cap(entries: Iterable[str]) -> list[str]:
        by_os: dict[str, set[int]] = {}
        for entry in entries:
            match = POSTHOG_CANARY_ENTRY_RE.fullmatch(entry.strip().lower())
            if match:
                by_os.setdefault(match[1], set()).add(int(match[2]))
        return sorted(
            f"{os_key}:{build}"
            for os_key, builds in by_os.items()
            for build in sorted(builds)[-POSTHOG_CANARY_BUILD_HARD_CAP:]
        )

    prefix = f"{plat_norm}:"

    def _merge_csv(current_csv: str) -> str:
        preserved = [
            item.strip()
            for item in current_csv.split(",")
            if item.strip() and (preserve_existing or not item.strip().lower().startswith(prefix))
        ]
        return ",".join(_cap(preserved + [f"{prefix}{b}" for b in cleaned]))

    call = http_request or _default_req
    updated = 0
    # Only the highest builds that fit under the cap can be required.
    required = {entry for entry in _cap(f"{prefix}{b}" for b in cleaned)}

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
        for url in urls:
            _, current_csv = read_inputs(url)
            entries = {item.strip() for item in current_csv.split(",") if item.strip()}
            merged_entries = set(filter(None, _merge_csv(current_csv).split(",")))
            if read_only:
                # A dry run cannot PATCH, so a not-yet-exempted candidate is a
                # planned add, not a failure; the live run still verifies it.
                would_add |= required - entries
                continue
            if not required <= entries or entries != merged_entries:
                raise ReleaseHealthError("canaryBuilds readback differs from the required configuration")
    except Exception as exc:  # noqa: BLE001
        return False, f"failed syncing/verifying {url}: {exc}"
    if read_only:
        planned = f"; dry run would add {','.join(sorted(would_add))}" if would_add else ""
        return True, f"read canaryBuilds on {len(urls)} function(s) (read-only){planned}"
    return True, f"verified canaryBuilds on {len(urls)} function(s) (updated={updated})"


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
    """Take the worst store and capture result before applying any stage-age deadline."""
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
    cap_result = check_capture_health(platform_norm, build_str, stage=stage, env=env, runner=posthog_runner)
    if platform_norm == "android":
        if build_str == "1771":
            checks.append(CheckResult("withdrawn_build", "halt", "Android 1771 must not be re-promoted"))
        play = check_play_vitals(build_str, stage=stage, baseline_build=baseline_build, env=env, client=vitals_client)
        firebase = check_android_crashlytics(
            build_str, stage=stage, baseline_build=baseline_build, env=env, bq_query=bq_query,
            play_quiet=play.details.get("quiet") is True and play.action != "halt",
        )
        # A capture outage can expire independently. Never combine that exception
        # with a missing Play denominator, even after the capture deadline.
        if (
            stage == "hop" and play.action == "hold" and play.details.get("thin_only") and play.details.get("quiet")
            and cap_result.action == "proceed" and firebase.action == "proceed"
            and firebase.details["installs"] >= CRASHLYTICS_MIN_SESSIONS
            and 0 <= firebase.details["session_age_minutes"] <= ANDROID_FIREBASE_MAX_AGE_MINUTES
            # Past ONE_PHONE_HALT_LAST_BUILD, "proceed" already means that a person decided every incident.
            and (int(build_str) > ONE_PHONE_HALT_LAST_BUILD
                 or all(firebase.details[k] == 0 for k in ("fatal_installs", "anr_installs", "unattributed_errors")))
        ):
            play = CheckResult(
                "play_vitals", "proceed",
                f"Android {build_str} thin Play Vitals ({play.details['distinct_users']} users), "
                f"minimum met by {firebase.details['installs']} Firebase installs in 24h",
                {**play.details, "firebase_installs": firebase.details["installs"]},
            )
        checks.extend((firebase, play))
    else:
        checks.append(
            check_crashlytics_bq(platform_norm, build_str, stage=stage, baseline_build=baseline_build, env=env, bq_query=bq_query)
        )

    capture_override = (env.get(CAPTURE_OVERRIDE_ENV) or "").strip()
    capture_overridden = False
    if stage == "admit" and cap_result.action != "proceed" and capture_override:
        capture_overridden = True
        cap_result = CheckResult(
            name=cap_result.name,
            action="proceed",
            reason=f"OVERRIDDEN ({CAPTURE_OVERRIDE_ENV}={capture_override!r}): {cap_result.reason}",
            details={**cap_result.details, "overridden": True},
        )
    checks.append(cap_result)

    worst = max((c.action for c in checks), key=lambda a: ACTION_ORDER[a])
    summary = " | ".join(f"[{c.name}:{c.action}] {c.reason}" for c in checks)
    undecided = {issue for c in checks for issue in c.details.get("undecided", ())}
    if undecided and worst == "hold":
        decided_build, _, ids = (env.get(HOLD_DECISION_ENV) or "").replace(" ", "").partition(":")
        decided = {i for i in ids.split(",") if i} if decided_build == build_str else set()
        summary += f" | paused until a person sets {HOLD_DECISION_ENV} to {build_str}:{','.join(sorted(decided | undecided))}"
    # An error body can hold line breaks, and the rollout alarm reads one log line.
    summary = " ".join(summary.split())
    unified_override = (env.get(UNIFIED_OVERRIDE_ENV) or "").strip()
    android_block = platform_norm == "android" and any(
        c.name != "capture_health" and c.action != "proceed" for c in checks
    )
    if worst != "proceed" and unified_override and not android_block and not (stage == "hop" and cap_result.action != "proceed"):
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
