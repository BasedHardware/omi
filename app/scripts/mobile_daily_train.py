#!/usr/bin/env python3
"""Daily mobile release train: self-drive the newest internal build through the stores.

iOS: submit the newest processed build for manual release. Apple review overlaps
TestFlight soak. Gate the exact approved binary before starting its phase.
Urgent fixes can expedite review but still need a post-review visibility check.

Android: the newest build on the Play internal/alpha tracks that is newer than the live
production release is written to production as a staged rollout at 10% (haltable in Play
Console). Advancement moves at most one ladder hop per run (10% -> 50% -> full). Every advancing action stamps a
minute-precision gate receipt into the release name so a retry inside the observation
window cannot hop twice. Scoped Android submissions require a matching TRAIN_PIN_ANDROID. Automatic
review checks Play publication before starting each observation window. If Play requires a held
edit, a fresh 10% submission can fall back to held mode and any blocked hop parks.
TRAIN_ANDROID_AUTO_SUBMIT=false restores the legacy held train, including its guarded
same-fraction supersede for a strictly newer gate-pinned candidate. A health breach still
halts the rollout immediately in that mode.

The operator release gate audits the candidate before dispatching; its audited
platform/version/build identifiers travel as TRAIN_PIN_IOS / TRAIN_PIN_ANDROID and the train
fails closed when the store no longer matches them (the self-driving posture removed the
old human queue's final interception point; the pin replaces it).

Store approval always gates everything. Exit 0 when there is nothing to do; exit 1 on a
real failure.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from functools import cache
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Callable, Iterable, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app_review_config_hook as review_config  # noqa: E402
import mobile_release_health as release_health  # noqa: E402
import mobile_store_promote as promote  # noqa: E402
import mobile_testflight_canary as testflight  # noqa: E402

IOS_PUBLIC_BETA_GROUP = "Everyone"
IOS_BETA_GROUP_BUILD_PAGES = 10  # x200 builds; the group listing keeps expired builds
IOS_BETA_MIN_SOAK_HOURS = 20.0
# Newest builds of the candidate version the production train reads soak evidence for.
IOS_SOAK_SCAN_BUILDS = 30
SOAK_READY, SOAK_WAITING, SOAK_UNREADABLE = "ready", "waiting", "unreadable"

APP_ID = promote.APP_ID
PACKAGE_NAME = promote.PACKAGE_NAME
VERSION_RE = promote.VERSION_RE
IN_FLIGHT_STATES = (
    "WAITING_FOR_REVIEW",
    "IN_REVIEW",
    "WAITING_FOR_EXPORT_COMPLIANCE",
    "PENDING_APPLE_RELEASE",
    "PROCESSING_FOR_APP_STORE",
)
REFUSED_IOS_STATES = ("DEVELOPER_REJECTED", "REJECTED", "METADATA_REJECTED", "INVALID_BINARY")
EDITABLE_IOS_STATES = ("PREPARE_FOR_SUBMISSION", *REFUSED_IOS_STATES)
PENDING_STATE = "PENDING_DEVELOPER_RELEASE"
LIVE_STATE = "READY_FOR_SALE"
PLAY_SOURCE_TRACKS = ("internal", "alpha")
ACTIVE_PLAY_STATUSES = ("completed", "inProgress")
STATE_POLL_SECONDS = 5
STATE_POLL_ATTEMPTS = 24
RELEASE_TYPE = "MANUAL"
URGENT_TYPES = ("production-incident", "customer-blocking")
PHASED_RELEASE = True
# Android starts at 10% and advances one step per four-hour observation
# window. A halted rollout always waits for a human. Setting the initial
# fraction to None parks any in-flight rollout for the queue-for-human rollback.
STAGED_ROLLOUT_FRACTION = promote.ANDROID_INITIAL_ROLLOUT_FRACTION
STAGED_ROLLOUT_LADDER = (0.10, 0.50, 1.0)
# Apple's phased release starts at 1% and reaches 100% only on day 7, and its
# schedule is not customizable. The train therefore releases to everyone once
# the live rollout has been observable for this many hours: PATCH
# appStoreVersionPhasedReleases/{id} to COMPLETE ("release to everyone"; the
# to-one relationship path is read-only and answers DELETE with 405). With the
# watch running periodically, only an ACTIVE rollout can jump.
def _hours(name: str, default: int) -> int:
    value = int(os.environ.get(name) or default)
    if value <= 0:
        raise ValueError(f"{name} must be positive")
    return value


IOS_PHASED_JUMP_HOURS = _hours("IOS_PHASED_JUMP_HOURS", 6)
ANDROID_THIN_LIMIT_HOURS = _hours("ANDROID_THIN_LIMIT_HOURS", 12)
# Exposure changes still require four hours of observation even with more frequent checks.
ROLLOUT_HOP_MIN_HOURS = 4.0
# Gate receipts: once Play publishes a fraction, the automatic train stamps
# the observed time into the Play release name. The legacy train stamps each
# advancing action ("1.0.554 (gate 2026-10-17-1307)") so
# a retry inside the ROLLOUT_HOP_MIN_HOURS observation window reads the
# receipt and holds position instead of hopping twice. main() runs both
# platforms before exiting nonzero, so a failed platform's retry would
# otherwise re-observe the other platform's fresh fraction and collapse the
# ladder's observation window. The receipt is server-side Play state: it
# survives ephemeral build machines, needs no repo-side storage, and
# PRODUCTION_NAME_VERSION_RE already tolerates the "(...)" suffix on names.
# Compact paired receipts keep automatic release names short. The gate changes
# at each exposure step; the notes source stays fixed for the entire rollout.
# Two more hex digits after `n` prove that this train saw the release live above a
# 5% share: the hours (at most ff) from that observation to the gate.
PAIRED_RECEIPT_RE = re.compile(r"\(g:([0-9a-f]{8}),n:([0-9a-f]{8}|-)([0-9a-f]{2})?\)")
GATE_RECEIPT_RE = re.compile(r"\(gate (\d{4}-\d{2}-\d{2})-(\d{4})(\d{2})?\)")
ANDROID_AUTO_REVIEW = " (daily review)"
ANDROID_AUTO_ROLLOUT = " (daily rollout)"
PLAY_PUBLISHED = "RELEASE_LIFECYCLE_STATE_PUBLISHED"
PLAY_PUBLISH_ATTEMPTS = 3
PLAY_PUBLISH_POLL_SECONDS = 5
PLAY_WINDOW_WAIT_SECONDS = 30
GATE_RECEIPT_LEGACY_RE = re.compile(r"\(gate (\d{4}-\d{2}-\d{2})\)")
ANDROID_RELEASE_INTERVAL = timedelta(days=7)
ANDROID_WIDE_SHARE = 0.05
# 1877 finished its rollout before names kept this time. Its 10% step is from the Play log.
ANDROID_KNOWN_STARTS = {1877: datetime(2026, 12, 20, 20, 35, tzinfo=timezone.utc)}
ANDROID_WEEKLY_EXCEPTION_ENV = "ANDROID_WEEKLY_EXCEPTION"
ANDROID_WEEKLY_EXCEPTION_RE = re.compile(r"([0-9.]+)/([0-9]+)>(?:crash|lost-recordings|sign-in|payment): *\S.*")
ANDROID_RELEASE_STARTED_ENV = "ANDROID_RELEASE_STARTED"


def _gate_receipt_dt(name: str) -> datetime | None:
    """Parse a release-name gate receipt into an aware UTC datetime (None if absent)."""
    paired = PAIRED_RECEIPT_RE.search(name)
    if paired:
        return datetime.fromtimestamp(int(paired.group(1), 16), timezone.utc)
    match = GATE_RECEIPT_RE.search(name)
    if match:
        seconds = match.group(3) or "00"
        return datetime.strptime(f"{match.group(1)}-{match.group(2)}{seconds}", "%Y-%m-%d-%H%M%S").replace(
            tzinfo=timezone.utc
        )
    legacy = GATE_RECEIPT_LEGACY_RE.search(name)
    if legacy:
        return datetime.strptime(legacy.group(1), "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return None


class TrainError(Exception):
    pass


def evaluate_rollout_health(
    platform: str,
    *,
    build: str | None,
    stage: str = "hop",
    allow_override: bool = True,
) -> release_health.HealthVerdict:
    """Evaluate unified release health (Play Vitals + Crashlytics BQ + capture health).

    Returns a HealthVerdict with action in ("proceed", "hold", "halt"):
    - proceed: healthy (or admitted under the thin-sample rule on stage="admit").
    - hold:    required telemetry unreadable or a Play sample still waiting.
    - halt:    confirmed regression breach; block admission or auto-halt/pause.
    Capture breaches halt hops. Unreadable capture data waits for the shared deadline.
    """
    env = None
    if not allow_override:
        env = dict(os.environ)
        env.pop(release_health.CAPTURE_OVERRIDE_ENV, None)
        env.pop(release_health.UNIFIED_OVERRIDE_ENV, None)
    verdict = release_health.evaluate_build(platform, build, stage=stage, env=env)
    log(f"{platform} release health ({stage}): [{verdict.action.upper()}] {verdict.summary}")
    return verdict


def hop_held(verdict: release_health.HealthVerdict, age_hours: float) -> bool:
    """Only unreadable capture data may time out. Store and crash holds never expire."""
    if not verdict.should_hold:
        return False
    if verdict.stage != "hop" or verdict.should_halt or age_hours < ANDROID_THIN_LIMIT_HOURS:
        return True
    holds = [check for check in verdict.checks if check.action != "proceed"]
    if not holds or any(
        check.action != "hold" or check.name != "capture_health" or not check.details.get("unreadable")
        for check in holds
    ):
        return True
    print(f"TRAIN SUMMARY: {verdict.platform} {verdict.build} CAPTURE HEALTH UNREADABLE — "
          f"expanding on crash data only after {ANDROID_THIN_LIMIT_HOURS}h", flush=True)
    return False


def _sync_canary_builds(
    builds: Iterable[str | None],
    *,
    platform: str,
    dry_run: bool,
    preserve_existing: bool = False,
) -> bool:
    active = [str(b) for b in builds if b]
    ok, msg = release_health.sync_posthog_canary_builds(
        active, platform=platform, preserve_existing=preserve_existing, read_only=dry_run
    )
    log(f"PostHog canaryBuilds sync ({platform}, {'ok' if ok else 'hold'}): {msg}")
    return ok


def _sampling_ready(build: str, *, platform: str, dry_run: bool) -> bool:
    # Admission may add an exact build while another build is still in beta or staged.
    return _sync_canary_builds([build], platform=platform, dry_run=dry_run, preserve_existing=True)


def log(message: str) -> None:
    print(f"[mobile-daily-train] {message}", flush=True)


class _NoReviewReceiptRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def post_direct_review_receipts(receipt_path: Path) -> int:
    """Send submitted versions to the production review service from GitHub Actions."""
    endpoint = os.environ.get("APP_REVIEW_CONFIG_ENDPOINT") or review_config.DEFAULT_ENDPOINT
    try:
        url = urllib.parse.urlsplit(endpoint)
    except ValueError:
        url = None
    if url is None or url.scheme != "https" or url.netloc != "api.omi.me":
        log("app review config hook: expected an https://api.omi.me endpoint. Receipt withheld.")
        return 0
    opener = urllib.request.build_opener(_NoReviewReceiptRedirect())
    return review_config.post_receipts(receipt_path, endpoint=endpoint, opener=opener.open)


def ios_paywall_hidden(version: str, build: str) -> bool | None:
    token = os.environ.get("APP_REVIEW_CONFIG_SUBMISSION_TOKEN")
    if not token:
        return None
    # Pin the production origin and never forward the submission token on a redirect.
    try:
        request = urllib.request.Request(
            "https://api.omi.me/v2/internal/app-review-config/ios-visibility",
            data=json.dumps({"version": version, "build": build}).encode(),
            headers={"Content-Type": "application/json", "X-Review-Config-Token": token},
        )
        opener = urllib.request.build_opener(_NoReviewReceiptRedirect())
        with opener.open(request, timeout=10) as response:
            if response.status == 200:
                result = json.load(response)
                if isinstance(result, dict) and isinstance(result.get("hidden"), bool):
                    return result["hidden"]
    except Exception:
        # Never log a response body or credential, or interrupt the Android train.
        pass
    return None


def ios_visibility_hold(version: str, build: str | None, evidence: str) -> str | None:
    hidden = ios_paywall_hidden(version, build) if build else None
    if hidden is False:
        return None
    reason = "hidden" if hidden else "unverified"
    action = "verify omi-uc1 app_review_config/ios and preserve active review hides"
    if evidence.startswith(LIVE_STATE):
        action = "verify omi-uc1 app_review_config/ios, clear only a confirmed live match and recheck"
    message = f"ios=hold (paywall {reason} for {version}/{build or 'unknown'} ASC {evidence}. Release: {action})"
    log(message)
    return message


def strict_version(value: object) -> str | None:
    return value if isinstance(value, str) and VERSION_RE.fullmatch(value) else None


def newest_version(versions: Iterable[str]) -> str | None:
    strict = [version for version in versions if strict_version(version)]
    return max(strict, key=promote.version_parts) if strict else None


PIN_RE = re.compile(r"^\s*((?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*))\s*/\s*([1-9][0-9]*)\s*$")


@dataclass(frozen=True)
class StorePin:
    """A candidate verdict the operator release gate already recorded.

    `X.Y.Z/build` pins the audited candidate; `none` records that the gate's
    audit found NO candidate for the platform (an audited no-op is still an
    audited verdict). Anything else — including an unset variable — leaves
    the platform unpinned and selection trusts the store, which is how the
    gate dispatches today; see `store_pin` for the fail-closed half of this
    contract (a set-but-mismatched pin refuses to release).
    """

    version: str | None
    build: str | None

    @property
    def is_none(self) -> bool:
        return self.version is None

    def matches(self, version: str, build: str) -> bool:
        if self.is_none:
            return False
        return (self.version, self.build) == (version, build)


def store_pin(name: str) -> StorePin | None:
    """Parse `TRAIN_PIN_*` (`X.Y.Z/build` or `none`) into a StorePin; malformed fails closed.

    `none` (the gate's audited no-candidate verdict) must match the store
    actually having no candidate: a build appearing in the audit→dispatch gap
    is unaudited and is refused, exactly like a stale X.Y.Z/build pin.
    """
    raw = os.environ.get(name, "")
    if not raw:
        return None
    if raw.strip().lower() == "none":
        return StorePin(None, None)
    match = PIN_RE.fullmatch(raw)
    if match is None:
        raise TrainError(f"{name} must be X.Y.Z/build or none (got {raw!r}); refusing to select a candidate")
    return StorePin(match.group(1), match.group(2))


def _scoped_candidate_pin(name: str, pin: StorePin | None, *, dry_run: bool) -> StorePin | None:
    if pin is None and dry_run:
        return None
    if pin is None or pin.is_none:
        raise TrainError(f"{name} must name an exact audited candidate for this scoped daily run")
    return pin


def _require_candidate_match(name: str, pin: StorePin, selected: tuple[str, str] | None) -> None:
    if selected is None or not pin.matches(*selected):
        actual = "/".join(selected) if selected is not None else "no candidate"
        raise TrainError(f"{name} {pin.version}/{pin.build} does not match {actual}; refusing unaudited store writes")


# --------------------------------------------------------------------------- iOS


@dataclass(frozen=True)
class IOSVersion:
    id: str
    version: str
    state: str


@dataclass(frozen=True)
class IOSCandidate:
    build_id: str
    version: str
    build_number: int


@dataclass(frozen=True)
class IOSState:
    live_version: str
    in_flight: tuple[IOSVersion, ...]
    pending: tuple[IOSVersion, ...]
    candidate: IOSCandidate | None
    # App Store version id the candidate build is already attached to, if any.
    candidate_version_id: str | None


@dataclass(frozen=True)
class IOSPlan:
    action: str  # hold | nothing | leave | blocked | submit
    reason: str
    submit: IOSCandidate | None = None


def plan_ios(state: IOSState) -> IOSPlan:
    """Pure decision over the fetched App Store Connect state."""
    if state.in_flight:
        inflight = ", ".join(f"{v.version} {v.state}" for v in state.in_flight)
        return IOSPlan("hold", f"a submission is already in flight ({inflight}); only one at a time")
    if len(state.pending) > 1:
        raise TrainError("more than one App Store version is pending developer release; resolve by hand")
    pending = state.pending[0] if state.pending else None
    candidate = state.candidate
    if candidate is None and pending is not None:
        return IOSPlan("leave", f"{pending.version} is awaiting developer release")
    if candidate is None:
        return IOSPlan("nothing", f"no processed TestFlight build is newer than live {state.live_version}")
    if pending is not None:
        if state.candidate_version_id == pending.id:
            return IOSPlan(
                "leave",
                f"{pending.version} is approved and awaiting release admission for build "
                f"{candidate.build_number}",
            )
        if promote.version_parts(pending.version) > promote.version_parts(candidate.version):
            raise TrainError(
                f"pending version {pending.version} is newer than the newest TestFlight build "
                f"{candidate.version} ({candidate.build_number}); release {pending.version} by hand, never reject it"
            )
        return IOSPlan("blocked", f"release approved {pending.version} after admission before submitting another build")
    return IOSPlan(
        "submit", f"submitting build {candidate.build_number} ({candidate.version}) for review", submit=candidate
    )


def _attributes(resource: object) -> dict[str, object]:
    if not isinstance(resource, dict) or not isinstance(resource.get("attributes"), dict):
        raise TrainError("App Store Connect returned an invalid resource")
    return resource["attributes"]


def _resource_id(resource: object) -> str:
    if not isinstance(resource, dict) or not isinstance(resource.get("id"), str) or not resource["id"]:
        raise TrainError("App Store Connect resource has no id")
    return resource["id"]


ASCCall = Callable[..., tuple[int, dict]]


def _asc_get(asc: ASCCall, path: str, *, optional: bool = False) -> object:
    status, payload = asc("GET", path)
    if optional and status == 404:
        return None
    if status != 200 or "data" not in payload:
        raise TrainError(f"App Store Connect lookup failed for {path}: HTTP {status}")
    return payload["data"]


def _asc_list(asc: ASCCall, path: str, **params: str) -> list:
    path = f"{path}?{urllib.parse.urlencode({'limit': '200', **params})}"
    rows = []
    for _ in range(10):
        status, payload = asc("GET", path)
        if status != 200 or not isinstance(payload.get("data"), list):
            raise TrainError(f"App Store Connect list failed for {path}: HTTP {status}")
        rows.extend(payload["data"])
        path = (payload.get("links") or {}).get("next")
        if not path:
            return rows
        if not isinstance(path, str) or not path.startswith("https://api.appstoreconnect.apple.com/v1/"):
            raise TrainError("App Store Connect pagination link is not an ASC API URL")
    raise TrainError("App Store Connect list exceeded ten pages")


def ios_versions_in_state(asc: ASCCall, state: str) -> list[IOSVersion]:
    payload = _asc_list(
        asc, f"/v1/apps/{APP_ID}/appStoreVersions",
        **{"filter[platform]": "IOS", "filter[appStoreState]": state},
    )
    versions = []
    for resource in payload:
        attrs = _attributes(resource)
        version = attrs.get("versionString")
        if not isinstance(version, str):
            raise TrainError("App Store version has no version string")
        versions.append(IOSVersion(_resource_id(resource), version, str(attrs.get("appStoreState"))))
    return versions


def ios_prerelease_versions(asc: ASCCall) -> list[str]:
    payload = _asc_list(asc, "/v1/preReleaseVersions", **{"filter[app]": APP_ID, "filter[platform]": "IOS"})
    versions = []
    for resource in payload:
        attrs = _attributes(resource)
        if attrs.get("platform") not in (None, "IOS"):
            continue
        version = strict_version(attrs.get("version"))
        if version:
            versions.append(version)
    return versions


def ios_valid_builds(asc: ASCCall, version: str) -> list[tuple[int, str]]:
    payload = _asc_list(
        asc, "/v1/builds",
        **{
            "filter[app]": APP_ID,
            "filter[preReleaseVersion.platform]": "IOS",
            "filter[preReleaseVersion.version]": version,
            "filter[processingState]": "VALID",
            "filter[expired]": "false",
        },
    )
    builds = []
    for resource in payload:
        attrs = _attributes(resource)
        number = attrs.get("version")
        if not isinstance(number, str) or not promote.BUILD_RE.fullmatch(number):
            raise TrainError(f"TestFlight build for {version} has an invalid build number")
        if (attrs.get("processingState") != "VALID" or attrs.get("expired", False)
                or attrs.get("buildAudienceType") == "INTERNAL_ONLY"):
            continue
        builds.append((int(number), _resource_id(resource)))
    return builds


def ios_candidate(asc: ASCCall, live_version: str) -> IOSCandidate | None:
    """Newest valid TestFlight build of the highest marketing version newer than the live one."""
    live = promote.version_parts(live_version)
    newer = sorted(
        {v for v in ios_prerelease_versions(asc) if promote.version_parts(v) > live},
        key=promote.version_parts,
        reverse=True,
    )
    for version in newer:
        builds = ios_valid_builds(asc, version)
        if builds:
            number, build_id = max(builds)
            return IOSCandidate(build_id, version, number)
        log(f"TestFlight {version} has no processed build yet; looking at the next version")
    return None


def ios_attached_build_numbers(asc: ASCCall, version: str) -> list[int]:
    """Build numbers attached to the App Store version(s) named `version`, in any state."""
    rows = _asc_list(
        asc, f"/v1/apps/{APP_ID}/appStoreVersions", **{"filter[platform]": "IOS", "filter[versionString]": version}
    )
    numbers = []
    for row in rows:
        attached = _asc_get(asc, f"/v1/appStoreVersions/{_resource_id(row)}/build", optional=True)
        if attached is None:
            continue
        number = _attributes(attached).get("version")
        if not isinstance(number, str) or not promote.BUILD_RE.fullmatch(number):
            raise TrainError(f"App Store version {version} has an unreadable attached build")
        numbers.append(int(number))
    return numbers


def ios_production_candidate(asc: ASCCall, live_version: str) -> IOSCandidate | None:
    """The build the production train may submit: the newest beta-soaked build of the candidate version.

    Internal builds land every few hours and only one a day is promoted to the external beta group, so
    the newest processed build is rarely the one that soaked. Requiring it deadlocks the train behind
    every later internal build. Pick the newest build whose exact soak evidence is ready instead.

    The newest build stays the candidate, so the run reports the wait on it and submits nothing, when
    no build is ready, when any newer build's evidence is unreadable, or when the App Store version
    already carries a build newer than the soaked one (a replacement that was submitted before).
    """
    newest = ios_candidate(asc, live_version)
    if newest is None:
        return None
    builds = sorted(ios_valid_builds(asc, newest.version), reverse=True)
    scanned_builds = builds[:IOS_SOAK_SCAN_BUILDS]
    for number, build_id in scanned_builds:
        status, reason = ios_build_beta_soak(build_id)
        if status == SOAK_WAITING:
            continue
        if status != SOAK_READY:
            log(f"iOS {newest.version} ({number}): {reason}; keeping the newest build as the candidate")
            return newest
        if number == newest.build_number:
            return newest
        try:
            attached = ios_attached_build_numbers(asc, newest.version)
        except (TrainError, KeyError, TypeError, ValueError) as exc:
            log(f"iOS {newest.version}: attached App Store build is unreadable ({exc}); keeping the newest build")
            return newest
        if any(prior > number for prior in attached):
            log(
                f"iOS {newest.version} already carries build {max(attached)}, newer than beta-soaked {number}; "
                "keeping the newest build as the candidate"
            )
            return newest
        log(
            f"iOS candidate {newest.version} ({number}) is the newest beta-soaked build ({reason}); "
            f"newer internal build {newest.build_number} has not soaked"
        )
        return IOSCandidate(build_id, newest.version, number)
    if len(builds) > len(scanned_builds):
        log(
            f"iOS {newest.version}: no beta-soaked build among the newest {len(scanned_builds)} builds "
            f"(oldest scanned: {scanned_builds[-1][0]}). Older builds were not checked."
        )
    return newest


def ios_build_version_id(asc: ASCCall, build_id: str) -> str | None:
    """App Store version the build is attached to, or None when it was never submitted."""
    payload = _asc_get(asc, f"/v1/builds/{build_id}/appStoreVersion", optional=True)
    if payload is None:
        return None
    return _resource_id(payload)


def fetch_ios_state(asc: ASCCall, *, soaked_candidate: bool = True) -> IOSState:
    live_versions = ios_versions_in_state(asc, LIVE_STATE)
    live_version = newest_version(v.version for v in live_versions)
    if live_version is None:
        raise TrainError("App Store Connect reports no live (READY_FOR_SALE) iOS version")
    in_flight = tuple(v for state in IN_FLIGHT_STATES for v in ios_versions_in_state(asc, state))
    pending = tuple(ios_versions_in_state(asc, PENDING_STATE))
    # The rollout watch never submits: it keeps the plain newest build and skips the soak reads.
    candidate = ios_production_candidate(asc, live_version) if soaked_candidate else ios_candidate(asc, live_version)
    candidate_version_id = ios_build_version_id(asc, candidate.build_id) if candidate and pending else None
    return IOSState(live_version, in_flight, pending, candidate, candidate_version_id)


def ios_phased_release(live_version_id: str) -> dict[str, object] | None:
    """The live version's phased-release resource, or None when it has none.

    Reads GET /v1/appStoreVersions/{id}/appStoreVersionPhasedRelease over the
    REST+JWT surface the CLI lacks. A 404 means the live
    version has no phased release at all (released before this posture or
    fully finished); so does a 200 whose `data` is null,
    which is how Apple actually answers for a version released without one. Any other lookup failure fails
    closed: a brake this train cannot read is a brake it must respect.
    """
    try:
        data = _asc_get(_asc_rest_json, f"/v1/appStoreVersions/{live_version_id}/appStoreVersionPhasedRelease", optional=True)
    except TrainError as exc:
        raise TrainError(f"App Store Connect phased-release lookup failed for {live_version_id}: {exc}") from exc
    if data is not None and not isinstance(data, dict):
        raise TrainError(f"App Store Connect phased-release lookup returned an invalid resource for {live_version_id}")
    return data


def ios_version_build(version_id: str) -> dict[str, object] | None:
    """The exact build resource attached to an App Store version, or None.

    Reads GET /v1/appStoreVersions/{id}/build. The capture-health hold judges
    the exact store build, never a same-version TestFlight sibling; an
    unreadable build returns None, and the hold then fails closed.
    """
    try:
        data = _asc_get(_asc_rest_json, f"/v1/appStoreVersions/{version_id}/build", optional=True)
        number = _attributes(data).get("version") if isinstance(data, dict) else None
    except Exception as exc:  # noqa: BLE001 - any failure, including a malformed body, means "unknown build", which holds
        log(f"App Store Connect build lookup failed for {version_id}: {exc}")
        return None
    if not isinstance(number, (str, int)) or not str(number).isdigit():
        return None
    return data if isinstance(data.get("id"), str) and data["id"] else None


def ios_version_build_number(version_id: str) -> str | None:
    build = ios_version_build(version_id)
    return str(_attributes(build)["version"]) if build else None


def ios_phased_release_paused(live_version_id: str) -> bool:
    """Whether the live version's phased rollout is PAUSED (the operator brake)."""
    phased = ios_phased_release(live_version_id)
    if phased is None:
        return False
    state = _attributes(phased).get("phasedReleaseState")
    if state not in ("ACTIVE", "COMPLETE", "PAUSED"):
        raise TrainError(f"unreadable live phased rollout state: {state}")
    return state == "PAUSED"


def _phased_started_at(phased: dict[str, object]) -> datetime:
    started = _attributes(phased).get("startDate")
    if not isinstance(started, str) or not started.endswith("Z"):
        raise TrainError(f"phased release has no readable startDate: {started!r}")
    return datetime.strptime(started, "%Y-%m-%dT%H:%M:%S%z")


def _patch_phased_release(live_version_id: str, target_state: str) -> None:
    """PATCH the live version's phased rollout to target_state (COMPLETE or PAUSED) and read back."""
    phased = ios_phased_release(live_version_id)
    if phased is None or not isinstance(phased.get("id"), str):
        raise TrainError(f"App Store Connect phased release for {live_version_id} has no readable id")
    current = _attributes(phased).get("phasedReleaseState")
    if current == target_state:
        return
    if current != "ACTIVE":
        raise TrainError(f"phased rollout for {live_version_id} changed to {current}; leaving it in place")
    phased_id = phased["id"]
    status, payload = _asc_rest_json(
        "PATCH",
        f"/v1/appStoreVersionPhasedReleases/{phased_id}",
        {"data": {"type": "appStoreVersionPhasedReleases", "id": phased_id,
                  "attributes": {"phasedReleaseState": target_state}}},
    )
    if status != 200:
        raise TrainError(f"App Store Connect phased-release {target_state} failed for {live_version_id}: HTTP {status}")
    data = payload.get("data")
    state = _attributes(data).get("phasedReleaseState") if isinstance(data, dict) else None
    if state != target_state:
        raise TrainError(
            f"phased-release {target_state} for {live_version_id} read back state {state!r}, not {target_state}"
        )


def _complete_phased_release(live_version_id: str) -> None:
    """Release to everyone: PATCH the live version's phased rollout to COMPLETE."""
    _patch_phased_release(live_version_id, "COMPLETE")


def _pause_phased_release(live_version_id: str) -> None:
    """Auto-brake: PATCH the live version's phased rollout to PAUSED on confirmed health breach."""
    _patch_phased_release(live_version_id, "PAUSED")


def ios_submit_during_phase(live_version: str, live_build: str | None, candidate_version: str) -> bool:
    """Whether IOS_SUBMIT_DURING_PHASE (`live X.Y.Z/build>candidate X.Y.Z`) names exactly this pair."""
    raw = os.environ.get("IOS_SUBMIT_DURING_PHASE", "").strip()
    if not raw:
        return False
    live, _, candidate = raw.partition(">")
    if PIN_RE.fullmatch(live) is None or strict_version(candidate) is None:
        log(f"IOS_SUBMIT_DURING_PHASE must be X.Y.Z/build>X.Y.Z (got {raw!r}); no exception")
        return False
    if raw != f"{live_version}/{live_build}>{candidate_version}":
        log(f"IOS_SUBMIT_DURING_PHASE {raw} is not {live_version}/{live_build}>{candidate_version}; no exception")
        return False
    return True


def ios_phased_release_action(
    live_version_id: str, *, now: datetime | None = None, submit_during_phase: bool = False,
    replace_paused: bool = False,
) -> tuple[str, str]:
    """Return (action, reason) for the live iOS phased rollout: complete | pause | hold | none | leave | replace.

    `replace` admits a pinned successor without evaluating or changing the paused rollout.
    `leave` exists only for submit_during_phase: nothing but the rollout's age holds, so the caller
    may submit the next version for review and must not touch the rollout.

    Confirmed crashes or capture loss pause immediately. A health HOLD at the jump window
    leaves Apple's native phased rollout active. Resumption is operator-owned.
    """
    now = now or datetime.now(timezone.utc)
    try:
        phased = ios_phased_release(live_version_id)
    except TrainError as exc:
        return "hold", str(exc)
    if phased is None:
        return "none", "no phased release"
    attrs = _attributes(phased)
    state = str(attrs.get("phasedReleaseState"))
    if state == "PAUSED":
        if replace_paused:
            return "replace", "phased rollout is PAUSED; IOS_SUBMIT_DURING_PHASE allows the pinned successor"
        return "hold", "phased rollout is PAUSED — the operator brake"
    if state != "ACTIVE":
        return ("none" if state == "COMPLETE" else "hold"), f"phased rollout is {state}, not ACTIVE"
    build_num = ios_version_build_number(live_version_id)
    verdict = evaluate_rollout_health("ios", build=build_num, stage="hop")
    if verdict.should_halt:
        return "pause", f"AUTO-PAUSE health breach: {verdict.summary}"
    try:
        started = _phased_started_at(phased)
    except TrainError as exc:
        return "hold", str(exc)
    age_hours = (now - started).total_seconds() / 3600
    if age_hours < IOS_PHASED_JUMP_HOURS:
        reason = f"phased rollout is {age_hours:.1f}h old (< {IOS_PHASED_JUMP_HOURS:g}h observation window)"
        if not submit_during_phase:
            return "hold", reason
        if verdict.should_hold:
            return "hold", f"{reason}; {verdict.summary}"
        return "leave", f"{reason}; IOS_SUBMIT_DURING_PHASE allows this submission"
    if hop_held(verdict, age_hours):
        return "hold", f"phased jump held at {age_hours:.1f}h: {verdict.summary}"
    return "complete", f"phased rollout is {age_hours:.1f}h old; releasing to everyone"


def _asc_rest_json(method: str, path: str, body: dict[str, object] | None = None) -> tuple[int, dict[str, object]]:
    """Direct App Store Connect REST JSON helper using the signed ES256 JWT."""
    token = _asc_rest_token()
    if path.startswith("/v1/"):
        url = f"https://api.appstoreconnect.apple.com{path}"
    elif path.startswith("https://api.appstoreconnect.apple.com/v1/"):
        url = path
    else:
        raise TrainError("App Store Connect request is outside the ASC API")
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Authorization": f"Bearer {token}"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw = response.read().decode("utf-8", errors="replace")
            payload = json.loads(raw) if raw.strip() else {}
            if not isinstance(payload, dict):
                raise TrainError(f"App Store Connect REST {method} {path} returned a non-object response")
            return response.status, payload
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        try:
            payload = json.loads(raw) if raw.strip() else {}
        except ValueError:
            payload = {"raw": raw[:300]}
        return exc.code, payload if isinstance(payload, dict) else {}
    except (OSError, ValueError) as exc:
        raise TrainError(f"App Store Connect REST {method} {path} failed: {exc}") from exc


def newest_ios_testflight_build(asc: ASCCall) -> IOSCandidate | None:
    """Newest processed (VALID, not expired) TestFlight build across all pre-release versions."""
    versions = sorted(set(ios_prerelease_versions(asc)), key=promote.version_parts, reverse=True)
    for version in versions:
        builds = ios_valid_builds(asc, version)
        if builds:
            number, build_id = max(builds)
            return IOSCandidate(build_id, version, number)
    return None


def ios_external_beta_group(rest_call, name: str) -> str:
    rows = _asc_list(rest_call, "/v1/betaGroups", **{"filter[app]": APP_ID, "filter[name]": name})
    groups = [group for group in rows if _attributes(group).get("name") == name]
    if len(groups) != 1 or _attributes(groups[0]).get("isInternalGroup") is not False:
        raise TrainError(f"expected exactly one external TestFlight group named {name!r}")
    return _resource_id(groups[0])


def ios_beta_readback(rest_call, build_id: str, group_id: str) -> tuple[bool, bool, str, object]:
    status, payload = rest_call(
        "GET",
        f"/v1/builds/{urllib.parse.quote(build_id, safe='')}?include=betaGroups,buildBetaDetail&limit%5BbetaGroups%5D=50",
    )
    if status != 200:
        raise TrainError(f"App Store Connect beta build readback failed: HTTP {status}")
    build = payload["data"]
    if _resource_id(build) != build_id:
        raise TrainError("App Store Connect did not return the requested beta build")
    relationships = build["relationships"]
    groups = relationships["betaGroups"]
    members = groups["data"]
    if not isinstance(members, list):
        raise TrainError("App Store Connect beta group membership is unreadable")
    member = any(group["id"] == group_id for group in members)
    attrs = _attributes(build)
    if attrs.get("expired") is True or attrs.get("processingState") not in (None, "VALID"):
        return member, False, "beta build is expired or unprocessed", None
    if not member:
        # A truncated relationship list cannot establish removal.
        total = (groups.get("meta") or {}).get("paging", {}).get("total", len(members))
        if (groups.get("links") or {}).get("next") or total > len(members) or len(members) >= 50:
            raise TrainError("App Store Connect beta group membership is incomplete")
        return False, False, "exact build is absent from the external beta group", None
    detail_id = relationships["buildBetaDetail"]["data"]["id"]
    external_state = next(
        (
            _attributes(detail).get("externalBuildState")
            for detail in payload.get("included", [])
            if detail.get("type") == "buildBetaDetails" and detail.get("id") == detail_id
        ),
        None,
    )
    if not isinstance(external_state, str) or attrs.get("expired") is not False or attrs.get("processingState") != "VALID":
        raise TrainError("App Store Connect exact-build installability readback is incomplete")
    if external_state != "IN_BETA_TESTING":
        return True, False, f"external beta state {external_state} is not installable", None
    return True, True, "external beta is installable", attrs.get("uploadedDate")


def _asc_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return timestamp if timestamp.tzinfo is not None else None


BETA_READBACK_ERRORS = (
    TrainError, release_health.ReleaseHealthError, testflight.CanaryError,
    OSError, KeyError, ValueError, TypeError, AttributeError,
)


def ios_build_beta_soak(build_id: str, *, now: datetime | None = None) -> tuple[str, str]:
    """Exact-build beta soak status and its reason.

    SOAK_WAITING is a build that is readable and simply not there yet: outside the external group,
    not installable, or younger than the soak. Anything that cannot be read is SOAK_UNREADABLE.
    """
    now = now or datetime.now(timezone.utc)
    try:
        group_id = ios_external_beta_group(_asc_rest_json, IOS_PUBLIC_BETA_GROUP)
        _, installable, reason, uploaded = ios_beta_readback(_asc_rest_json, build_id, group_id)
        if not installable:
            return SOAK_WAITING, reason
        uploaded_at = _asc_timestamp(uploaded)
        if uploaded_at is None:
            return SOAK_UNREADABLE, "missing or unreadable ASC uploadedDate"
        review = _asc_get(_asc_rest_json, f"/v1/builds/{build_id}/betaAppReviewSubmission", optional=True)
        start = uploaded_at
        if review is not None:
            review_attrs = _attributes(review)
            submitted = review_attrs.get("submittedDate")
            # A later build of a version Apple already approved for beta carries the approval with a
            # null submittedDate: nothing was submitted for it, so its upload dates the soak.
            if not (submitted is None and review_attrs.get("betaReviewState") == "APPROVED"):
                submitted_at = _asc_timestamp(submitted)
                if submitted_at is None:
                    return SOAK_UNREADABLE, "missing or unreadable ASC Beta App Review submittedDate"
                start = max(start, submitted_at)
        age = now - start
        if age < timedelta(0):
            return SOAK_UNREADABLE, "ASC beta timestamp is in the future"
        hours = age.total_seconds() / 3600
        ready = age >= timedelta(hours=IOS_BETA_MIN_SOAK_HOURS)
        return (SOAK_READY if ready else SOAK_WAITING), f"ASC beta age {hours:.1f}h / {IOS_BETA_MIN_SOAK_HOURS:g}h"
    except BETA_READBACK_ERRORS as exc:
        return SOAK_UNREADABLE, f"beta soak evidence unavailable: {exc}"


def ios_build_beta_soak_ready(build_id: str, *, now: datetime | None = None) -> tuple[bool, str]:
    status, reason = ios_build_beta_soak(build_id, now=now)
    return status == SOAK_READY, reason


def ios_review_sampling_builds(rest_call) -> list[str]:
    def request(path):
        status, payload = rest_call("GET", f"/v1/{path}")
        if status != 200:
            raise TrainError(f"App Store Connect review builds lookup failed: HTTP {status}")
        return payload

    versions = testflight.versions(request, APP_ID, appStoreState=",".join((*IN_FLIGHT_STATES, PENDING_STATE)))
    builds = []
    for version, build in versions:
        if build is None:
            raise TrainError(f"App Store Connect review build for {_resource_id(version)} is unreadable")
        builds.append(str(_attributes(build)["version"]))
    return builds


def ios_beta_group_sampling_builds(rest_call, group_id: str) -> list[str]:
    """Exact build numbers still installable in the external beta group.

    Beta membership only. Never pass this list to PostHog canaryBuilds: it keeps
    every unexpired build for 90 days, including builds already at 100% on the
    App Store, and once exempted the whole installed iOS base from the 2%
    sampler (SCA-3665). A truncated or unreadable listing fails closed (the
    caller holds).
    """
    # Expired builds stay listed in the group (the public group has hundreds),
    # so follow pagination up to a hard cap; an unfinished listing holds.
    path = (
        f"/v1/betaGroups/{urllib.parse.quote(group_id, safe='')}/builds"
        "?limit=200&fields%5Bbuilds%5D=version,expired,processingState"
    )
    builds = []
    for _ in range(IOS_BETA_GROUP_BUILD_PAGES):
        status, payload = rest_call("GET", path)
        if status != 200:
            raise TrainError(f"App Store Connect beta group builds lookup failed: HTTP {status}")
        for build in payload["data"]:
            attrs = _attributes(build)
            if attrs.get("expired") is False and attrs.get("processingState") == "VALID":
                builds.append(str(attrs["version"]))
        path = (payload.get("links") or {}).get("next")
        if not path:
            return builds
        if not str(path).startswith("https://api.appstoreconnect.apple.com/"):
            raise TrainError("App Store Connect beta group builds pagination link is not an ASC URL")
    raise TrainError(
        f"App Store Connect beta group builds listing exceeds {IOS_BETA_GROUP_BUILD_PAGES} pages"
    )


# External beta states in which a new Beta App Review submission is redundant:
# Apple answers 422 (e.g. INVALID_QC_STATE) because the build is already
# approved, in review or installable (later builds of an approved version are
# often auto-approved).
_BETA_REVIEW_SETTLED_STATES = frozenset({"WAITING_FOR_BETA_REVIEW", "IN_BETA_REVIEW"}) | frozenset(testflight.APPROVED)


def _beta_review_already_settled(rest_call, status: int, build_id: str) -> str | None:
    """On a 422, return the build's settled external beta state, else None."""
    if status != 422:
        return None
    detail_status, payload = rest_call(
        "GET", f"/v1/builds/{urllib.parse.quote(build_id, safe='')}/buildBetaDetail"
    )
    if detail_status != 200 or not isinstance(payload, dict):
        return None
    detail = payload.get("data")
    attrs = detail.get("attributes") if isinstance(detail, dict) else None
    state = attrs.get("externalBuildState") if isinstance(attrs, dict) else None
    return state if state in _BETA_REVIEW_SETTLED_STATES else None


def _another_beta_build_in_review(status: int, payload: object) -> bool:
    """Apple allows one Beta App Review at a time per app; this is a wait, not a fault."""
    if status != 422 or not isinstance(payload, dict):
        return False
    return any(
        isinstance(err, dict) and err.get("code") == "ENTITY_UNPROCESSABLE.ANOTHER_BUILD_IN_REVIEW"
        for err in payload.get("errors") or []
    )


def promote_ios_beta(
    *,
    dry_run: bool,
    group_name: str | None = None,
    asc: ASCCall = _asc_rest_json,
    rest_call: Callable[..., tuple[int, dict[str, object]]] = _asc_rest_json,
    exact: IOSCandidate | None = None,
) -> str:
    """Auto-promote the exact newest processed iOS build NEWER than live to the external beta group.

    Never selects or re-adds the 100%-rolled-out live App Store build to
    PostHog canaryBuilds (F5); when no build is newer than live, prunes any
    completed live build from PostHog canaryBuilds back to 2% sampling.
    """
    target_group = (group_name or os.environ.get("TRAIN_IOS_BETA_GROUP") or IOS_PUBLIC_BETA_GROUP).strip()
    if not target_group:
        raise TrainError("iOS public beta group name is required")
    _asc_credentials()

    live_versions = ios_versions_in_state(asc, LIVE_STATE)
    live_ver = newest_version(v.version for v in live_versions)

    candidate = exact or (ios_candidate(asc, live_ver) if live_ver else newest_ios_testflight_build(asc))
    try:
        canary_set = ios_review_sampling_builds(rest_call)
        if live_ver is not None:
            live_id = next(v.id for v in live_versions if v.version == live_ver)
            phased = ios_phased_release(live_id)
            if phased and _attributes(phased).get("phasedReleaseState") in ("ACTIVE", "PAUSED"):
                live_build = ios_version_build_number(live_id)
                if live_build is None:
                    raise TrainError("exact build for active or paused iOS release is unreadable")
                canary_set.append(live_build)
    except BETA_READBACK_ERRORS as exc:
        return f"ios-beta=hold (cannot reconcile iOS sampling: {exc})"
    if candidate is None:
        if not _sync_canary_builds(canary_set, platform="ios", dry_run=dry_run):
            return "ios-beta=hold (PostHog sampling reconciliation failed)"
        return f"ios-beta=nothing (no processed TestFlight build newer than live {live_ver or 'none'})"

    try:
        group_id = ios_external_beta_group(rest_call, target_group)
        already, installable, reason, _ = ios_beta_readback(rest_call, candidate.build_id, group_id)
    except BETA_READBACK_ERRORS as exc:
        return f"ios-beta=hold (beta readback unavailable: {exc})"
    log(f"iOS beta {candidate.build_number}: {reason}")
    canary_set.append(str(candidate.build_number))
    if not _sync_canary_builds(canary_set, platform="ios", dry_run=dry_run):
        return f"ios-beta=hold (unverified PostHog sampling for {candidate.build_number})"
    if already:
        if not dry_run and not installable:
            # Retry Beta App Review submission in case a prior run assigned the group
            # but failed before the review submission succeeded (409 = already submitted).
            rev_status, rev_payload = rest_call(
                "POST",
                "/v1/betaAppReviewSubmissions",
                {
                    "data": {
                        "type": "betaAppReviewSubmissions",
                        "relationships": {"build": {"data": {"type": "builds", "id": candidate.build_id}}},
                    }
                },
            )
            if _another_beta_build_in_review(rev_status, rev_payload):
                log(f"iOS beta {candidate.build_number}: another build is in Beta App Review; retrying next run")
                return (
                    f"ios-beta=waiting-review {candidate.version} ({candidate.build_number}) -> {target_group} "
                    "(another build is in Beta App Review)"
                )
            settled = _beta_review_already_settled(rest_call, rev_status, candidate.build_id)
            if settled:
                log(f"iOS beta {candidate.build_number}: Beta App Review already settled ({settled})")
            elif rev_status not in (200, 201, 409):
                raise TrainError(
                    f"App Store Connect betaAppReviewSubmissions failed for already-assigned build "
                    f"{candidate.build_number}: HTTP {rev_status} {rev_payload}"
                )
        log(f"iOS beta group {target_group!r} already has build {candidate.version} ({candidate.build_number})")
        return f"ios-beta=already-assigned {candidate.version} ({candidate.build_number}) -> {target_group}"

    if dry_run:
        log(f"DRY RUN: would assign build {candidate.version} ({candidate.build_number}) to {target_group!r}")
        return f"ios-beta=dry-run:promote {candidate.version} ({candidate.build_number}) -> {target_group}"

    # Ensure What's New is present for en-US before Beta App Review (409 = already present; F9).
    loc_status, loc_payload = rest_call(
        "POST",
        "/v1/betaBuildLocalizations",
        {
            "data": {
                "type": "betaBuildLocalizations",
                "attributes": {"locale": "en-US", "whatsNew": "Latest beta fixes and improvements."},
                "relationships": {"build": {"data": {"type": "builds", "id": candidate.build_id}}},
            }
        },
    )
    if loc_status not in (200, 201, 409):
        log(f"WARN: betaBuildLocalizations POST returned HTTP {loc_status}: {loc_payload}")

    status, add_payload = rest_call(
        "POST",
        f"/v1/betaGroups/{group_id}/relationships/builds",
        {"data": [{"type": "builds", "id": candidate.build_id}]},
    )
    if status not in (200, 204):
        raise TrainError(
            f"App Store Connect failed to add build {candidate.build_number} to {target_group!r}: HTTP {status} {add_payload}"
        )

    # Submit for external Beta App Review (409 = already submitted/approved for this version).
    rev_status, rev_payload = rest_call(
        "POST",
        "/v1/betaAppReviewSubmissions",
        {
            "data": {
                "type": "betaAppReviewSubmissions",
                "relationships": {"build": {"data": {"type": "builds", "id": candidate.build_id}}},
            }
        },
    )
    if _another_beta_build_in_review(rev_status, rev_payload):
        # The build is assigned; the next run's already-assigned path retries
        # the submission once Apple finishes the other review.
        log(f"assigned iOS {candidate.version} ({candidate.build_number}) to {target_group!r}; "
            "another build is in Beta App Review, submission retries next run")
        return (
            f"ios-beta=waiting-review {candidate.version} ({candidate.build_number}) -> {target_group} "
            "(assigned; another build is in Beta App Review)"
        )
    settled = _beta_review_already_settled(rest_call, rev_status, candidate.build_id)
    if settled:
        log(f"iOS beta {candidate.build_number}: Beta App Review already settled ({settled})")
        rev_status = 409
    elif rev_status not in (200, 201, 409):
        raise TrainError(
            f"App Store Connect betaAppReviewSubmissions failed for build {candidate.build_number}: HTTP {rev_status} {rev_payload}"
        )

    try:
        _, _, reason, _ = ios_beta_readback(rest_call, candidate.build_id, group_id)
        log(f"iOS beta {candidate.build_number}: {reason}")
    except BETA_READBACK_ERRORS as exc:
        log(f"iOS beta {candidate.build_number}: beta readback unavailable after promotion ({exc})")
    review_note = "submitted for Beta App Review" if rev_status in (200, 201) else "already in/past Beta App Review"
    log(f"promoted iOS {candidate.version} ({candidate.build_number}) to {target_group!r} ({review_note})")
    return f"ios-beta=promoted {candidate.version} ({candidate.build_number}) -> {target_group} ({review_note})"


def _release_approved_version(version_id: str, version: str) -> None:
    """Developer-release an approved-but-unreleased (PENDING_DEVELOPER_RELEASE) version.

    POST /v1/appStoreVersionReleaseRequests ("manually release an approved
    version"; verified live 2026-10-17 on 1.0.564 after its COMPLETE review
    submission had blocked every cancel-based path). Apple documents this as
    irrevocable, so it is only called when the phased rollout is confirmed
    attached (day 1 = 1% exposure) — the brake stays available after release.
    """
    status, _ = _asc_rest_json(
        "POST", "/v1/appStoreVersionReleaseRequests",
        {"data": {"type": "appStoreVersionReleaseRequests",
                  "relationships": {"appStoreVersion": testflight.relationship("appStoreVersions", version_id)}}},
    )
    if status != 201:
        raise TrainError(f"App Store Connect release request failed for {version}: HTTP {status}")


def _attach_phased_release(version_id: str, *, asc: ASCCall = _asc_rest_json) -> None:
    """Enable the automatic phased rollout on a not-yet-released version (day 1 = 1%)."""
    status, _ = asc(
        "POST", "/v1/appStoreVersionPhasedReleases",
        {"data": {"type": "appStoreVersionPhasedReleases",
                  "relationships": {"appStoreVersion": testflight.relationship("appStoreVersions", version_id)}}},
    )
    if status != 201:
        raise TrainError(f"App Store Connect phased-release create failed for {version_id}: HTTP {status}")


def ios_live_locales(asc: ASCCall, live_version_id: str) -> list[str]:
    payload = _asc_list(asc, f"/v1/appStoreVersions/{live_version_id}/appStoreVersionLocalizations")
    locales = []
    for resource in payload:
        locale = _attributes(resource).get("locale")
        if not isinstance(locale, str) or not locale:
            raise TrainError("App Store localization has no locale")
        locales.append(locale)
    if not locales:
        raise TrainError("the live App Store version has no localizations")
    return sorted(set(locales))


_PEM_BLOCK = re.compile(r"-----BEGIN ([A-Z ]+)-----(.*?)-----END \1-----", re.DOTALL)


def _normalize_pem(raw: str) -> str:
    """Rebuild a well-formed PEM from the key text CI hands us.

    Codemagic's publishing CLI accepts the integration key in shapes neither
    cryptography nor `openssl dgst` will parse: newlines escaped as a literal
    backslash-n, folded to spaces, surrounding quotes, or a bare base64 body
    with no armor. Re-armor whatever is there as 64-column PKCS#8 PEM.
    """
    text = raw.strip().strip("\"'").replace("\\r\\n", "\n").replace("\\n", "\n").replace("\r\n", "\n")
    match = _PEM_BLOCK.search(text)
    if match is None:
        # A whole .p8 file base64-encoded once more (a common way to store it in CI).
        try:
            decoded = base64.b64decode(re.sub(r"\s+", "", text), validate=True).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            decoded = ""
        if "-----BEGIN" in decoded:
            return _normalize_pem(decoded)
    label, body = (match.group(1), match.group(2)) if match else ("PRIVATE KEY", text)
    body = re.sub(r"\s+", "", body)
    if not body or not re.fullmatch(r"[A-Za-z0-9+/=]+", body):
        raise TrainError("App Store Connect private key is not PEM or base64 (shape: " + _pem_shape(raw) + ")")
    lines = [body[i : i + 64] for i in range(0, len(body), 64)]
    return f"-----BEGIN {label}-----\n" + "\n".join(lines) + f"\n-----END {label}-----\n"


def _resolve_key_ref(raw: str, *, seen: frozenset[str] = frozenset()) -> str:
    """Follow a Codemagic CLI key reference to the key itself.

    The codemagic_v4 integration sets APP_STORE_CONNECT_PRIVATE_KEY to a
    reference, not key text: `@file:<path>` or `@env:<VAR>` (the convention of
    codemagic-cli-tools, which the publishing step resolves). Seen live
    2026-10-15 as a 72-character single-line value.
    """
    value = raw.strip()
    if value.startswith("@file:"):
        path = os.path.expanduser(value[len("@file:") :])
        try:
            with open(path, encoding="utf-8") as handle:
                return handle.read()
        except (OSError, ValueError) as exc:
            raise TrainError(f"App Store Connect key reference @file: is unreadable ({type(exc).__name__})") from exc
    if value.startswith("@env:"):
        name = value[len("@env:") :]
        if name in seen:
            raise TrainError("App Store Connect key reference @env: is cyclic")
        resolved = os.environ.get(name, "")
        if not resolved:
            raise TrainError(f"App Store Connect key reference @env:{name} is empty")
        return _resolve_key_ref(resolved, seen=seen | {name})
    return raw


def _pem_shape(raw: str) -> str:
    """Non-secret description of the key text, for a diagnosable failure line."""
    armored = "-----BEGIN" in raw
    newlines = raw.count(chr(10))
    escaped = raw.count(chr(92) + "n")
    quoted = raw[:1] in ('"', "'")
    ref = next((scheme for scheme in ("@file", "@env") if raw.strip().startswith(scheme + ":")), "none")
    return (
        f"len={len(raw)} ref={ref} armored={armored} newlines={newlines} "
        f"escaped_newlines={escaped} quoted={quoted}"
    )


def _asc_credentials() -> tuple[str, str, str]:
    credential_names = (
        "APP_STORE_CONNECT_ISSUER_ID", "APP_STORE_CONNECT_KEY_ID", "APP_STORE_CONNECT_PRIVATE_KEY",
    )
    issuer, key_id, pem = (os.environ.get(name, "") for name in credential_names)
    key_id = key_id or os.environ.get("APP_STORE_CONNECT_KEY_IDENTIFIER", "")
    for name, value in zip(credential_names, (issuer, key_id, pem)):
        if not value:
            raise TrainError(f"missing App Store Connect credential: {name}")
    return issuer, key_id, pem


def _asc_rest_token() -> str:
    """ES256 JWT for the App Store Connect REST API using OpenSSL on either runner."""
    issuer, key_id, raw_key = _asc_credentials()
    pem = _normalize_pem(_resolve_key_ref(raw_key))
    now = int(time.time())
    header = {"alg": "ES256", "kid": key_id, "typ": "JWT"}
    claims = {"iss": issuer, "iat": now, "exp": now + 1200, "aud": "appstoreconnect-v1"}
    encode = lambda obj: base64.urlsafe_b64encode(
        json.dumps(obj, separators=(",", ":")).encode()
    ).rstrip(b"=").decode()
    signing_input = f"{encode(header)}.{encode(claims)}"
    try:
        with tempfile.TemporaryDirectory() as directory:
            key_path = Path(directory) / "key.pem"
            key_path.write_text(pem, encoding="ascii")
            result = subprocess.run(
                ["openssl", "dgst", "-sha256", "-sign", str(key_path)],
                input=signing_input.encode(), capture_output=True, check=True, timeout=30,
            )
    except (subprocess.SubprocessError, OSError) as exc:
        raise TrainError(f"could not sign the App Store Connect REST token with openssl ({type(exc).__name__})") from exc
    r, sig_s = _der_ecdsa_sig_to_raw(result.stdout)
    return f"{signing_input}.{base64.urlsafe_b64encode(r + sig_s).rstrip(b'=').decode()}"


def _der_ecdsa_sig_to_raw(der: bytes) -> tuple[bytes, bytes]:
    """Convert a DER ECDSA signature to the 64-byte r||s raw form Apple's ES256 expects."""
    if len(der) < 8 or der[0] != 0x30:
        raise TrainError("unexpected DER signature shape")
    index = 2
    if der[index] != 0x02:
        raise TrainError("unexpected DER signature shape")
    r_len = der[index + 1]
    r = der[index + 2 : index + 2 + r_len]
    index += 2 + r_len
    if der[index] != 0x02:
        raise TrainError("unexpected DER signature shape")
    s_len = der[index + 1]
    s = der[index + 2 : index + 2 + s_len]
    # JWS raw form: both integers left-padded to exactly 32 bytes
    return r.rjust(32, b"\x00")[-32:], s.rjust(32, b"\x00")[-32:]


def _asc_write(asc, method: str, kind: str, *, resource_id: str = "", **fields) -> object:
    data = {"type": kind, **fields}
    path = f"/v1/{kind}"
    if resource_id:
        path += f"/{resource_id}"
        data["id"] = resource_id
    status, response = asc(method, path, {"data": data})
    expected = 201 if method == "POST" else 200
    if status != expected:
        codes = [
            str(err.get("code")) for err in (response.get("errors") or [])
            if isinstance(err, dict)
        ]
        raise TrainError(f"App Store Connect {method} {path}: HTTP {status} {', '.join(codes)}")
    return response.get("data")


def submit_ios_candidate(asc, candidate: IOSCandidate, notes: str, locales: Sequence[str], *, urgent: bool = False) -> str:
    """Prepare the exact iOS version and its brake, then submit its own review item."""
    # A submission receipt can re-hide even a clean urgent build. Apple must wait for admission.
    release_type = RELEASE_TYPE
    relationship = testflight.relationship
    versions = _asc_list(
        asc, f"/v1/apps/{APP_ID}/appStoreVersions",
        **{"filter[platform]": "IOS", "filter[versionString]": candidate.version},
    )
    if not versions:
        # ASC has a single editable iOS version. The former CLI reused an
        # older draft, which may be left behind by an interrupted submission.
        versions = _asc_list(
            asc, f"/v1/apps/{APP_ID}/appStoreVersions",
            **{"filter[platform]": "IOS", "filter[appStoreState]": ",".join(EDITABLE_IOS_STATES)},
        )
    if len(versions) > 1:
        raise TrainError("App Store Connect returned multiple possible iOS versions")
    if versions:
        version = versions[0]
        current = _attributes(version)
        version_string = strict_version(current.get("versionString"))
        if (
            version_string is None
            or promote.version_parts(version_string) > promote.version_parts(candidate.version)
            or current.get("appStoreState") not in EDITABLE_IOS_STATES
        ):
            raise TrainError(f"iOS {candidate.version} has no editable App Store version")
        version_id = _resource_id(version)
        attached = _asc_get(asc, f"/v1/appStoreVersions/{version_id}/build", optional=True)
        if (
            version_string != candidate.version
            or current.get("releaseType") != release_type
            or attached is None
            or _resource_id(attached) != candidate.build_id
        ):
            _asc_write(
                asc, "PATCH", "appStoreVersions", resource_id=version_id,
                attributes={"versionString": candidate.version, "releaseType": release_type},
                relationships={"build": relationship("builds", candidate.build_id)},
            )
    else:
        version_id = _resource_id(_asc_write(
            asc, "POST", "appStoreVersions",
            attributes={"platform": "IOS", "versionString": candidate.version, "releaseType": release_type},
            relationships={"app": relationship("apps", APP_ID), "build": relationship("builds", candidate.build_id)},
        ))

    localization_path = f"/v1/appStoreVersions/{version_id}/appStoreVersionLocalizations"
    existing = {_attributes(row).get("locale"): row for row in _asc_list(asc, localization_path)}
    for locale in sorted(set(locales)):
        row = existing.get(locale)
        if row is None:
            _asc_write(asc, "POST", "appStoreVersionLocalizations",
                       attributes={"locale": locale, "whatsNew": notes},
                       relationships={"appStoreVersion": relationship("appStoreVersions", version_id)})
        elif _attributes(row).get("whatsNew") != notes:
            _asc_write(asc, "PATCH", "appStoreVersionLocalizations",
                       resource_id=_resource_id(row), attributes={"whatsNew": notes})

    # A retry may reuse an editable version that already has a phase.
    # Never promise everyone-on-approval while that resource is attached.
    if urgent and _asc_get(asc, f"/v1/appStoreVersions/{version_id}/appStoreVersionPhasedRelease", optional=True) is not None:
        raise TrainError("urgent draft has a phased release attached; remove it in App Store Connect before retrying")

    # Recover an interrupted submission, and never confirm a draft containing
    # another version or app content the train did not admit.
    drafts = _asc_list(
        asc, f"/v1/apps/{APP_ID}/reviewSubmissions",
        **{"filter[platform]": "IOS", "filter[state]": "READY_FOR_REVIEW"},
    )
    if len(drafts) > 1:
        raise TrainError("App Store Connect returned multiple iOS review drafts")
    if drafts:
        submission_id = _resource_id(drafts[0])
    else:
        submission_id = _resource_id(_asc_write(
            asc, "POST", "reviewSubmissions", attributes={"platform": "IOS"},
            relationships={"app": relationship("apps", APP_ID)},
        ))
    items = _asc_list(asc, f"/v1/reviewSubmissions/{submission_id}/items", include="appStoreVersion")
    if any(
        (item.get("relationships") or {}).get("appStoreVersion", {}).get("data")
        != {"type": "appStoreVersions", "id": version_id}
        for item in items
    ):
        raise TrainError("App Store Connect iOS review draft contains unrelated items")
    if not items:
        _asc_write(asc, "POST", "reviewSubmissionItems",
                   relationships={"reviewSubmission": relationship("reviewSubmissions", submission_id),
                                  "appStoreVersion": relationship("appStoreVersions", version_id)})
    if ios_build_version_id(asc, candidate.build_id) != version_id:
        raise TrainError("the exact iOS candidate is no longer attached to its App Store version")
    _asc_write(asc, "PATCH", "reviewSubmissions", resource_id=submission_id, attributes={"submitted": True})
    return version_id


def wait_for_version_state(asc: ASCCall, version_id: str, expected: str) -> None:
    for _ in range(STATE_POLL_ATTEMPTS):
        state = str(_attributes(_asc_get(asc, f"/v1/appStoreVersions/{version_id}")).get("appStoreState"))
        if state == expected:
            return
        log(f"version {version_id} is {state}; waiting for {expected}")
        time.sleep(STATE_POLL_SECONDS)
    raise TrainError(f"App Store version {version_id} did not reach {expected}")


@cache
def _train_notes_directory() -> tempfile.TemporaryDirectory:
    # Retain the context until process exit; both stores can safely keep their paths.
    return tempfile.TemporaryDirectory(prefix="omi-train-notes-")


def ensure_release_notes(
    version: str, release_date: str, *, write: bool, since: Callable[[], datetime | None] | None = None,
    store: str | None = None, build: str | None = None,
) -> Path:
    """Prepare an isolated per-store delta, or use the explicit manual release workflow.

    Train snapshots never edit committed releases or consume fragments. Dry runs
    keep the existing read-only behavior and do not query a store's notes boundary.
    """
    spec = spec_from_file_location(
        "mobile_changelog", Path(__file__).resolve().parents[2] / ".github/scripts/mobile-changelog.py"
    )
    if spec is None or spec.loader is None:
        raise TrainError("mobile changelog tooling unavailable")
    changelog = module_from_spec(spec)
    spec.loader.exec_module(changelog)
    release_path = changelog.RELEASES_DIR / f"{version}.json"
    fragments = changelog.unreleased_fragment_paths()
    if not write:
        if not release_path.is_file() and not fragments:
            raise TrainError(f"no release notes for {version}: no releases/{version}.json and no unreleased fragments")
        return release_path
    try:
        if since is not None:
            if store not in ("ios", "android"):
                raise TrainError("a train notes snapshot requires its store")
            boundary = since()
            if boundary is None:
                log("the live version's notes date is unreadable; store notes fall back to the generic text")
            source = changelog.source_commit_for_build(version, build or "", store)
            if source is None:
                log("the candidate has no verified source tag; store notes fall back to the generic text")
            release = changelog.release_since(version, release_date, boundary, source_commit=source)
            release_path = Path(_train_notes_directory().name) / f"{store}-{version}.json"
            changelog.write_json(release_path, release)
            log(f"{store} notes contain {len(release['changes'])} change(s) merged after the live version's notes")
        else:
            changelog.collect(version, release_date)
    except changelog.ChangelogError as exc:
        raise TrainError(f"release notes for {version} are unavailable: {exc}") from exc
    return release_path


def _live_version_id(asc: ASCCall, state: IOSState) -> str:
    return next(v.id for v in ios_versions_in_state(asc, LIVE_STATE) if v.version == state.live_version)


def ios_live_notes_set_at(asc: ASCCall, live_version_id: str, live_version: str) -> datetime | None:
    """Use the live binary's source identity, not a later resubmission timestamp."""
    build = _asc_get(asc, f"/v1/appStoreVersions/{live_version_id}/build", optional=True)
    if build is None:
        return None
    number = _attributes(build).get("version")
    if not isinstance(number, str):
        return None
    spec = spec_from_file_location(
        "mobile_changelog", Path(__file__).resolve().parents[2] / ".github/scripts/mobile-changelog.py"
    )
    if spec is None or spec.loader is None:
        return None
    changelog = module_from_spec(spec)
    spec.loader.exec_module(changelog)
    return changelog.source_commit_time(changelog.source_commit_for_build(live_version, number, "ios"))


def _testflight_request(path: str, method: str = "GET", body: dict | None = None) -> dict:
    status, payload = _asc_rest_json(method, f"/v1/{path}", body)
    if status not in (200, 201, 204):
        raise testflight.CanaryError(f"{method} {path.split('?')[0]} returned HTTP {status}")
    return payload


def check_ios_replacement(candidate: IOSCandidate) -> None:
    """Preserve the attached binary unless Release records the blocking fix."""
    try:
        matches = list(testflight.versions(_testflight_request, APP_ID, versionString=candidate.version))
        if len(matches) > 1:
            raise TrainError(f"multiple iOS App Store versions match {candidate.version}")
        prior = matches[0][1] if matches else None
        if prior is None or _resource_id(prior) == candidate.build_id:
            return
        old_number = _attributes(prior)["version"]
    except (testflight.CanaryError, KeyError, TypeError, AttributeError) as exc:
        raise TrainError(f"cannot verify the current App Store build for {candidate.version}: {exc}") from exc
    reason = os.environ.get("TRAIN_IOS_REPLACEMENT_REASON", "").strip()
    if not reason:
        raise TrainError(
            f"iOS {candidate.version}/{old_number} is already attached. "
            "A release-blocking fix and its reason are required to replace it."
        )
    log("IOS_REPLACEMENT " + json.dumps({
        "previous": f"{candidate.version}/{old_number}",
        "replacement": f"{candidate.version}/{candidate.build_number}",
        "reason": reason,
    }))


def run_ios_canary(pin: StorePin, *, retry: bool = False) -> None:
    """A canary result is operator evidence and never grants App Store admission."""
    receipt = {
        "pin": f"{pin.version}/{pin.build}",
        "group": testflight.EVERYONE,
        "explicit_email_sent": False,
        "member": None,
        "external_state": None,
    }
    try:
        if retry:
            # The initial operator audit already checked the exact candidate.
            # Scheduled retries refresh the existing per-build regression check.
            verdict = evaluate_rollout_health("ios", build=pin.build, stage="admit", allow_override=False)
            if verdict.should_hold or verdict.should_halt:
                receipt.update(outcome="hold", reason=verdict.summary)
                return

        def current_build():
            # Read the current submitted or public version and its exact build
            # as a single App Store Connect snapshot. An upload alone can
            # neither become a canary nor displace the pinned App Store build.
            states = (*IN_FLIGHT_STATES, PENDING_STATE, LIVE_STATE)
            rows = list(testflight.versions(_testflight_request, APP_ID, appStoreState=",".join(states)))
            if not rows:
                return None
            version, build = max(rows, key=lambda row: promote.version_parts(_attributes(row[0])["versionString"]))
            if build is None or not pin.matches(_attributes(version)["versionString"], _attributes(build)["version"]):
                return None
            attrs = _attributes(build)
            if attrs.get("processingState") != "VALID" or attrs.get("expired") is not False:
                return None
            if PHASED_RELEASE:
                live = [row for row, _ in rows if _attributes(row)["appStoreState"] == LIVE_STATE]
                if live:
                    live_version = max(live, key=lambda row: promote.version_parts(_attributes(row)["versionString"]))
                    if ios_phased_release_paused(_resource_id(live_version)):
                        return None
            receipt.update(app_store_version_id=_resource_id(version), build_id=_resource_id(build))
            return build

        outcome, member, external_state = testflight.reconcile(_testflight_request, current_build)
        receipt.update(outcome=outcome, member=member, external_state=external_state)
    except (TrainError, testflight.CanaryError, KeyError, TypeError, AttributeError, ValueError) as exc:
        receipt.update(outcome="error", reason=str(exc))
    finally:
        log("IOS_TESTFLIGHT_CANARY " + json.dumps(receipt, sort_keys=True))


def run_ios(
    *,
    dry_run: bool,
    release_date: str,
    advance_only: bool = False,
    scoped_daily: bool = False,
    asc: ASCCall = _asc_rest_json,
) -> str:
    pin = store_pin("TRAIN_PIN_IOS")
    scoped_pin = _scoped_candidate_pin("TRAIN_PIN_IOS", pin, dry_run=dry_run) if scoped_daily else None
    _asc_credentials()
    declaration = os.environ.get("TRAIN_IOS_URGENT", "")
    urgent = bool(declaration)
    if urgent and (
        os.environ.get("TRAIN_PLATFORM") != "ios" or declaration not in URGENT_TYPES
        or not scoped_daily or scoped_pin is None or advance_only
    ):
        raise TrainError("urgent iOS release requires a declared incident or customer blocker and an exact scoped pin")
    immediate = os.environ.get("IOS_SUBMIT_IMMEDIATELY", "true").lower() == "true"
    state = fetch_ios_state(asc, soaked_candidate=not (advance_only or immediate or urgent))
    live_id = _live_version_id(asc, state)
    live_build = ios_version_build_number(live_id)
    live_hold = ios_visibility_hold(state.live_version, live_build, f"{LIVE_STATE} {live_id}")
    plan = None if advance_only else plan_ios(state)
    approval = state.pending[0] if plan and plan.action in ("blocked", "leave") else None
    scoped_blocked = scoped_daily and plan is not None and plan.action == "blocked"
    if scoped_pin is not None:
        selected = (state.candidate.version, str(state.candidate.build_number)) if state.candidate is not None else None
        if approval is not None and approval.version == scoped_pin.version:
            # TestFlight can move on during review. Only a paused replacement may
            # validate the pin against the approved binary instead of the latest upload.
            if selected is None or not scoped_pin.matches(*selected):
                scoped_blocked = True
        else:
            _require_candidate_match("TRAIN_PIN_IOS", scoped_pin, selected)
    replacing_paused = False
    jump_note = "phased release disabled"
    if PHASED_RELEASE and not urgent:
        submitting = plan is not None and plan.submit is not None
        during_phase = (
            scoped_pin is not None
            and (submitting or (approval is not None and approval.version == scoped_pin.version))
            and ios_submit_during_phase(state.live_version, live_build, scoped_pin.version)
        )
        # Any other value, or none, submits without the 20 hours in TestFlight.
        soak_kept = os.environ.get("IOS_SUBMIT_IMMEDIATELY", "").strip().lower() == "false"
        exception = during_phase and soak_kept
        # A blocked plan may only reach admission to verify a paused replacement against the pin.
        if scoped_blocked and not exception:
            return f"ios=hold ({plan.reason})"
        phased_action, jump_reason = ios_phased_release_action(
            live_id, submit_during_phase=exception and submitting, replace_paused=exception
        )
        replacing_paused = phased_action == "replace"
        if scoped_blocked and not replacing_paused:
            return f"ios=hold ({plan.reason})"
        if during_phase and not soak_kept:
            jump_reason += "; IOS_SUBMIT_DURING_PHASE ignored because IOS_SUBMIT_IMMEDIATELY is not false"
        log(f"live phased rollout check: [{phased_action}] {jump_reason}")
        jump_note = jump_reason
        if phased_action == "pause":
            if dry_run:
                log("DRY RUN: would AUTO-PAUSE the live phased rollout")
                return f"ios=dry-run:auto-pause {state.live_version} ({jump_reason})"
            _pause_phased_release(live_id)
            msg = f"AUTO_PAUSED: ios {state.live_version} phased rollout paused ({jump_reason})"
            log(msg)
            raise TrainError(msg)
        if live_hold:
            return live_hold
        if phased_action == "hold":
            return f"ios=hold ({jump_reason})"
        if phased_action == "complete":
            if dry_run:
                log("DRY RUN: would complete the live phased rollout (release to everyone)")
                jump_note = "would release to everyone now (dry run)"
            else:
                _complete_phased_release(live_id)
                review_builds = [ios_version_build_number(v.id) for v in (*state.in_flight, *state.pending)]
                # Prune the completed rollout: only builds still in review or the next
                # candidate keep the canary exemption, never the TestFlight beta group.
                if all(review_builds):
                    if state.candidate:
                        review_builds.append(str(state.candidate.build_number))
                    _sync_canary_builds(review_builds, platform="ios", dry_run=False)
                else:
                    log("PostHog pruning deferred: a production review build is unreadable")
                log("released the live phased rollout to everyone (jump to 100%)")
                jump_note = "released to everyone (jump to 100%)"
    elif scoped_blocked:
        return f"ios=hold ({plan.reason})"
    elif live_hold:
        return live_hold
    if advance_only:
        return f"ios=advance ({jump_note})"
    assert plan is not None
    if urgent and plan.submit is None:
        return f"ios=hold (urgent submission unavailable: {plan.reason})"
    log(f"iOS live {state.live_version}; plan={plan.action}: {plan.reason}")
    if os.environ.get("TRAIN_MODE") == "ios-cycle" and (state.in_flight or state.pending):
        # Retry the reviewed binary even when newer internal uploads arrive.
        reviewed = (state.in_flight or state.pending)[0]
        attached = ios_version_build(reviewed.id)
        if attached is None:
            return f"ios=hold (exact review build for {reviewed.version} is unreadable)"
        exact = IOSCandidate(_resource_id(attached), reviewed.version, int(_attributes(attached)["version"]))
        if ios_build_beta_soak(exact.build_id)[0] != SOAK_READY:
            log(promote_ios_beta(dry_run=dry_run, exact=exact))
    if plan.submit is None:
        pending = state.pending[0] if state.pending else None
        if pending is not None and plan.action in ("blocked", "leave") and PHASED_RELEASE:
            if ios_phased_release_paused(live_id) != replacing_paused:
                if replacing_paused:
                    return "ios=hold (live rollout changed during replacement)"
                return (
                    f"ios=hold (live {state.live_version} phased rollout is PAUSED — the operator brake; "
                    f"releasing approved {pending.version} is deferred until it is resumed)"
                )
            attached = ios_version_build(pending.id)
            if attached is None:
                return f"ios=hold (exact approved build for {pending.version} is unreadable)"
            pending_build = str(_attributes(attached)["version"])
            if replacing_paused and not scoped_pin.matches(pending.version, pending_build):
                return f"ios=hold (approved {pending.version}/{pending_build} does not match TRAIN_PIN_IOS)"
            soak_ok, soak_reason = ios_build_beta_soak_ready(_resource_id(attached))
            if not soak_ok:
                return f"ios=waiting-beta-soak {pending.version} ({pending_build}) ({soak_reason})"
            if not _sampling_ready(pending_build, platform="ios", dry_run=dry_run):
                return f"ios=hold (unverified PostHog sampling for {pending_build})"
            pending_verdict = evaluate_rollout_health("ios", build=pending_build, stage="admit")
            if pending_verdict.should_halt:
                return f"ios=blocked-health {pending.version} ({pending_build}) ({pending_verdict.summary})"
            if pending_verdict.should_hold:
                return f"ios=held-health {pending.version} ({pending_build}) ({pending_verdict.summary})"
            evidence = f"PENDING_DEVELOPER_RELEASE {pending.id}"
            hold = ios_visibility_hold(pending.version, pending_build, evidence)
            if hold:
                return hold
            approved = f"{pending.version}/{pending_build}"
            if os.environ.get("IOS_PENDING_RELEASE_HOLD", "").strip() == approved:
                return f"ios=hold (operator hold on approved {approved})"
            if dry_run:
                return (
                    f"ios=dry-run:release-approved {pending.version} "
                    "(attach the phased rollout, then POST appStoreVersionReleaseRequests)"
                )
            try:
                _attach_phased_release(pending.id)
            except TrainError as exc:
                # Same read-back as the submit path: this train's own submit
                # already attached the phased rollout (or a retry follows an
                # attach that landed before the release request failed), so
                # Apple rejects the duplicate. Release only when a phased
                # rollout is confirmed attached; otherwise keep failing closed.
                if ios_phased_release(pending.id) is None:
                    raise TrainError(f"phased rollout is not attached to approved {pending.version}: {exc}") from exc
                log(f"phased rollout already attached to {pending.version}; the create was rejected as a duplicate")
            hold = ios_visibility_hold(pending.version, pending_build, evidence)
            if hold:
                return hold
            _release_approved_version(pending.id, pending.version)
            log(f"released approved {pending.version} with the phased rollout attached (day 1 = 1%)")
            return f"ios={plan.action}: released approved {pending.version} (phased rollout attached)"
        return f"ios={plan.action} ({plan.reason})"
    candidate = plan.submit
    if pin is not None and not pin.matches(candidate.version, str(candidate.build_number)):
        # The operator gate's audited verdict covers this platform: either a
        # pinned build that no longer matches, or an audited no-candidate that
        # the store has since contradicted. A build appearing in the
        # audit→dispatch gap is unaudited; fail closed instead of
        # self-driving it to production.
        raise TrainError(
            f"TRAIN_PIN_IOS {'none' if pin.is_none else f'{pin.version}/{pin.build}'} does not match the selected "
            f"candidate {candidate.version}/{candidate.build_number}; refusing to release an unaudited build"
        )
    if PHASED_RELEASE and not urgent and ios_phased_release_paused(live_id) != replacing_paused:
        if replacing_paused:
            return "ios=hold (live rollout changed during replacement)"
        # Recheck for an operator pause before preparing the submission.
        return (
            f"ios=hold (live {state.live_version} phased rollout is PAUSED — the operator brake; "
            f"resume it in App Store Connect to continue)"
        )
    if urgent:
        hold = ios_visibility_hold(candidate.version, str(candidate.build_number), f"urgent build {candidate.build_id}")
        if hold:
            return hold
        log(f"URGENT {declaration} {candidate.version}/{candidate.build_number}: request expedited review at "
            "https://developer.apple.com/contact/app-store/?topic=expedite")
    elif not immediate:
        soak_ok, soak_reason = ios_build_beta_soak_ready(candidate.build_id)
        if not soak_ok:
            return f"ios=waiting-beta-soak {candidate.version} ({candidate.build_number}) ({soak_reason})"
        if not _sampling_ready(str(candidate.build_number), platform="ios", dry_run=dry_run):
            return f"ios=hold (unverified PostHog sampling for {candidate.build_number})"
        admit_verdict = evaluate_rollout_health("ios", build=str(candidate.build_number), stage="admit")
        if admit_verdict.should_hold:
            return f"ios=held-health {candidate.version} ({candidate.build_number}) ({admit_verdict.summary})"
    else:
        log("MANUAL review now; release waits for exact-build TestFlight soak and health")
    hold = promote.submission_hold("ios", candidate.version, str(candidate.build_number))
    if hold:
        return f"ios=hold ({hold})"
    # A cancelled build and a first submission that stopped halfway look the same here, so a person decides.
    version_id = ios_build_version_id(asc, candidate.build_id)
    if version_id and any(v.id == version_id for s in REFUSED_IOS_STATES for v in ios_versions_in_state(asc, s)):
        attached = f"{candidate.version}/{candidate.build_number} is attached to a cancelled or rejected version"
        reason = os.environ.get("TRAIN_IOS_REPLACEMENT_REASON", "").strip()
        if scoped_pin is None or not reason:
            return f"ios=hold ({attached}; submit it in App Store Connect, or pin it with ios_replacement_reason)"
        log(f"{attached}; submitting it for {reason!r}")
    release_path = ensure_release_notes(
        candidate.version, release_date, write=not dry_run, since=lambda: ios_live_notes_set_at(asc, live_id, state.live_version), store="ios",
        build=str(candidate.build_number)
    )
    notes = promote.require_notes(release_path, candidate.version, "ios") if release_path.is_file() else "<collected at run time>"
    locales = ios_live_locales(asc, live_id)
    # The self-gated cycle can resume its draft only from PREPARE_FOR_SUBMISSION.
    # submit_ios_candidate checks the editable state before attaching a build.
    # Pinned replacements still need the operator's reason.
    if scoped_pin is not None:
        check_ios_replacement(candidate)
    if dry_run:
        log(f"DRY RUN: would submit build {candidate.build_number} ({candidate.version}) with notes for {len(locales)} locales")
        return f"ios=dry-run:{plan.action} {candidate.version} ({candidate.build_number})"
    version_id = submit_ios_candidate(asc, candidate, notes, locales, urgent=urgent)
    promote.record_review_submission("ios", candidate.version)
    wait_for_version_state(asc, version_id, "WAITING_FOR_REVIEW")
    if os.environ.get("TRAIN_MODE") == "ios-cycle":
        log(promote_ios_beta(dry_run=False, exact=candidate))
    if scoped_pin is not None and not urgent:
        run_ios_canary(scoped_pin)
    posture = RELEASE_TYPE
    log(f"submitted {candidate.version} ({candidate.build_number}) for review; release type {posture}")
    return f"ios={plan.action} {candidate.version} ({candidate.build_number}) WAITING_FOR_REVIEW ({posture})"


# ------------------------------------------------------------------------ Android


@dataclass(frozen=True)
class PlayCandidate:
    track: str
    version: str
    version_code: str


def _releases(track: object, name: str) -> list[dict[str, object]]:
    if not isinstance(track, dict) or track.get("track") != name:
        raise TrainError(f"Play {name} track lookup failed")
    releases = track.get("releases", [])
    if not isinstance(releases, list) or any(not isinstance(release, dict) for release in releases):
        raise TrainError(f"Play {name} track releases are invalid")
    return releases


def play_live_version(production: object) -> str | None:
    versions = []
    for release in _releases(production, "production"):
        if release.get("status") not in ACTIVE_PLAY_STATUSES:
            continue
        name = release.get("name")
        version = promote.production_release_version(name, release.get("versionCodes")) if isinstance(name, str) else None
        if version:
            versions.append(version)
    return newest_version(versions)


def _notes_receipt_dt(name: str) -> datetime | None:
    match = PAIRED_RECEIPT_RE.search(name)
    if match and match.group(2) != "-":
        return datetime.fromtimestamp(int(match.group(2), 16), timezone.utc)
    return None


def play_live_notes_set_at(
    production: object, *, excluded_release: dict[str, object] | None = None
) -> datetime | None:
    """Use the immutable notes source, never a mutable rollout observation stamp."""
    releases = [release for release in _releases(production, "production") if release is not excluded_release]
    live = play_live_version({"track": "production", "releases": releases})
    for release in releases:
        name = release.get("name")
        if release.get("status") not in ACTIVE_PLAY_STATUSES or not isinstance(name, str):
            continue
        if promote.production_release_version(name, release.get("versionCodes")) == live:
            return _notes_receipt_dt(name)
    return None


def _release_notes_source(path: Path) -> datetime | None:
    try:
        value = datetime.fromisoformat(json.loads(path.read_text())["notes_source_time"])
        return value if value.tzinfo is not None else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def pick_play_candidate(sources: dict[str, object], production: object) -> PlayCandidate | None:
    """Highest version code on the source tracks whose version is newer than live production."""
    live = play_live_version(production)
    best: PlayCandidate | None = None
    for track_name, track in sources.items():
        for release in _releases(track, track_name):
            if release.get("status") not in ACTIVE_PLAY_STATUSES:
                continue
            name = release.get("name")
            version = promote.production_release_version(name, release.get("versionCodes")) if isinstance(name, str) else None
            if version is None:
                continue
            if live is not None and promote.version_parts(version) <= promote.version_parts(live):
                continue
            for code in promote.release_codes(release):
                if best is None or int(code) > int(best.version_code):
                    best = PlayCandidate(track_name, version, code)
    return best


def existing_production_draft(production: object) -> dict[str, object] | None:
    drafts = [release for release in _releases(production, "production") if release.get("status") == "draft"]
    return drafts[0] if drafts else None


def existing_production_staged(production: object) -> dict[str, object] | None:
    """A production rollout in flight: `inProgress`, or `halted` (the brake).

    Google returns an operator-halted rollout with status "halted" — it keeps
    its userFraction — so both shapes must be recognized. Treating only
    `inProgress` as staged would let the next train ignore the brake, treat the
    older completed release as live, and rewrite the production track; a
    halted rollout always waits for a human.
    """
    staged = [
        release
        for release in _releases(production, "production")
        if release.get("status") in ("inProgress", "halted")
    ]
    return staged[0] if staged else None


@dataclass(frozen=True)
class HeldSupersedePlan:
    action: str  # supersede | park | refuse
    reason: str


def plan_held_supersede(
    *,
    staged_name: object,
    staged_version: str,
    staged_code: object,
    candidate: PlayCandidate | None,
    pin: StorePin | None,
    advance_only: bool,
) -> HeldSupersedePlan:
    """Whether held-changes mode may supersede the staged production release.

    Parking the ladder in held mode has one wedge: the staged release is itself a
    held, never-live commit (2026-10-28: 1.0.578/1522 was staged before the Play
    currency-policy fix, the fixed 1.0.579/1527 sat on internal, and production
    could never reach it — discarding the pending change in Play Console reverts
    the track and the train parks again). When the staged release is
    train-written and the operator gate's pin names a strictly newer build, one
    held commit replaces it at the SAME userFraction — the completed base
    release rides along unchanged, so exposure never rises — and the operator
    still presses Send for review in Play Console.

    The Play API cannot tell a held-pending commit from a live staged rollout —
    both read `inProgress` at the same fraction — so the gate receipt in the
    release name is the only proxy this repo controls. The limitation is real
    and documented: if the operator already sent the held change and the
    fraction went live, a supersede swaps that live cohort's binary at an
    unchanged fraction. A name without a receipt may be human-edited
    (renamed in Play Console, or in flight from before receipts) and is never
    superseded.

    Everything else keeps parking: an advance-only run (the rollout watch never
    writes a candidate), no candidate, no pin (an unpinned dispatch stays
    unpinned — an unaudited build must not replace the held rollout), or a
    candidate that is not strictly newer in version AND version code. A set pin
    that does not match the selected candidate refuses exactly like the
    selection path: a build that appeared in the audit→dispatch gap is
    unaudited.
    """
    if advance_only:
        return HeldSupersedePlan("park", "advance-only run; the watch never writes a candidate")
    if _gate_receipt_dt(str(staged_name or "")) is None:
        return HeldSupersedePlan(
            "park",
            "the staged release carries no gate receipt — it may be human-edited, and the Play API "
            "cannot tell a held commit from a live rollout",
        )
    if candidate is None:
        return HeldSupersedePlan("park", "no internal/alpha build is newer than live production")
    if pin is None:
        return HeldSupersedePlan(
            "park", "no TRAIN_PIN_ANDROID audit names this candidate; an unpinned build must not replace the rollout"
        )
    if pin.is_none or not pin.matches(candidate.version, candidate.version_code):
        return HeldSupersedePlan(
            "refuse",
            f"TRAIN_PIN_ANDROID {'none' if pin.is_none else f'{pin.version}/{pin.build}'} does not match the selected "
            f"candidate {candidate.version}/{candidate.version_code}; refusing to release an unaudited build",
        )
    if not promote.BUILD_RE.fullmatch(str(staged_code)):
        return HeldSupersedePlan("park", f"the staged release has an unreadable version code ({staged_code!r})")
    if promote.version_parts(candidate.version) <= promote.version_parts(staged_version):
        return HeldSupersedePlan(
            "park", f"candidate {candidate.version} ({candidate.version_code}) is not newer than staged {staged_version}"
        )
    if int(candidate.version_code) <= int(str(staged_code)):
        return HeldSupersedePlan(
            "park", f"candidate code {candidate.version_code} is not higher than the staged code {staged_code}"
        )
    return HeldSupersedePlan(
        "supersede", f"pinned {candidate.version}/{candidate.version_code} replaces held {staged_version} {staged_code}"
    )


def _wide_start_dt(name: str) -> datetime | None:
    """When this train saw the release live above a 5% share. A plain receipt is only a commit time."""
    match = PAIRED_RECEIPT_RE.search(name)
    if match is None or match.group(3) is None:
        return None
    return _gate_receipt_dt(name) - timedelta(hours=int(match.group(3), 16))


def _seen_live_start(name: str, share: float) -> datetime | None:
    """Keep the known start, or start now that Play shows this share as published."""
    return _wide_start_dt(name) or (datetime.now(timezone.utc) if share > ANDROID_WIDE_SHARE else None)


def _android_installs() -> tuple[dict[int, int], int]:
    """Phones that ran each build in the last 28 days, and all phones, from Firebase sessions."""
    env = os.environ
    project = env.get("CRASHLYTICS_BQ_PROJECT") or "based-hardware"
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", project):
        raise release_health.ReleaseHealthError("invalid CRASHLYTICS_BQ_PROJECT")
    rows = release_health._query_crashlytics(project, f"""
        WITH sessions AS (
          SELECT application.build_version AS build, instance_id, received_timestamp
          FROM `{project}.firebase_sessions.com_friend_ios_ANDROID_REALTIME`
          WHERE event_timestamp >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 28 DAY)
        )
        SELECT build, COUNT(DISTINCT instance_id) AS installs,
               (SELECT COUNT(DISTINCT instance_id) FROM sessions) AS total,
               (SELECT TIMESTAMP_DIFF(CURRENT_TIMESTAMP(), MAX(received_timestamp), MINUTE) FROM sessions) AS age_minutes
        FROM sessions GROUP BY build
    """, env)
    if not rows or not 0 <= int(rows[0]["age_minutes"]) <= release_health.ANDROID_FIREBASE_MAX_AGE_MINUTES:
        raise release_health.ReleaseHealthError("Firebase sessions are missing or stale")
    return {int(r["build"]): int(r["installs"]) for r in rows if str(r["build"]).isdigit()}, int(rows[0]["total"])


def _recorded_start(code: int, version: str | None, name: str) -> tuple[datetime | None, str]:
    """Start that a person recorded for exactly this release, or why there is none."""
    raw = os.environ.get(ANDROID_RELEASE_STARTED_ENV, "").strip()
    if raw in ("", "unset"):
        return None, f"record it in {ANDROID_RELEASE_STARTED_ENV} as {version or 'X.Y.Z'}/{code}@YYYY-MM-DDTHH:MMZ"
    pair, _, moment = raw.partition("@")
    pin = PIN_RE.fullmatch(pair)
    try:
        start = datetime.strptime(moment, "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc)
    except ValueError:
        start = None
    if pin is None or start is None:
        return None, f"{ANDROID_RELEASE_STARTED_ENV} {raw!r} is not X.Y.Z/build@YYYY-MM-DDTHH:MMZ"
    if pin.group(2) != str(code) or version not in (None, pin.group(1)):
        return None, f"{ANDROID_RELEASE_STARTED_ENV} {raw!r} is for another release"
    committed = _gate_receipt_dt(name)
    if start > datetime.now(timezone.utc) or (committed is not None and start < committed):
        return None, f"{ANDROID_RELEASE_STARTED_ENV} {raw!r} is in the future or before the release was committed"
    return start, ""


def _android_weekly_wait(production: object) -> str | None:
    """Why the last wide release blocks a new version, or None after seven days.

    A release counts once its share passed 5%. A halted one, or one that a later
    release replaced on the track, counts only if more than 5% of phones ran it.
    """
    try:
        installs, total = _android_installs()
        releases = [
            ([int(code) for code in promote.release_codes(release)], release)
            for release in _releases(production, "production")
            if release.get("status") != "draft"
        ]
    except Exception as exc:
        return f"cannot read how many phones each release reached ({type(exc).__name__})"
    wide = {code: ("", None) for code, count in installs.items() if count > total * ANDROID_WIDE_SHARE}
    for codes, release in releases:
        share = release.get("userFraction")
        reached = sum(installs.get(code, 0) for code in codes) > total * ANDROID_WIDE_SHARE
        small_share = release.get("status") != "completed" and isinstance(share, (int, float)) and share <= ANDROID_WIDE_SHARE
        if reached or not (release.get("status") == "halted" or small_share):
            name = str(release.get("name") or "")
            wide[max(codes)] = (name, promote.production_release_version(name, release.get("versionCodes")))
    if not wide:
        return None
    code = max(wide)
    name, version = wide[code]
    start, problem = ANDROID_KNOWN_STARTS.get(code) or _wide_start_dt(name), ""
    if start is None:
        start, problem = _recorded_start(code, version, name)
    label = f"{version} ({code})" if version else str(code)
    if start is None:
        return f"unknown when {label} passed a 5% share; {problem}"
    opens = start + ANDROID_RELEASE_INTERVAL
    if datetime.now(timezone.utc) >= opens:
        return None
    return f"{label} passed a 5% share {start:%Y-%m-%d %H:%MZ}; the next version may start {opens:%Y-%m-%d %H:%MZ}"


def android_weekly_hold(production: object, candidate: PlayCandidate) -> str | None:
    """Why a new production version must wait: one wide Google Play release per seven days."""
    why = _android_weekly_wait(production)
    if why is None:
        return None
    raw = os.environ.get(ANDROID_WEEKLY_EXCEPTION_ENV, "").strip()
    exception = ANDROID_WEEKLY_EXCEPTION_RE.fullmatch(raw)
    if exception and exception.groups() == (candidate.version, candidate.version_code):
        log(f"Android weekly limit lifted by {ANDROID_WEEKLY_EXCEPTION_ENV} {raw!r}; {why}")
        return None
    if raw not in ("", "unset"):
        why += f"; {ANDROID_WEEKLY_EXCEPTION_ENV} {raw!r} does not match {candidate.version}/{candidate.version_code}>reason: text"
    return f"weekly limit: {why}"


def _staged_release_notes(staged: dict[str, object]) -> str | None:
    """The exact en-US What's-New text Play already holds for this rollout.

    Reusing the shipped text on every ladder hop keeps the store listing
    stable mid-rollout; the durable release file is only a fallback (read
    as-is, never re-collected) when Play returns no usable text.
    """
    notes = staged.get("releaseNotes")
    if not isinstance(notes, list):
        return None
    for entry in notes:
        if not isinstance(entry, dict) or entry.get("language") != "en-US":
            continue
        text = entry.get("text")
        if isinstance(text, str) and text.strip():
            return text
    return None


def _staged_name_with_receipt(
    version: str, *, observed: bool = False, notes_source: datetime | None = None, started: datetime | None = None
) -> str:
    """Refresh the gate while preserving the supplied immutable notes origin and wide start.

    Hex UTC epoch seconds keep both receipts plus the automatic lifecycle marker
    within the existing short release-name envelope. Legacy gate-only names
    remain readable, but do not acquire an invented notes origin on a ladder hop.
    """
    now = datetime.now(timezone.utc)
    if observed:
        now = now.replace(microsecond=0) + timedelta(seconds=bool(now.microsecond))
    else:
        now = now.replace(second=0, microsecond=0)
    origin = "-"
    if notes_source is not None and notes_source.tzinfo is not None:
        seconds = int(notes_source.timestamp())
        if 0 <= seconds <= 0xffffffff:
            origin = f"{seconds:08x}"
    if started is not None:
        # Whole hours round the start up, and ff (10.6 days) is already past the weekly limit.
        origin += f"{min(max(int((now - started) / timedelta(hours=1)), 0), 0xff):02x}"
    return f"{version} (g:{int(now.timestamp()):08x},n:{origin})" + (ANDROID_AUTO_ROLLOUT if observed else "")


def _observe_android_publication(
    client: object, release_name: str, codes: list[str], fraction: float, version: str, notes: str
) -> None:
    """Stamp this fraction if Play publishes it promptly after the commit."""
    try:
        for attempt in range(PLAY_PUBLISH_ATTEMPTS):
            if attempt:
                time.sleep(PLAY_PUBLISH_POLL_SECONDS)
            if promote.play_release_lifecycle(client, release_name, codes) == PLAY_PUBLISHED:
                break
        else:
            return

        edit_id = promote.open_play_edit(client)
        try:
            production = promote.play_track(client, edit_id, "production")
            releases = _releases(production, "production")
            staged = existing_production_staged(production)
            if (
                staged is None
                or staged.get("status") != "inProgress"
                or staged.get("name") != release_name
                or promote.release_codes(staged) != codes
                or staged.get("userFraction") != fraction
                or any(release is not staged and release.get("status") != "completed" for release in releases)
            ):
                promote.discard_play_edit(client, edit_id)
                return
            retained = [release for release in releases if release is not staged]
        except (promote.PromotionError, TrainError):
            promote.discard_play_edit(client, edit_id)
            raise

        promote.submit_android(
            client,
            edit_id,
            version,
            codes[0],
            notes,
            status="inProgress",
            user_fraction=fraction,
            extra_codes=codes[1:],
            base_release=staged,
            release_name=_staged_name_with_receipt(
                version, observed=True, notes_source=_notes_receipt_dt(release_name),
                started=_seen_live_start(release_name, fraction),
            ),
            retained_releases=retained,
            automatic_review=True,
        )
        log(f"Android publication observed for {codes[0]} at {fraction:.0%}; started observation window")
    except (promote.PromotionError, TrainError) as exc:
        # The submission already committed. Leave its pending observation marker
        # for the next run instead of attempting another exposure change.
        print(f"::warning::Android publication observation deferred for build {codes[0]}. Check Play Console.", flush=True)
        log(f"Android publication observation deferred for build {codes[0]}: {exc}")


def run_android(*, dry_run: bool, release_date: str, advance_only: bool = False, scoped_daily: bool = False) -> str:
    pin = store_pin("TRAIN_PIN_ANDROID")
    scoped_pin = _scoped_candidate_pin("TRAIN_PIN_ANDROID", pin, dry_run=dry_run) if scoped_daily else None
    automatic_review = (
        STAGED_ROLLOUT_FRACTION is not None
        and os.environ.get("TRAIN_ANDROID_AUTO_SUBMIT", "true").strip().lower() == "true"
    )
    try:
        # Google's bundled schema lacks changesInReviewBehavior, which the brake needs even while parked.
        client, edit_id = promote.play_edit(release_lifecycle=True)
        tracks = {name: promote.play_track(client, edit_id, name) for name in PLAY_SOURCE_TRACKS}
        production = promote.play_track(client, edit_id, "production")
    except promote.PromotionError as exc:
        raise TrainError(str(exc)) from exc
    staged = existing_production_staged(production)
    current = None
    codes = []
    if staged is not None:
        fraction = staged.get("userFraction")
        current = float(fraction) if isinstance(fraction, (int, float)) else None
        try:
            codes = promote.release_codes(staged)
        except promote.PromotionError:
            pass
        # Seed telemetry even when the rollout is parked. A PostHog failure
        # is logged by the sync and must not stop the watch or the auto-brake.
        if len(codes) == 1 and current is not None and 0 < current < 1:
            # The sole staged Play release is authoritative, even when halted.
            # Appending forever keeps a superseded build's health denominators
            # at full volume. Preserve other entries on ambiguous track reads.
            ambiguous = any(
                release is not staged and release.get("status") != "completed"
                for release in _releases(production, "production")
            )
            _sync_canary_builds(codes, platform="android", dry_run=dry_run, preserve_existing=ambiguous)
    retained_base = ()
    if automatic_review:
        releases = _releases(production, "production")
        statuses = [release.get("status") for release in releases]
        # Never overwrite another staged release or draft in a full track PUT.
        if any(status not in promote.PLAY_RELEASE_STATUSES for status in statuses):
            promote.discard_play_edit(client, edit_id)
            raise TrainError("Google Play production track has unknown release states")
        if sum(status != "completed" for status in statuses) > 1:
            promote.discard_play_edit(client, edit_id)
            return "android=parked (multiple staged or draft production releases)"
        retained_base = tuple(release for release in releases if release.get("status") == "completed")
    live = play_live_version(production)
    candidate = pick_play_candidate(tracks, production)
    if scoped_pin is not None:
        selected = (candidate.version, candidate.version_code) if candidate is not None else None
        try:
            _require_candidate_match("TRAIN_PIN_ANDROID", scoped_pin, selected)
        except TrainError:
            promote.discard_play_edit(client, edit_id)
            raise
    if staged is None and not _sync_canary_builds([], platform="android", dry_run=dry_run):
        promote.discard_play_edit(client, edit_id)
        raise TrainError("PostHog could not verify pruning completed Android builds from canaryBuilds")
    if staged is not None:
        # A rollout is in flight (inProgress, or halted by an operator). Play
        # allows only one staged release at a time (two inProgress in one PUT
        # -> 400), so this branch owns the train until the rollout completes:
        # hop the ladder one step per gate-green day, and never fall through
        # to the candidate path while the track is mid-rollout.
        staged_name = staged.get("name")
        staged_version = (
            promote.production_release_version(staged_name, staged.get("versionCodes"))
            if isinstance(staged_name, str)
            else None
        )
        raw_codes = staged.get("versionCodes")
        if len(codes) != 1:
            fraction_text = f"{current:.2%}" if current is not None else "unknown"
            reason = f"codes {raw_codes!r} at {fraction_text}; ambiguous version codes"
            log(f"Android rollout hold: {reason}")
            return f"android=parked ({reason})"
        if staged_version is None:
            raise TrainError(f"production staged release has no readable identity: {staged}")
        if STAGED_ROLLOUT_FRACTION is None:
            # Staged rollouts are disabled (the queue-for-human rollback).
            # Parking is the only safe action: hopping would expand exposure
            # the rollback meant to stop, and drafting over the track would
            # discard the operator's in-flight state. A human decides in Play.
            fraction_text = f" at {current:.0%}" if current is not None else ""
            log(
                f"Android production rollout {staged_version} {codes[0]}{fraction_text} is in flight; staged "
                f"rollouts are disabled — parked for a human to resume or halt in Play Console"
            )
            at = f"@{current:.0%} " if current is not None else ""
            return f"android=staged {staged_version} {codes[0]} {at}parked (staged disabled)"
        if staged.get("status") == "halted" or current is None or not 0 < current <= 1:
            # An operator halted the rollout (Google returns status "halted"
            # with the fraction retained) or its fraction is unreadable: the
            # brake stays on until a human resumes or halts it in Play Console.
            log(
                f"Android production staged {staged_version} {codes} is HALTED; "
                f"a human decides halt or resume in Play Console"
            )
            return f"android=staged-halted {staged_version} {codes[0]}"
        if automatic_review and not staged_name.endswith((ANDROID_AUTO_REVIEW, ANDROID_AUTO_ROLLOUT)):
            promote.discard_play_edit(client, edit_id)
            return f"android=staged {staged_version} {codes[0]} @{current:.0%} parked (operator-owned rollout)"
        # Brake immediately on a confirmed health breach, including before receipt stamping.
        # Existing sub-10% releases get the same thin-sample gate as new
        # admissions to 10%. Subsequent hops require the full sample floors.
        hop = next((step for step in STAGED_ROLLOUT_LADDER if step > current + 1e-9), None)
        stage = "admit" if hop == STAGED_ROLLOUT_FRACTION else "hop"
        hop_verdict = evaluate_rollout_health("android", build=codes[0], stage=stage)
        if automatic_review:
            try:
                lifecycle = promote.play_release_lifecycle(client, staged_name, codes)
            except promote.PromotionError as exc:
                # A failed read must block every exposure change except a guarded halt.
                # ERROR_IF_IN_REVIEW still protects any review that Play has in flight.
                print(f"::error::Android {codes[0]} Play release lifecycle lookup failed. "
                      f"Health: {hop_verdict.action}. Verify rollout in Play Console.", flush=True)
                if not hop_verdict.should_halt:
                    promote.discard_play_edit(client, edit_id)
                    raise TrainError(str(exc)) from exc
            else:
                if lifecycle != PLAY_PUBLISHED:
                    promote.discard_play_edit(client, edit_id)
                    return f"android=staged {staged_version} {codes[0]} @{current:.0%} parked ({lifecycle or 'unverified review state'})"
        if hop_verdict.should_halt:
            try:
                notes = _staged_release_notes(staged) or promote.require_notes(
                    ensure_release_notes(staged_version, release_date, write=False), staged_version, "android"
                )
            except (promote.PromotionError, TrainError):
                # Missing notes must never stop the emergency brake.
                notes = "Bug fixes and improvements."
            if dry_run:
                promote.discard_play_edit(client, edit_id)
                return (
                    f"android=dry-run:auto-halt {staged_version} {codes[0]} @{current:.0%} "
                    f"({hop_verdict.summary})"
                )
            try:
                # TRAIN_ANDROID_AUTO_SUBMIT=false parks increases, never the brake: a halt always
                # tries to go live and is held only when Play demands it (2026-12-24, build 1927).
                halt_held = promote.submit_android(
                    client,
                    edit_id,
                    staged_version,
                    codes[0],
                    notes,
                    status="halted",
                    user_fraction=current,
                    extra_codes=codes[1:],
                    base_release=staged,
                    release_name=staged_name,
                    automatic_review=True,
                    hold_if_required=True,
                    # tracks.update replaces the whole list, so keep the public base release.
                    retained_releases=tuple(r for r in _releases(production, "production") if r is not staged),
                )
            except promote.PromotionError as exc:
                # A rejected automatic brake is an unresolved health breach,
                # not the benign held-changes parking shape handled below.
                raise TrainError(f"AUTO_HALT failed for android {staged_version} {codes[0]}: {exc}") from None
            if halt_held:
                # Held-changes mode only queues the halt in Play's Publishing
                # overview; the rollout stays live until an operator sends it.
                msg = (
                    f"AUTO_HALT_QUEUED: android {staged_version} {codes[0]} @{current:.0%} halt committed as a "
                    f"held change on health breach ({hop_verdict.summary}); the rollout is still live until "
                    "an operator presses Send for review in Play Console"
                )
            else:
                msg = (
                    f"AUTO_HALTED: android {staged_version} {codes[0]} @{current:.0%} halted on health breach "
                    f"({hop_verdict.summary})"
                )
            log(msg)
            raise TrainError(msg)
        if not automatic_review and promote.CHANGES_NOT_SENT_FOR_REVIEW:
            # Held-changes mode: every hop would commit held (queued in Play's
            # Publishing overview, invisible to this API), so the train cannot
            # know the previous hop is live. Hopping blind stacks held hops and
            # a single Send-for-review press would then release full exposure
            # with no observation windows. The ladder parks: the operator sends
            # each held change for review and advances exposure in Play Console
            # until Play again accepts automated review submission (see
            # .github/agent-docs/mobile-release-process.md). One parked shape is
            # a wedge, though — the staged release is itself a stale held
            # commit — so a train-written staged release with a strictly newer
            # gate-pinned candidate is superseded in place instead
            # (plan_held_supersede; exposure never rises).
            plan = plan_held_supersede(
                staged_name=staged_name,
                staged_version=staged_version,
                staged_code=codes[0],
                candidate=candidate,
                pin=pin,
                advance_only=advance_only,
            )
            if plan.action == "refuse":
                raise TrainError(plan.reason)
            if plan.action == "supersede":
                hold = android_weekly_hold(production, candidate) or promote.submission_hold(
                    "android", candidate.version, candidate.version_code
                )
                if hold:
                    promote.discard_play_edit(client, edit_id)
                    return f"android=hold ({candidate.version} ({candidate.version_code}): {hold})"
                if not _sampling_ready(candidate.version_code, platform="android", dry_run=dry_run):
                    promote.discard_play_edit(client, edit_id)
                    return f"android=hold (unverified PostHog sampling for {candidate.version_code})"
                admit_verdict = evaluate_rollout_health("android", build=candidate.version_code, stage="admit")
                if admit_verdict.should_halt or admit_verdict.should_hold:
                    promote.discard_play_edit(client, edit_id)
                    return f"android=hold (replacement {candidate.version_code}: {admit_verdict.summary})"
                log(
                    f"Android production staged {staged_version} {codes[0]} @{current:.0%} is a held train commit; "
                    f"{plan.reason}; writing the replacement at the same {current:.0%} fraction (exposure never rises)"
                )
                release_path = ensure_release_notes(
                    candidate.version, release_date, write=not dry_run,
                    since=lambda: play_live_notes_set_at(production, excluded_release=staged), store="android",
                    build=candidate.version_code,
                )
                if dry_run:
                    return (
                        f"android=dry-run:staged-superseded {staged_version} {codes[0]} -> "
                        f"{candidate.version} {candidate.version_code} @{current:.0%} (held; would supersede)"
                    )
                try:
                    notes = promote.require_notes(release_path, candidate.version, "android")
                except promote.PromotionError as exc:
                    raise TrainError(f"candidate {candidate.version} has no usable What's-New text: {exc}") from exc
                try:
                    promote.select_play_release(
                        tracks[candidate.track],
                        production,
                        candidate.version,
                        candidate.version_code,
                        source_track=candidate.track,
                    )
                    # tracks.update replaces the whole releases list, so every
                    # other production release rides along unchanged — above all
                    # the completed base release the users outside the staged
                    # fraction keep serving from; exposure never changes. No
                    # base_release for the written release: the old staged
                    # release's metadata and What's-New belong to the old
                    # version; the candidate ships its own collected notes and
                    # a fresh gate receipt.
                    retained = [dict(release) for release in _releases(production, "production") if release is not staged]
                    promote.submit_android(
                        client,
                        edit_id,
                        candidate.version,
                        candidate.version_code,
                        notes,
                        status="inProgress",
                        user_fraction=current,
                        release_name=_staged_name_with_receipt(candidate.version, notes_source=_release_notes_source(release_path)),
                        retained_releases=retained,
                    )
                    promote.record_review_submission("android", candidate.version, candidate.version_code)
                except promote.PromotionError as exc:
                    raise TrainError(str(exc)) from exc
                log(
                    f"Android production staged rollout superseded: {candidate.version} ({candidate.version_code}) "
                    f"replaces held {staged_version} ({codes[0]}) at {current:.0%}; held for review submission — "
                    f"send it from Play Console -> Publishing overview"
                )
                return (
                    f"android=staged-superseded {staged_version} {codes[0]} -> {candidate.version} "
                    f"{candidate.version_code} @{current:.0%} (held; send for review in Console)"
                )
            log(
                f"Android production staged {staged_version} {codes[0]} @{current:.0%} parked: Play holds "
                f"committed changes for manual review submission; a human sends them and advances "
                f"exposure in Play Console ({plan.reason})"
            )
            return (
                f"android=staged {staged_version} {codes[0]} @{current:.0%} "
                f"parked (held-changes mode; manual review submission)"
            )
        receipt = _gate_receipt_dt(str(staged.get("name") or ""))
        now = datetime.now(timezone.utc)
        awaiting_observation = automatic_review and staged_name.endswith(ANDROID_AUTO_REVIEW)
        if receipt is None or awaiting_observation:
            # Play may publish a submitted exposure increase much later than its commit.
            # Start each fraction's observation window when we first see it PUBLISHED.
            # No receipt means no proof of when this fraction was reached: a
            # rollout started before receipts existed, or a name edited in Play
            # Console. Hopping now could expand exposure minutes after the last
            # step, so fail closed: stamp a receipt at the current fraction
            # (no exposure change) and let the next advance after the
            # observation window take the hop.
            reason = "first published observation" if awaiting_observation else "no gate receipt"
            log(
                f"Android production staged {staged_version} {codes[0]} at {current:.0%}: {reason}; "
                f"stamping one and holding for the {ROLLOUT_HOP_MIN_HOURS:g}h observation window"
            )
            try:
                notes = _staged_release_notes(staged) or promote.require_notes(
                    ensure_release_notes(staged_version, release_date, write=False), staged_version, "android"
                )
            except promote.PromotionError as exc:
                raise TrainError(f"staged {staged_version} has no usable What's-New text: {exc}") from exc
            if dry_run:
                return f"android=dry-run:staged-stamp {staged_version} {codes[0]} @{current:.0%} ({reason}; would stamp and hold)"
            try:
                promote.submit_android(
                    client,
                    edit_id,
                    staged_version,
                    codes[0],
                    notes,
                    status="inProgress",
                    user_fraction=current,
                    extra_codes=codes[1:],
                    base_release=staged,
                    release_name=_staged_name_with_receipt(
                        staged_version, observed=automatic_review,
                        notes_source=_notes_receipt_dt(str(staged.get("name", ""))),
                        started=_seen_live_start(staged_name, current) if automatic_review else None,
                    ),
                    automatic_review=automatic_review,
                    retained_releases=retained_base,
                )
            except promote.PromotionError as exc:
                raise TrainError(str(exc)) from exc
            return (
                f"android=staged {staged_version} {codes[0]} @{current:.0%} "
                f"({reason}; stamped, holding {ROLLOUT_HOP_MIN_HOURS:g}h)"
            )
        # Play retained the 05:10 receipt when 1795 resumed at 10%. Count only
        # time since Publisher confirmed that fraction was live again.
        if codes[0] == "1795" and current == 0.10:
            receipt = max(receipt, datetime(2026, 12, 16, 11, 16, 50, tzinfo=timezone.utc))
        remaining = (receipt + timedelta(hours=ROLLOUT_HOP_MIN_HOURS) - now).total_seconds()
        if automatic_review and not dry_run and 0 < remaining <= PLAY_WINDOW_WAIT_SECONDS:
            # The rollout watch can start just before the previous run's
            # publication receipt is due. Wait briefly without widening early.
            time.sleep(remaining)
            now = datetime.now(timezone.utc)
        age_hours = (now - receipt).total_seconds() / 3600
        if age_hours < ROLLOUT_HOP_MIN_HOURS:
            # This rollout was advanced inside its observation window
            # (today's gate, or a same-day retry of a train whose other
            # platform failed — main() runs both platforms before exiting
            # nonzero). One advancing action per window keeps the exposure
            # ladder's observation gap real.
            log(
                f"Android production staged {staged_version} {codes[0]} was advanced "
                f"{age_hours:.1f}h ago; holding at {current:.0%} until the "
                f"{ROLLOUT_HOP_MIN_HOURS:g}h observation window closes"
            )
            return (
                f"android=staged {staged_version} {codes[0]} @{current:.0%} "
                f"(advanced {age_hours:.1f}h ago; window {ROLLOUT_HOP_MIN_HOURS:g}h)"
            )
        log(f"Android staged {staged_version} last advanced {age_hours:.1f}h ago; window has closed")
        if candidate is not None:
            # A newer internal build exists, but Play allows only one staged
            # release at a time, so it starts only after this rollout
            # completes. The ladder must keep hopping meanwhile: returning
            # here would wedge the train (the rollout never finishing, the
            # candidate never starting) until a human intervenes.
            log(
                f"newer candidate {candidate.version} ({candidate.version_code}) waits for staged "
                f"{staged_version} to complete; continuing the ladder"
            )
        if hop_held(hop_verdict, age_hours):
            promote.discard_play_edit(client, edit_id)
            return f"android=staged {staged_version} {codes[0]} @{current:.0%} held on release health ({hop_verdict.summary})"
        if hop is None:
            log(f"Android production staged {staged_version} at {current:.0%} is at or past the ladder top; nothing to do")
            return f"android=staged {staged_version} {codes[0]} @{current:.0%} (ladder done)"
        log(f"Android live {live}; promoting staged {staged_version} {codes[0]} from {current:.0%} to {hop:.0%}")
        # The staged rollout shipped its What's-New text when it started. Re-use the
        # exact text Play already holds, falling back to the durable release
        # file WITHOUT collecting: collect() would fold the NEXT version's
        # unreleased fragments into this in-flight version and consume them.
        # Resolved before the dry-run return so a plan reports a hop only
        # when the real run could actually take it. The file must exist here:
        # require_notes raises PromotionError (not TrainError), which main()
        # does not catch — a missing staged release file must surface as a
        # failed platform in TRAIN SUMMARY, not a traceback.
        try:
            notes = _staged_release_notes(staged) or promote.require_notes(
                ensure_release_notes(staged_version, release_date, write=False), staged_version, "android"
            )
        except promote.PromotionError as exc:
            raise TrainError(f"staged {staged_version} has no usable What's-New text: {exc}") from exc
        if dry_run:
            return f"android=dry-run:staged-hop {staged_version} {codes[0]} {current:.0%}->{hop:.0%}"
        try:
            if hop >= 1.0:
                promote.submit_android(
                    client,
                    edit_id,
                    staged_version,
                    codes[0],
                    notes,
                    status="completed",
                    extra_codes=codes[1:],
                    base_release=staged,
                    release_name=_staged_name_with_receipt(
                        staged_version,
                        notes_source=_notes_receipt_dt(staged_name),
                        started=_wide_start_dt(staged_name),
                    )
                    + (ANDROID_AUTO_ROLLOUT if automatic_review else ""),
                    automatic_review=automatic_review,
                )
            else:
                next_name = _staged_name_with_receipt(
                    staged_version,
                    notes_source=_notes_receipt_dt(staged_name),
                    started=_wide_start_dt(staged_name),
                ) + (ANDROID_AUTO_REVIEW if automatic_review else "")
                promote.submit_android(
                    client,
                    edit_id,
                    staged_version,
                    codes[0],
                    notes,
                    status="inProgress",
                    user_fraction=hop,
                    extra_codes=codes[1:],
                    base_release=staged,
                    release_name=next_name,
                    automatic_review=automatic_review,
                    retained_releases=retained_base,
                )
        except promote.PromotionError as exc:
            raise TrainError(str(exc)) from exc
        if hop >= 1.0:
            if not _sync_canary_builds([], platform="android", dry_run=dry_run):
                raise TrainError(
                    f"Android rollout {staged_version} {codes[0]} completed, but PostHog could not verify "
                    "the completed-build canary prune"
                )
            log(f"Android production rollout completed: {staged_version} {codes[0]} at 100%")
            return f"android=completed {staged_version} {codes[0]} 100%"
        if automatic_review:
            _observe_android_publication(client, next_name, codes, hop, staged_version, notes)
        log(f"Android production staged now {staged_version} {codes[0]} at {hop:.0%}")
        return f"android=staged {staged_version} {codes[0]} @{hop:.0%}"
    if advance_only:
        # The advance mode only moves a rollout that is already in flight.
        # Starting one from a candidate is the daily gate's audited job: with
        # no staged release, falling through would put an unaudited build at
        # production (the watch passes no candidate pin).
        waiting = f"; candidate {candidate.version} ({candidate.version_code}) waits for the gate" if candidate else ""
        log(f"Android live {live}; no staged rollout in flight{waiting}")
        return f"android=advance (no staged rollout in flight{waiting})"
    if candidate is None:
        if pin is not None and not pin.is_none:
            # The gate pinned an audited build the store no longer offers;
            # failing closed beats silently skipping it.
            raise TrainError(
                f"TRAIN_PIN_ANDROID {pin.version}/{pin.build} but no internal/alpha build is newer than live "
                f"{live}; refusing to select an unaudited candidate"
            )
        log(f"Android live {live}; no internal/alpha build is newer")
        return f"android=nothing (live {live})"
    if pin is not None and not pin.matches(candidate.version, candidate.version_code):
        # Same fail-closed rule as iOS: when an explicit gate pin is supplied,
        # it must still match the store; a newer internal build that appeared
        # after the audit must not be self-driven to production.
        promote.discard_play_edit(client, edit_id)
        raise TrainError(
            f"TRAIN_PIN_ANDROID {'none' if pin.is_none else f'{pin.version}/{pin.build}'} does not match the selected "
            f"candidate {candidate.version}/{candidate.version_code}; refusing to release an unaudited build"
        )
    hold = android_weekly_hold(production, candidate) or promote.submission_hold(
        "android", candidate.version, candidate.version_code
    )
    if hold:
        promote.discard_play_edit(client, edit_id)
        return f"android=hold ({candidate.version} ({candidate.version_code}): {hold})"
    if not _sampling_ready(candidate.version_code, platform="android", dry_run=dry_run):
        promote.discard_play_edit(client, edit_id)
        return f"android=hold (unverified PostHog sampling for {candidate.version_code})"
    admit_verdict = evaluate_rollout_health("android", build=candidate.version_code, stage="admit")
    if admit_verdict.should_halt:
        promote.discard_play_edit(client, edit_id)
        return f"android=blocked-health {candidate.version} ({candidate.version_code}) ({admit_verdict.summary})"
    if admit_verdict.should_hold:
        promote.discard_play_edit(client, edit_id)
        return f"android=held-health {candidate.version} ({candidate.version_code}) ({admit_verdict.summary})"
    draft = existing_production_draft(production)
    draft_codes = promote.release_codes(draft) if draft is not None else None
    if automatic_review and draft is not None and draft_codes != [candidate.version_code]:
        promote.discard_play_edit(client, edit_id)
        return "android=parked (another production draft exists)"
    if draft is not None and draft_codes == [candidate.version_code]:
        if STAGED_ROLLOUT_FRACTION is None:
            log(f"Android production draft already carries {candidate.version} ({candidate.version_code})")
            return f"android=leave draft {candidate.version} ({candidate.version_code})"
        # A legacy queue-for-human train left the selected code sitting in
        # a Play draft. In staged posture the same code converts straight
        # into the staged rollout (the track PUT replaces the draft) instead
        # of being idempotently re-left for a human on every run.
        log(
            f"Android production draft already carries {candidate.version} ({candidate.version_code}); "
            f"converting the draft into a staged rollout"
        )
    else:
        action = "staging" if STAGED_ROLLOUT_FRACTION is not None else "drafting"
        log(
            f"Android live {live}; {action} {candidate.version} ({candidate.version_code}) from {candidate.track}"
            + (f", replacing draft {draft.get('versionCodes')}" if draft else "")
        )
    release_path = ensure_release_notes(
        candidate.version, release_date, write=not dry_run, since=lambda: play_live_notes_set_at(production), store="android",
        build=candidate.version_code
    )
    if dry_run:
        if STAGED_ROLLOUT_FRACTION is not None:
            return (
                f"android=dry-run:staged {candidate.version} ({candidate.version_code}) "
                f"@{STAGED_ROLLOUT_FRACTION:.0%}"
            )
        return f"android=dry-run:draft {candidate.version} ({candidate.version_code})"
    notes = promote.require_notes(release_path, candidate.version, "android")
    try:
        promote.select_play_release(
            tracks[candidate.track], production, candidate.version, candidate.version_code, source_track=candidate.track
        )
        if STAGED_ROLLOUT_FRACTION is not None:
            next_name = _staged_name_with_receipt(
                candidate.version, notes_source=_release_notes_source(release_path)
            ) + (ANDROID_AUTO_REVIEW if automatic_review else "")
            held = promote.submit_android(
                client,
                edit_id,
                candidate.version,
                candidate.version_code,
                notes,
                status="inProgress",
                user_fraction=STAGED_ROLLOUT_FRACTION,
                release_name=next_name,
                automatic_review=automatic_review,
                hold_if_required=automatic_review,
                retained_releases=retained_base,
            )
            promote.record_review_submission("android", candidate.version, candidate.version_code)
        else:
            promote.submit_android(
                client, edit_id, candidate.version, candidate.version_code, notes, status="draft",
                release_name=_staged_name_with_receipt(candidate.version, notes_source=_release_notes_source(release_path)),
            )
    except promote.PromotionError as exc:
        raise TrainError(str(exc)) from exc
    if STAGED_ROLLOUT_FRACTION is not None:
        if held:
            log(
                f"Android production staged rollout started: {candidate.version} ({candidate.version_code}) "
                f"at {STAGED_ROLLOUT_FRACTION:.0%}; held for review submission — send it from Play Console "
                f"-> Publishing overview; haltable in Play Console"
            )
            return (
                f"android=staged {candidate.version} ({candidate.version_code}) "
                f"@{STAGED_ROLLOUT_FRACTION:.0%} (held; send for review in Play Console)"
            )
        log(
            f"Android production staged rollout started: {candidate.version} ({candidate.version_code}) "
            f"at {STAGED_ROLLOUT_FRACTION:.0%}; haltable in Play Console"
        )
        if automatic_review:
            _observe_android_publication(
                client, next_name, [candidate.version_code], STAGED_ROLLOUT_FRACTION, candidate.version, notes
            )
        _sync_canary_builds([candidate.version_code], platform="android", dry_run=dry_run)
        action = " (automatic review commit accepted)" if automatic_review else ""
        return f"android=staged {candidate.version} ({candidate.version_code}) @{STAGED_ROLLOUT_FRACTION:.0%}{action}"
    log(f"Android production draft now {candidate.version} ({candidate.version_code}); a human releases it in Play Console")
    return f"android=draft {candidate.version} ({candidate.version_code})"


# --------------------------------------------------------------------------- main


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--platform", choices=("ios", "android", "both"), default="both")
    parser.add_argument("--dry-run", action="store_true", help="read store state and print the plan; mutate nothing")
    parser.add_argument("--date", default=date.today().isoformat(), help="release date for collected notes")
    parser.add_argument(
        "--advance-rollouts",
        action="store_true",
        help=(
            "Intraday exposure-ladder mode: never submit or stage a candidate; only advance the "
            "already-released rollouts (iOS phased jump after IOS_PHASED_JUMP_HOURS, Android ladder hop "
            "after ROLLOUT_HOP_MIN_HOURS). Used by the mobile_rollout_watch.yml schedule between gate runs."
        ),
    )
    parser.add_argument(
        "--promote-beta",
        action="store_true",
        help="Auto-promote the newest processed iOS internal build to the public TestFlight beta group (Everyone).",
    )
    args = parser.parse_args(argv)
    promote_beta = args.promote_beta or str(os.environ.get("TRAIN_PROMOTE_BETA", "")).strip().lower() == "true"
    advance_only = args.advance_rollouts or str(os.environ.get("TRAIN_ADVANCE_ROLLOUTS", "")).strip().lower() == "true"
    scoped_platform = os.environ.get("TRAIN_PLATFORM", "")
    if scoped_platform not in ("", "ios", "android", "both"):
        parser.error("TRAIN_PLATFORM must be ios, android, both, or empty")
    cycle = os.environ.get("TRAIN_MODE") == "ios-cycle"
    if cycle and os.environ.get("IOS_SUBMIT_IMMEDIATELY", "true").lower() != "true":
        log("iOS immediate review cycle disabled")
        return 0
    if cycle and (scoped_platform or advance_only or promote_beta or args.platform == "android"):
        parser.error("ios-cycle cannot be combined with a scoped train, beta-only or watch")
    selected_platform = "ios" if cycle else scoped_platform or args.platform
    if args.platform not in ("both", selected_platform):
        parser.error("--platform conflicts with the admitted TRAIN_PLATFORM scope")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.date):
        parser.error("--date must be YYYY-MM-DD")
    if os.environ.get("TRAIN_IOS_URGENT") and (selected_platform != "ios" or cycle or promote_beta or advance_only):
        parser.error("urgent declaration requires an iOS-only production train")
    log(f"policy: iOS immediate review={os.environ.get('IOS_SUBMIT_IMMEDIATELY', 'true')}, "
        f"phase={IOS_PHASED_JUMP_HOURS}h, capture read timeout={ANDROID_THIN_LIMIT_HOURS}h, "
        f"Android hop minimum={release_health.VITALS_MIN_USERS} Play Vitals users")
    if promote_beta:
        try:
            summary = promote_ios_beta(dry_run=args.dry_run)
        except TrainError as exc:
            log(f"FAIL ios-beta: {exc}")
            print("TRAIN SUMMARY: ios-beta=FAILED", flush=True)
            return 1
        if summary.startswith("ios-beta=hold"):
            log(f"FAIL {summary}")
            print("TRAIN SUMMARY: ios-beta=FAILED", flush=True)
            return 1
        print(f"TRAIN SUMMARY: {summary}", flush=True)
        return 0
    canary_pin = None
    if advance_only and selected_platform in ("ios", "both"):
        try:
            canary_pin = store_pin("TRAIN_IOS_CANARY_PIN")
            if canary_pin is not None and canary_pin.is_none:
                raise TrainError("TRAIN_IOS_CANARY_PIN must identify an exact candidate")
        except TrainError as exc:
            parser.error(str(exc))
    if canary_pin is not None and not args.dry_run:
        run_ios_canary(canary_pin, retry=True)
    if advance_only and os.environ.get("TRAIN_IOS_CANARY_ONLY") == "true":
        if canary_pin is None or selected_platform != "ios":
            parser.error("canary-only mode needs iOS scope and an exact canary pin")
        return 0
    summaries = []
    failures = []
    for platform, runner in (("ios", run_ios), ("android", run_android)):
        if selected_platform not in (platform, "both"):
            continue
        try:
            summaries.append(
                runner(
                    dry_run=args.dry_run,
                    release_date=args.date,
                    advance_only=advance_only,
                    scoped_daily=bool(scoped_platform) and not advance_only,
                )
            )
        except TrainError as exc:
            if isinstance(exc.__cause__, promote.PlayReviewBlocked):
                log(str(exc))
                summaries.append(f"android=parked ({exc})")
                continue
            log(f"FAIL {platform}: {exc}")
            failures.append(f"{platform}=FAILED")
    print("TRAIN SUMMARY: " + " ".join(summaries + failures), flush=True)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
