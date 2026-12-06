#!/usr/bin/env python3
"""Daily mobile release train: self-drive the newest internal build through the stores.

Self-driving posture (2026-10-14): releases proceed once the stores approve.

iOS: the newest processed TestFlight build newer than the live App Store version
is submitted for review with AFTER_APPROVAL and phased release after its exact
Everyone (external TestFlight) beta soak and PostHog sampling are verified. The watch pauses on a
confirmed health breach. A health HOLD skips the 12-hour jump and leaves Apple's
native phased rollout active. Only operators resume a paused rollout. An approved version still pending release must pass the same
admission gates before the worker attaches its phase and requests release.

Android: the newest build on the Play internal/alpha tracks that is newer than the live
production release is written to production as a staged rollout at 10% (haltable in Play
Console). Advancement requires an explicit ceiling for the staged version code and moves
at most one ladder hop per run (10% -> 50% -> full). Every advancing action stamps a
minute-precision gate receipt into the release name so a retry inside the observation
window cannot hop twice. Automatic Android review requires a matching TRAIN_PIN_ANDROID
and checks Play publication before starting each observation window. If Play requires a held
edit, a fresh 10% submission can fall back to held mode and any blocked hop parks.
TRAIN_ANDROID_AUTO_SUBMIT=false restores the legacy held train, including its guarded
same-fraction supersede for a strictly newer gate-pinned candidate.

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
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Callable, Iterable, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))

import mobile_capture_health as capture_health  # noqa: E402
import mobile_release_health as release_health  # noqa: E402
import mobile_store_promote as promote  # noqa: E402
import mobile_testflight_canary as testflight  # noqa: E402

IOS_PUBLIC_BETA_GROUP = "Everyone"
IOS_BETA_GROUP_BUILD_PAGES = 10  # x200 builds; the group listing keeps expired builds
IOS_BETA_MIN_SOAK_HOURS = 20.0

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
PENDING_STATE = "PENDING_DEVELOPER_RELEASE"
LIVE_STATE = "READY_FOR_SALE"
PLAY_SOURCE_TRACKS = ("internal", "alpha")
ACTIVE_PLAY_STATUSES = ("completed", "inProgress")
STATE_POLL_SECONDS = 5
STATE_POLL_ATTEMPTS = 24
# Self-driving release posture (since 2026-10-14; intraday ladder since 2026-10-17):
# submissions release on approval. The brakes: iOS automatic phased rollout is
# pausable in App Store Connect, Android staged rollout is haltable in Play.
# Flip RELEASE_TYPE back to "MANUAL" / PHASED_RELEASE to False /
# STAGED_ROLLOUT_FRACTION to None to restore the queue-for-human behavior.
RELEASE_TYPE = "AFTER_APPROVAL"
PHASED_RELEASE = True
# Android starts at 10% and advances one step per four-hour observation
# window. A halted rollout always waits for a human. Setting the initial
# fraction to None parks any in-flight rollout for the queue-for-human rollback.
STAGED_ROLLOUT_FRACTION = promote.ANDROID_INITIAL_ROLLOUT_FRACTION
STAGED_ROLLOUT_LADDER = (0.10, 0.50, 1.0)
# Add a code or raise its cap only in a reviewed PR citing David's explicit
# Multica authorization for that exact code and fraction.
# 1698 (1.0.605) -> 1.0: David, 2026-12-05 (SCA-6956 RULING comment); every hop
# needs the observation window and health gate; full sample floors apply at 10% and above.
ANDROID_ROLLOUT_CEILINGS = {1698: Decimal("1")}
# Apple's phased release starts at 1% and reaches 100% only on day 7, and its
# schedule is not customizable. The train therefore releases to everyone once
# the live rollout has been observable for this many hours: PATCH
# appStoreVersionPhasedReleases/{id} to COMPLETE ("release to everyone"; the
# to-one relationship path is read-only and answers DELETE with 405). With the
# gate running every ~4 hours, a candidate gets audited at least twice inside
# this window before the jump. Only an ACTIVE rollout jumps: a PAUSED one is the
# operator brake, and completing it would end their hold on a rollout they stopped.
IOS_PHASED_JUMP_HOURS = 12.0
# Minimum gap between two advancing actions on the same staged rollout (the
# observation window between exposure steps; the operator gate audits every
# ~4 hours, so each step is audited before the next one fires).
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
GATE_RECEIPT_RE = re.compile(r"\(gate (\d{4}-\d{2}-\d{2})-(\d{4})(\d{2})?\)")
ANDROID_AUTO_REVIEW = " (daily review)"
ANDROID_AUTO_ROLLOUT = " (daily rollout)"
PLAY_PUBLISHED = "RELEASE_LIFECYCLE_STATE_PUBLISHED"
PLAY_PUBLISH_ATTEMPTS = 3
PLAY_PUBLISH_POLL_SECONDS = 5
PLAY_WINDOW_WAIT_SECONDS = 30
GATE_RECEIPT_LEGACY_RE = re.compile(r"\(gate (\d{4}-\d{2}-\d{2})\)")


def _gate_receipt_dt(name: str) -> datetime | None:
    """Parse a release-name gate receipt into an aware UTC datetime (None if absent)."""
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


def capture_health_hold(platform: str, *, build: str | None, allow_override: bool = True) -> str | None:
    """Why a rollout hop must hold on capture health, or None to proceed.

    Legacy capture-health check (mobile_capture_health.py), kept for backwards
    compatibility and explicit tests. Unified rollout gating flows through
    `evaluate_rollout_health`, which checks Play Vitals, Crashlytics BQ, and
    reweighted capture health.
    """
    if allow_override:
        verdict = capture_health.check_rollout(platform, build=build)
    else:
        env = dict(os.environ)
        env.pop(capture_health.OVERRIDE_ENV, None)
        verdict = capture_health.check_rollout(platform, build=build, env=env)
    log(f"{platform} capture health: {verdict.reason}")
    return verdict.reason if verdict.hold else None


def evaluate_rollout_health(
    platform: str,
    *,
    build: str | None,
    stage: str = "hop",
) -> release_health.HealthVerdict:
    """Evaluate unified release health (Play Vitals + Crashlytics BQ + capture health).

    Returns a HealthVerdict with action in ("proceed", "hold", "halt"):
    - proceed: healthy (or admitted under the thin-sample rule on stage="admit").
    - hold:    unreadable API / missing telemetry; hold exposure, do not halt.
    - halt:    confirmed regression breach; block admission or auto-halt/pause.
    """
    verdict = release_health.evaluate_build(platform, build, stage=stage)
    log(f"{platform} release health ({stage}): [{verdict.action.upper()}] {verdict.summary}")
    return verdict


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
    if candidate is None:
        return IOSPlan("nothing", f"no processed TestFlight build is newer than live {state.live_version}")
    if pending is not None:
        if state.candidate_version_id == pending.id:
            return IOSPlan(
                "leave",
                f"{pending.version} is approved and waiting for a human release with the newest build "
                f"{candidate.build_number}",
            )
        if promote.version_parts(pending.version) > promote.version_parts(candidate.version):
            raise TrainError(
                f"pending version {pending.version} is newer than the newest TestFlight build "
                f"{candidate.version} ({candidate.build_number}); release {pending.version} by hand, never reject it"
            )
        # Apple completes the review submission on approval and refuses to
        # cancel it (409), and the API cannot developer-reject or release the
        # version either, so only a human in App Store Connect can clear it.
        return IOSPlan(
            "blocked",
            f"ACTION REQUIRED: {pending.version} is approved but unreleased and the newer build "
            f"{candidate.build_number} ({candidate.version}) cannot be submitted until a human releases "
            f"{pending.version} or rejects its binary in App Store Connect",
        )
    return IOSPlan(
        "submit", f"submitting build {candidate.build_number} ({candidate.version}) for review", submit=candidate
    )


def asc_json(*args: str, timeout: int = 180) -> object:
    command = ["app-store-connect", *args, "--json"]
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=True, timeout=timeout)
    except subprocess.CalledProcessError as exc:
        raise TrainError(f"App Store Connect command failed: {' '.join(args[:3])}\n{exc.stderr[-2000:]}") from exc
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise TrainError(f"App Store Connect command did not complete: {' '.join(args[:3])}: {exc}") from exc
    if not result.stdout.strip():
        return None
    try:
        return json.loads(result.stdout)
    except ValueError as exc:
        raise TrainError(f"App Store Connect returned invalid JSON for {' '.join(args[:3])}") from exc


def _attributes(resource: object) -> dict[str, object]:
    if not isinstance(resource, dict) or not isinstance(resource.get("attributes"), dict):
        raise TrainError("App Store Connect returned an invalid resource")
    return resource["attributes"]


def _resource_id(resource: object) -> str:
    if not isinstance(resource, dict) or not isinstance(resource.get("id"), str) or not resource["id"]:
        raise TrainError("App Store Connect resource has no id")
    return resource["id"]


def _resource_list(payload: object) -> list[object]:
    if payload is None:
        return []
    if not isinstance(payload, list):
        raise TrainError("App Store Connect returned a non-list result")
    return payload


def ios_versions_in_state(asc: Callable[..., object], state: str) -> list[IOSVersion]:
    payload = asc("apps", "app-store-versions", APP_ID, "--platform", "IOS", "--state", state)
    versions = []
    for resource in _resource_list(payload):
        attrs = _attributes(resource)
        version = attrs.get("versionString")
        if not isinstance(version, str):
            raise TrainError("App Store version has no version string")
        versions.append(IOSVersion(_resource_id(resource), version, str(attrs.get("appStoreState"))))
    return versions


def ios_prerelease_versions(asc: Callable[..., object]) -> list[str]:
    payload = asc("apps", "pre-release-versions", APP_ID)
    versions = []
    for resource in _resource_list(payload):
        attrs = _attributes(resource)
        if attrs.get("platform") not in (None, "IOS"):
            continue
        version = strict_version(attrs.get("version"))
        if version:
            versions.append(version)
    return versions


def ios_valid_builds(asc: Callable[..., object], version: str) -> list[tuple[int, str]]:
    payload = asc(
        "builds",
        "list",
        "--app-id",
        APP_ID,
        "--platform",
        "IOS",
        "--pre-release-version",
        version,
        "--processing-state",
        "VALID",
        "--not-expired",
    )
    builds = []
    for resource in _resource_list(payload):
        attrs = _attributes(resource)
        number = attrs.get("version")
        if not isinstance(number, str) or not promote.BUILD_RE.fullmatch(number):
            raise TrainError(f"TestFlight build for {version} has an invalid build number")
        if (attrs.get("processingState") != "VALID" or attrs.get("expired", False)
                or attrs.get("buildAudienceType") == "INTERNAL_ONLY"):
            continue
        builds.append((int(number), _resource_id(resource)))
    return builds


def ios_candidate(asc: Callable[..., object], live_version: str) -> IOSCandidate | None:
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


def ios_build_version_id(asc: Callable[..., object], build_id: str) -> str | None:
    """App Store version the build is attached to, or None when it was never submitted."""
    try:
        payload = asc("builds", "app-store-version", build_id)
    except TrainError:
        return None
    if payload is None:
        return None
    return _resource_id(payload)


def fetch_ios_state(asc: Callable[..., object]) -> IOSState:
    live_versions = ios_versions_in_state(asc, LIVE_STATE)
    live_version = newest_version(v.version for v in live_versions)
    if live_version is None:
        raise TrainError("App Store Connect reports no live (READY_FOR_SALE) iOS version")
    in_flight = tuple(v for state in IN_FLIGHT_STATES for v in ios_versions_in_state(asc, state))
    pending = tuple(ios_versions_in_state(asc, PENDING_STATE))
    candidate = ios_candidate(asc, live_version)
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
    token = _asc_rest_token()
    url = (
        "https://api.appstoreconnect.apple.com/v1/appStoreVersions/"
        f"{live_version_id}/appStoreVersionPhasedRelease"
    )
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise TrainError(f"App Store Connect phased-release lookup failed for {live_version_id}: HTTP {exc.code}") from exc
    except (urllib.error.URLError, ValueError) as exc:
        raise TrainError(f"App Store Connect phased-release lookup failed for {live_version_id}: {exc}") from exc
    if isinstance(payload, dict) and "data" in payload and payload["data"] is None:
        # Apple answers a to-one relationship with no phased release as 200 `"data": null`
        # (seen live 2026-10-15 for 1.0.562, released MANUAL), not 404: no rollout, no pause.
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
        raise TrainError(f"App Store Connect phased-release lookup returned an invalid resource for {live_version_id}")
    return payload["data"]


def ios_version_build(version_id: str) -> dict[str, object] | None:
    """The exact build resource attached to an App Store version, or None.

    Reads GET /v1/appStoreVersions/{id}/build. The capture-health hold judges
    the exact store build, never a same-version TestFlight sibling; an
    unreadable build returns None, and the hold then fails closed.
    """
    try:
        token = _asc_rest_token()
        url = f"https://api.appstoreconnect.apple.com/v1/appStoreVersions/{version_id}/build"
        request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(request, timeout=60) as response:
            payload = json.load(response)
        data = payload.get("data") if isinstance(payload, dict) else None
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
    return str(_attributes(phased).get("phasedReleaseState")) == "PAUSED"


def _phased_started_at(phased: dict[str, object]) -> datetime:
    started = _attributes(phased).get("startDate")
    if not isinstance(started, str) or not started.endswith("Z"):
        raise TrainError(f"phased release has no readable startDate: {started!r}")
    return datetime.strptime(started, "%Y-%m-%dT%H:%M:%S%z")


def ios_phased_release_should_complete(live_version_id: str, *, now: datetime | None = None) -> tuple[bool, str]:
    """Whether the live phased rollout should be released to everyone right now.

    True after IOS_PHASED_JUMP_HOURS with the rollout still ACTIVE (COMPLETE is
    Apple's "release to everyone"). A PAUSED rollout is the operator brake and
    never jumps; any other state (COMPLETE, INACTIVE, or one Apple adds later)
    is not a live rollout to advance. Anything unreadable fails closed (False
    with the reason — never True on an error).
    The jump also waits on capture health for the live version's exact build
    (ios_version_build_number, capture_health_hold).
    """
    now = now or datetime.now(timezone.utc)
    try:
        phased = ios_phased_release(live_version_id)
    except TrainError as exc:
        return False, str(exc)
    if phased is None:
        return False, "no phased release"
    attrs = _attributes(phased)
    state = str(attrs.get("phasedReleaseState"))
    if state == "PAUSED":
        return False, "phased rollout is PAUSED — the operator brake"
    if state != "ACTIVE":
        return False, f"phased rollout is {state}, not ACTIVE"
    try:
        started = _phased_started_at(phased)
    except TrainError as exc:
        return False, str(exc)
    age_hours = (now - started).total_seconds() / 3600
    if age_hours < IOS_PHASED_JUMP_HOURS:
        return False, f"phased rollout is {age_hours:.1f}h old (< {IOS_PHASED_JUMP_HOURS:g}h observation window)"
    hold = capture_health_hold("ios", build=ios_version_build_number(live_version_id))
    if hold:
        return False, f"phased rollout is {age_hours:.1f}h old; held on capture health: {hold}"
    return True, f"phased rollout is {age_hours:.1f}h old; releasing to everyone"


def _patch_phased_release(live_version_id: str, target_state: str) -> None:
    """PATCH the live version's phased rollout to target_state (COMPLETE or PAUSED) and read back."""
    phased = ios_phased_release(live_version_id)
    if phased is None or not isinstance(phased.get("id"), str):
        raise TrainError(f"App Store Connect phased release for {live_version_id} has no readable id")
    phased_id = phased["id"]
    token = _asc_rest_token()
    url = f"https://api.appstoreconnect.apple.com/v1/appStoreVersionPhasedReleases/{phased_id}"
    body = json.dumps(
        {
            "data": {
                "type": "appStoreVersionPhasedReleases",
                "id": phased_id,
                "attributes": {"phasedReleaseState": target_state},
            }
        }
    ).encode()
    request = urllib.request.Request(
        url,
        data=body,
        method="PATCH",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as exc:
        raise TrainError(
            f"App Store Connect phased-release {target_state} failed for {live_version_id}: HTTP {exc.code}"
        ) from exc
    except (urllib.error.URLError, ValueError) as exc:
        raise TrainError(
            f"App Store Connect phased-release {target_state} failed for {live_version_id}: {exc}"
        ) from exc
    data = payload.get("data") if isinstance(payload, dict) else None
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


def ios_phased_release_action(
    live_version_id: str, *, now: datetime | None = None
) -> tuple[str, str]:
    """Return (action, reason) for the live iOS phased rollout: complete | pause | hold | none.

    A confirmed breach pauses immediately. A health HOLD at the jump window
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
        return "none", "phased rollout is PAUSED — the operator brake"
    if state != "ACTIVE":
        return "none", f"phased rollout is {state}, not ACTIVE"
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
        return "none", f"phased rollout is {age_hours:.1f}h old (< {IOS_PHASED_JUMP_HOURS:g}h observation window)"
    if verdict.should_hold:
        return "hold", f"phased jump held at {age_hours:.1f}h: {verdict.summary}"
    return "complete", f"phased rollout is {age_hours:.1f}h old; releasing to everyone"


def _asc_rest_json(method: str, path: str, body: dict[str, object] | None = None) -> tuple[int, dict[str, object]]:
    """Direct App Store Connect REST JSON helper using the signed ES256 JWT."""
    token = _asc_rest_token()
    url = path if path.startswith("https://") else f"https://api.appstoreconnect.apple.com{path}"
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Authorization": f"Bearer {token}"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw = response.read().decode("utf-8", errors="replace")
            return response.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw) if raw.strip() else {}
        except ValueError:
            payload = {"raw": raw[:300]}
        return exc.code, payload
    except (urllib.error.URLError, ValueError) as exc:
        raise TrainError(f"App Store Connect REST {method} {path} failed: {exc}") from exc


def newest_ios_testflight_build(asc: Callable[..., object]) -> IOSCandidate | None:
    """Newest processed (VALID, not expired) TestFlight build across all pre-release versions."""
    versions = sorted(set(ios_prerelease_versions(asc)), key=promote.version_parts, reverse=True)
    for version in versions:
        builds = ios_valid_builds(asc, version)
        if builds:
            number, build_id = max(builds)
            return IOSCandidate(build_id, version, number)
    return None


def ios_external_beta_group(rest_call, name: str) -> str:
    status, payload = rest_call(
        "GET",
        f"/v1/betaGroups?filter%5Bapp%5D={APP_ID}&filter%5Bname%5D={urllib.parse.quote(name, safe='')}",
    )
    if status != 200:
        raise TrainError(f"App Store Connect betaGroups lookup failed for {name!r}: HTTP {status}")
    groups = [group for group in payload.get("data", []) if _attributes(group).get("name") == name]
    if len(groups) != 1 or _attributes(groups[0]).get("isInternalGroup") is not False:
        raise TrainError(f"expected exactly one external TestFlight group named {name!r}")
    return _resource_id(groups[0])


def ios_beta_readback(rest_call, build_id: str, group_id: str) -> tuple[bool, bool, str]:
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
        return member, False, "beta build is expired or unprocessed"
    if not member:
        # A truncated relationship list cannot establish removal.
        total = (groups.get("meta") or {}).get("paging", {}).get("total", len(members))
        if (groups.get("links") or {}).get("next") or total > len(members) or len(members) >= 50:
            raise TrainError("App Store Connect beta group membership is incomplete")
        return False, False, "exact build is absent from the external beta group"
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
        return True, False, f"external beta state {external_state} is not installable"
    return True, True, "external beta is installable"


def ios_beta_soak_storage(build_id: str, group_id: str):
    bucket = os.environ.get("TRAIN_IOS_BETA_SOAK_BUCKET", "").strip()
    if not bucket:
        raise TrainError("TRAIN_IOS_BETA_SOAK_BUCKET is not configured")
    credentials = os.environ.get("TRAIN_IOS_BETA_SOAK_GCP_SERVICE_ACCOUNT_CREDENTIALS", "").strip()
    if not credentials:
        raise TrainError("TRAIN_IOS_BETA_SOAK_GCP_SERVICE_ACCOUNT_CREDENTIALS is not configured")
    # Do not silently reuse the Play/BigQuery service account from Codemagic's
    # shared environment groups; the soak receipt writer has its own IAM scope.
    account = release_health.load_gcp_service_account({"GCLOUD_SERVICE_ACCOUNT_CREDENTIALS": credentials})
    if account is None:
        raise TrainError("iOS beta soak storage credentials are missing")
    token = release_health.mint_gcp_access_token(account, ["https://www.googleapis.com/auth/devstorage.read_write"])
    object_path = "/".join(urllib.parse.quote(part, safe="") for part in (APP_ID, group_id, build_id))
    url = f"https://storage.googleapis.com/{urllib.parse.quote(bucket, safe='')}/ios-beta-soak/{object_path}"

    def request(method: str, generation: str | None = None, observed_at: str = ""):
        headers = {"Authorization": f"Bearer {token}"}
        if generation is not None:
            headers["x-goog-if-generation-match"] = generation
        if method == "PUT":
            # An ineligible observation replaces the old qualifying record with a tombstone.
            headers["x-goog-meta-first-observed-at"] = observed_at
        request = urllib.request.Request(url, data=b"" if method == "PUT" else None, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return response.headers
        except urllib.error.HTTPError as exc:
            if method == "HEAD" and generation is None and exc.code == 404:
                return {}
            raise TrainError(f"iOS beta soak storage {method} returned HTTP {exc.code}") from exc

    return request


def observe_ios_beta(
    build_id: str, group_id: str, *, dry_run: bool, rest_call, now: datetime | None = None,
) -> tuple[bool, bool, str]:
    storage = ios_beta_soak_storage(build_id, group_id)
    receipt = storage("HEAD")
    generation = receipt["x-goog-generation"] if receipt else "0"
    member, installable, reason = ios_beta_readback(rest_call, build_id, group_id)
    previous = receipt.get("x-goog-meta-first-observed-at", "")
    if not installable:
        if not dry_run and (previous or generation == "0"):
            storage("PUT", generation, "")
        return member, False, reason

    now = now or datetime.now(timezone.utc)
    try:
        first = datetime.fromisoformat(previous)
    except ValueError:
        first = None
    if first is None or first.utcoffset() != timedelta(0) or first > now:
        if not dry_run:
            storage("PUT", generation, now.isoformat())
        return member, False, "no valid durable beta soak timestamp; requires a new 20h observation"
    age = now - first
    hours = age.total_seconds() / 3600
    ready = age >= timedelta(hours=IOS_BETA_MIN_SOAK_HOURS)
    if ready:
        # Reject a receipt invalidated by another worker during the ASC readback.
        storage("HEAD", generation)
    return member, ready, f"external beta soak {hours:.1f}h / {IOS_BETA_MIN_SOAK_HOURS:g}h"


BETA_READBACK_ERRORS = (
    TrainError, release_health.ReleaseHealthError, testflight.CanaryError,
    OSError, KeyError, ValueError, TypeError, AttributeError,
)


def ios_build_beta_soak_ready(build_id: str, *, dry_run: bool) -> tuple[bool, str]:
    try:
        group_id = ios_external_beta_group(_asc_rest_json, IOS_PUBLIC_BETA_GROUP)
        _, ready, reason = observe_ios_beta(build_id, group_id, dry_run=dry_run, rest_call=_asc_rest_json)
    except BETA_READBACK_ERRORS as exc:
        return False, f"beta soak evidence unavailable: {exc}"
    return ready, reason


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

    Promoting build N+1 does not remove build N from the group, so testers on
    N keep sending telemetry; keep every installable group build in the iOS
    canaryBuilds list instead of dropping it to 2% sampling. A truncated or
    unreadable listing fails closed (the caller holds).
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
    asc: Callable[..., object] = asc_json,
    rest_call: Callable[..., tuple[int, dict[str, object]]] = _asc_rest_json,
) -> str:
    """Auto-promote the exact newest processed iOS build NEWER than live to the external beta group.

    Never selects or re-adds the 100%-rolled-out live App Store build to
    PostHog canaryBuilds (F5); when no build is newer than live, prunes any
    completed live build from PostHog canaryBuilds back to 2% sampling.
    """
    target_group = (group_name or os.environ.get("TRAIN_IOS_BETA_GROUP") or IOS_PUBLIC_BETA_GROUP).strip()
    if not target_group:
        raise TrainError("iOS public beta group name is required")
    for name in ("APP_STORE_CONNECT_ISSUER_ID", "APP_STORE_CONNECT_KEY_IDENTIFIER", "APP_STORE_CONNECT_PRIVATE_KEY"):
        if not os.environ.get(name):
            raise TrainError(f"missing App Store Connect credential: {name}")

    live_versions = ios_versions_in_state(asc, LIVE_STATE)
    live_ver = newest_version(v.version for v in live_versions)

    candidate = ios_candidate(asc, live_ver) if live_ver else newest_ios_testflight_build(asc)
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
        try:
            canary_set.extend(ios_beta_group_sampling_builds(rest_call, ios_external_beta_group(rest_call, target_group)))
        except BETA_READBACK_ERRORS as exc:
            return f"ios-beta=hold (cannot reconcile iOS beta group sampling: {exc})"
        if not _sync_canary_builds(canary_set, platform="ios", dry_run=dry_run):
            return "ios-beta=hold (PostHog sampling reconciliation failed)"
        return f"ios-beta=nothing (no processed TestFlight build newer than live {live_ver or 'none'})"

    try:
        group_id = ios_external_beta_group(rest_call, target_group)
        canary_set.extend(ios_beta_group_sampling_builds(rest_call, group_id))
        already, _, reason = observe_ios_beta(candidate.build_id, group_id, dry_run=dry_run, rest_call=rest_call)
    except BETA_READBACK_ERRORS as exc:
        return f"ios-beta=hold (beta readback or soak record unavailable: {exc})"
    log(f"iOS beta {candidate.build_number}: {reason}")
    canary_set.append(str(candidate.build_number))
    if not _sync_canary_builds(canary_set, platform="ios", dry_run=dry_run):
        return f"ios-beta=hold (unverified PostHog sampling for {candidate.build_number})"
    if already:
        if not dry_run:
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
        _, _, reason = observe_ios_beta(candidate.build_id, group_id, dry_run=False, rest_call=rest_call)
        log(f"iOS beta {candidate.build_number}: {reason}")
    except BETA_READBACK_ERRORS as exc:
        log(f"iOS beta {candidate.build_number}: soak evidence unavailable after promotion ({exc})")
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
    token = _asc_rest_token()
    url = "https://api.appstoreconnect.apple.com/v1/appStoreVersionReleaseRequests"
    body = json.dumps(
        {
            "data": {
                "type": "appStoreVersionReleaseRequests",
                "relationships": {"appStoreVersion": {"data": {"type": "appStoreVersions", "id": version_id}}},
            }
        }
    ).encode()
    request = urllib.request.Request(
        url, data=body, method="POST", headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            if response.status != 201:
                raise TrainError(f"release request for {version}: unexpected HTTP {response.status}")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            payload = json.load(exc)
            detail = str(payload.get("errors", [{}])[0].get("detail", ""))[:300]
        except Exception:
            pass
        raise TrainError(f"App Store Connect release request failed for {version}: HTTP {exc.code} {detail}") from exc
    except (urllib.error.URLError, ValueError) as exc:
        raise TrainError(f"App Store Connect release request failed for {version}: {exc}") from exc


def _attach_phased_release(version_id: str) -> None:
    """Enable the automatic phased rollout on a not-yet-released version (day 1 = 1%)."""
    token = _asc_rest_token()
    url = "https://api.appstoreconnect.apple.com/v1/appStoreVersionPhasedReleases"
    body = json.dumps(
        {
            "data": {
                "type": "appStoreVersionPhasedReleases",
                "attributes": {"phasedReleaseState": "ACTIVE"},
                "relationships": {"appStoreVersion": {"data": {"type": "appStoreVersions", "id": version_id}}},
            }
        }
    ).encode()
    request = urllib.request.Request(
        url, data=body, method="POST", headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            if response.status != 201:
                raise TrainError(f"phased-release create for {version_id}: unexpected HTTP {response.status}")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            payload = json.load(exc)
            detail = str(payload.get("errors", [{}])[0].get("detail", ""))[:300]
        except Exception:
            pass
        raise TrainError(f"App Store Connect phased-release create failed for {version_id}: HTTP {exc.code} {detail}") from exc
    except (urllib.error.URLError, ValueError) as exc:
        raise TrainError(f"App Store Connect phased-release create failed for {version_id}: {exc}") from exc


def ios_live_locales(asc: Callable[..., object], live_version_id: str) -> list[str]:
    payload = asc("app-store-versions", "localizations", live_version_id)
    locales = []
    for resource in _resource_list(payload):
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


def _resolve_key_ref(raw: str) -> str:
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
        except OSError as exc:
            raise TrainError(f"App Store Connect key reference @file: is unreadable ({type(exc).__name__})") from exc
    if value.startswith("@env:"):
        name = value[len("@env:") :]
        resolved = os.environ.get(name, "")
        if not resolved:
            raise TrainError(f"App Store Connect key reference @env:{name} is empty")
        return _resolve_key_ref(resolved)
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


def _asc_rest_token() -> str:
    """ES256 JWT for the App Store Connect REST API (kid must be a JWT header)."""
    import base64

    issuer = os.environ.get("APP_STORE_CONNECT_ISSUER_ID", "")
    key_id = os.environ.get("APP_STORE_CONNECT_KEY_IDENTIFIER", "")
    pem = os.environ.get("APP_STORE_CONNECT_PRIVATE_KEY", "")
    if not (issuer and key_id and pem):
        raise TrainError("missing App Store Connect credential for REST lookup")
    log(f"App Store Connect key text: {_pem_shape(pem)}")
    pem = _normalize_pem(_resolve_key_ref(pem))
    header = {"alg": "ES256", "kid": key_id, "typ": "JWT"}
    now = int(time.time())
    claims = {"iss": issuer, "iat": now, "exp": now + 1200, "aud": "appstoreconnect-v1"}
    encode = lambda obj: base64.urlsafe_b64encode(
        json.dumps(obj, separators=(",", ":")).encode()
    ).rstrip(b"=").decode()
    signing_input = f"{encode(header)}.{encode(claims)}"
    der = None
    # The cryptography path fails in more ways than ImportError: some CI
    # OpenSSL builds deserialize the import and then reject Apple's p8 EC
    # container at key-load time (unsupported key type / explicit EC
    # parameters). Any failure there must fall through to the openssl CLI,
    # which signs these keys fine — the Codemagic publishing steps use the
    # same key material successfully on the same machine.
    try:
        from cryptography.hazmat.primitives.serialization import load_pem_private_key

        key = load_pem_private_key(pem.encode(), password=None)
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives import hashes

        der = key.sign(signing_input.encode(), ec.ECDSA(hashes.SHA256()))
    except Exception as exc:
        log(f"cryptography could not load/sign the App Store Connect key ({type(exc).__name__}); falling back to openssl CLI")
        import subprocess
        import tempfile

        with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False) as key_file:
            key_file.write(pem)
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as data_file:
            data_file.write(signing_input)
        try:
            result = subprocess.run(
                ["openssl", "dgst", "-sha256", "-sign", key_file.name, data_file.name],
                capture_output=True,
                check=True,
                timeout=30,
            )
            der = result.stdout
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as cli_exc:
            stderr = getattr(cli_exc, "stderr", b"") or b""
            detail = stderr.decode("utf-8", "replace").strip().splitlines()[:3] if isinstance(stderr, bytes) else []
            raise TrainError(
                f"could not sign the App Store Connect REST token (cryptography: {exc}; openssl: {cli_exc} {detail})"
            ) from cli_exc
        finally:
            os.unlink(key_file.name)
            os.unlink(data_file.name)
    r, s = _der_ecdsa_sig_to_raw(der)
    return f"{signing_input}.{base64.urlsafe_b64encode(r + s).rstrip(b'=').decode()}"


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


def wait_for_version_state(asc: Callable[..., object], version_id: str, expected: str) -> None:
    for _ in range(STATE_POLL_ATTEMPTS):
        state = str(_attributes(asc("app-store-versions", "get", version_id)).get("appStoreState"))
        if state == expected:
            return
        log(f"version {version_id} is {state}; waiting for {expected}")
        time.sleep(STATE_POLL_SECONDS)
    raise TrainError(f"App Store version {version_id} did not reach {expected}")


def ensure_release_notes(version: str, release_date: str, *, write: bool) -> Path:
    """Fold any unreleased fragments into releases/<version>.json so notes are never empty."""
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
        changelog.collect(version, release_date)
    except changelog.ChangelogError as exc:
        raise TrainError(f"release notes for {version} are unavailable: {exc}") from exc
    if fragments:
        log(
            f"collected {len(fragments)} unreleased fragment(s) into releases/{version}.json in this checkout only; "
            f"commit the same with `python3 .github/scripts/mobile-changelog.py collect --version {version}`"
        )
    return release_path


def _live_version_id(asc: Callable[..., object], state: IOSState) -> str:
    return next(v.id for v in ios_versions_in_state(asc, LIVE_STATE) if v.version == state.live_version)


def check_ios_replacement(candidate: IOSCandidate) -> None:
    """Preserve the attached binary unless Release records the blocking fix."""
    try:
        token = _asc_rest_token()
        matches = list(testflight.versions(lambda path: testflight.asc_request(token, path), APP_ID, versionString=candidate.version))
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
        token = _asc_rest_token()

        def request(path, *args):
            return testflight.asc_request(token, path, *args)

        if retry:
            # The initial operator audit already checked the exact candidate.
            # Scheduled retries refresh the existing per-build regression check.
            hold = capture_health_hold("ios", build=pin.build, allow_override=False)
            if hold:
                receipt.update(outcome="hold", reason=hold)
                return

        def current_build():
            # Read the current submitted or public version and its exact build
            # as a single App Store Connect snapshot. An upload alone can
            # neither become a canary nor displace the pinned App Store build.
            states = (*IN_FLIGHT_STATES, PENDING_STATE, LIVE_STATE)
            rows = list(testflight.versions(request, APP_ID, appStoreState=",".join(states)))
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

        outcome, member, external_state = testflight.reconcile(request, current_build)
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
    asc: Callable[..., object] = asc_json,
) -> str:
    pin = store_pin("TRAIN_PIN_IOS")
    scoped_pin = _scoped_candidate_pin("TRAIN_PIN_IOS", pin, dry_run=dry_run) if scoped_daily else None
    for name in ("APP_STORE_CONNECT_ISSUER_ID", "APP_STORE_CONNECT_KEY_IDENTIFIER", "APP_STORE_CONNECT_PRIVATE_KEY"):
        if not os.environ.get(name):
            raise TrainError(f"missing App Store Connect credential: {name}")
    state = fetch_ios_state(asc)
    if scoped_pin is not None:
        selected = (state.candidate.version, str(state.candidate.build_number)) if state.candidate is not None else None
        _require_candidate_match("TRAIN_PIN_IOS", scoped_pin, selected)
    live_id = _live_version_id(asc, state)
    plan = None if advance_only else plan_ios(state)
    if scoped_daily and plan is not None and plan.action == "blocked":
        # The approval is outside this dispatch's audited scope.
        return f"ios=hold ({plan.reason})"
    jump_note = "phased release disabled"
    if PHASED_RELEASE:
        phased_action, jump_reason = ios_phased_release_action(live_id)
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
        if phased_action == "hold" and advance_only:
            return f"ios=hold ({jump_reason})"
        if phased_action == "complete":
            if dry_run:
                log("DRY RUN: would complete the live phased rollout (release to everyone)")
                jump_note = "would release to everyone now (dry run)"
            else:
                _complete_phased_release(live_id)
                review_builds = [ios_version_build_number(v.id) for v in (*state.in_flight, *state.pending)]
                try:
                    # Keep every installable external beta (Everyone) build sampled while
                    # pruning the completed rollout (same rule as promote-beta).
                    beta_builds = ios_beta_group_sampling_builds(
                        _asc_rest_json, ios_external_beta_group(_asc_rest_json, IOS_PUBLIC_BETA_GROUP)
                    )
                except BETA_READBACK_ERRORS as exc:
                    beta_builds = None
                    log(f"PostHog pruning deferred: external beta group builds are unreadable ({exc})")
                if beta_builds is not None and all(review_builds):
                    review_builds.extend(beta_builds)
                    if state.candidate:
                        review_builds.append(str(state.candidate.build_number))
                    _sync_canary_builds(review_builds, platform="ios", dry_run=False)
                elif beta_builds is not None:
                    log("PostHog pruning deferred: a production review build is unreadable")
                log("released the live phased rollout to everyone (jump to 100%)")
                jump_note = "released to everyone (jump to 100%)"
    if advance_only:
        return f"ios=advance ({jump_note})"
    assert plan is not None
    log(f"iOS live {state.live_version}; plan={plan.action}: {plan.reason}")
    if plan.submit is None:
        pending = state.pending[0] if state.pending else None
        if pending is not None and plan.action in ("blocked", "leave") and PHASED_RELEASE:
            if ios_phased_release_paused(live_id):
                return (
                    f"ios=hold (live {state.live_version} phased rollout is PAUSED — the operator brake; "
                    f"releasing approved {pending.version} is deferred until it is resumed)"
                )
            attached = ios_version_build(pending.id)
            if attached is None:
                return f"ios=hold (exact approved build for {pending.version} is unreadable)"
            pending_build = str(_attributes(attached)["version"])
            soak_ok, soak_reason = ios_build_beta_soak_ready(_resource_id(attached), dry_run=dry_run)
            if not soak_ok:
                return f"ios=waiting-beta-soak {pending.version} ({pending_build}) ({soak_reason})"
            if not _sampling_ready(pending_build, platform="ios", dry_run=dry_run):
                return f"ios=hold (unverified PostHog sampling for {pending_build})"
            pending_verdict = evaluate_rollout_health("ios", build=pending_build, stage="admit")
            if pending_verdict.should_halt:
                return f"ios=blocked-health {pending.version} ({pending_build}) ({pending_verdict.summary})"
            if pending_verdict.should_hold:
                return f"ios=held-health {pending.version} ({pending_build}) ({pending_verdict.summary})"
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
    if PHASED_RELEASE and ios_phased_release_paused(live_id):
        # The operator paused the live version's phased rollout in App Store
        # Connect — the documented post-release brake. Hold the whole iOS
        # train while the brake is on: submitting the candidate now would
        # release it on approval regardless of the pause.
        return (
            f"ios=hold (live {state.live_version} phased rollout is PAUSED — the operator brake; "
            f"resume it in App Store Connect to continue)"
        )
    soak_ok, soak_reason = ios_build_beta_soak_ready(candidate.build_id, dry_run=dry_run)
    if not soak_ok:
        return f"ios=waiting-beta-soak {candidate.version} ({candidate.build_number}) ({soak_reason})"
    if not _sampling_ready(str(candidate.build_number), platform="ios", dry_run=dry_run):
        return f"ios=hold (unverified PostHog sampling for {candidate.build_number})"
    admit_verdict = evaluate_rollout_health("ios", build=str(candidate.build_number), stage="admit")
    if admit_verdict.should_halt:
        return f"ios=blocked-health {candidate.version} ({candidate.build_number}) ({admit_verdict.summary})"
    if admit_verdict.should_hold:
        return f"ios=held-health {candidate.version} ({candidate.build_number}) ({admit_verdict.summary})"
    release_path = ensure_release_notes(candidate.version, release_date, write=not dry_run)
    notes = promote.require_notes(release_path, candidate.version, "ios") if release_path.is_file() else "<collected at run time>"
    locales = ios_live_locales(asc, live_id)
    if scoped_pin is not None:
        check_ios_replacement(candidate)
    if dry_run:
        log(f"DRY RUN: would submit build {candidate.build_number} ({candidate.version}) with notes for {len(locales)} locales")
        return f"ios=dry-run:{plan.action} {candidate.version} ({candidate.build_number})"
    build = promote.IOSBuild(candidate.build_id, candidate.version, str(candidate.build_number))
    try:
        promote.submit_ios(build, notes, locales=locales, release_type=RELEASE_TYPE, phased=PHASED_RELEASE)
    except promote.PromotionError as exc:
        raise TrainError(str(exc)) from exc
    promote.record_review_submission("ios", candidate.version)
    version_id = ios_build_version_id(asc, candidate.build_id)
    if version_id is None:
        raise TrainError("submission returned but the build is not attached to an App Store version")
    wait_for_version_state(asc, version_id, "WAITING_FOR_REVIEW")
    phased_note = ""
    if PHASED_RELEASE:
        try:
            _attach_phased_release(version_id)
        except TrainError as exc:
            # The submission itself succeeded; a duplicate-phased rejection is
            # fine as long as a phased rollout is really attached — the jump
            # logic and the pause brake both depend on it existing.
            if ios_phased_release(version_id) is None:
                raise TrainError(f"phased rollout is not attached to {candidate.version}: {exc}") from exc
            log("phased rollout already attached; the create was rejected as a duplicate")
        phased_note = " (phased rollout attached; day 1 = 1%)"
    if scoped_pin is not None:
        run_ios_canary(scoped_pin)
    posture = RELEASE_TYPE + ("/phased" if PHASED_RELEASE else "")
    log(f"submitted {candidate.version} ({candidate.build_number}) for review; release type {posture}")
    return f"ios={plan.action} {candidate.version} ({candidate.build_number}) WAITING_FOR_REVIEW ({posture}){phased_note}"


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


def _android_ceiling_hold(code: str, fraction: float, next_fraction: float) -> str | None:
    if int(code) not in ANDROID_ROLLOUT_CEILINGS:
        return "missing ceiling"
    ceiling = ANDROID_ROLLOUT_CEILINGS[int(code)]
    if not isinstance(ceiling, Decimal) or not ceiling.is_finite() or not 0 < ceiling <= 1:
        return "invalid ceiling"
    if Decimal(str(fraction)) > ceiling:
        return f"current fraction exceeds ceiling {ceiling.normalize():%}"
    if Decimal(str(next_fraction)) > ceiling:
        return f"next fraction {Decimal(str(next_fraction)).normalize():%} exceeds ceiling {ceiling.normalize():%}"
    return None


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


def _staged_name_with_receipt(version: str, *, observed: bool = False) -> str:
    """Use second precision and round up for an observed publication."""
    now = datetime.now(timezone.utc)
    if observed:
        now = now.replace(microsecond=0) + timedelta(seconds=bool(now.microsecond))
        return f"{version} (gate {now:%Y-%m-%d-%H%M%S}){ANDROID_AUTO_ROLLOUT}"
    return f"{version} (gate {now:%Y-%m-%d-%H%M})"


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
            release_name=_staged_name_with_receipt(version, observed=True),
            retained_releases=retained,
            automatic_review=True,
        )
        log(f"Android publication observed for {codes[0]} at {fraction:.0%}; started observation window")
    except (promote.PromotionError, TrainError) as exc:
        # The submission already committed. Leave its pending observation marker
        # for the next run instead of attempting another exposure change.
        log(f"Android publication observation deferred for build {codes[0]}: {exc}")


def run_android(*, dry_run: bool, release_date: str, advance_only: bool = False, scoped_daily: bool = False) -> str:
    pin = store_pin("TRAIN_PIN_ANDROID")
    scoped_pin = _scoped_candidate_pin("TRAIN_PIN_ANDROID", pin, dry_run=dry_run) if scoped_daily else None
    automatic_review = (
        STAGED_ROLLOUT_FRACTION is not None
        and os.environ.get("TRAIN_ANDROID_AUTO_SUBMIT", "true").strip().lower() == "true"
    )
    try:
        client, edit_id = promote.play_edit(release_lifecycle=automatic_review)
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
            _sync_canary_builds(codes, platform="android", dry_run=dry_run, preserve_existing=True)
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
        if automatic_review:
            if not staged_name.endswith((ANDROID_AUTO_REVIEW, ANDROID_AUTO_ROLLOUT)):
                promote.discard_play_edit(client, edit_id)
                return f"android=staged {staged_version} {codes[0]} @{current:.0%} parked (operator-owned rollout)"
            try:
                lifecycle = promote.play_release_lifecycle(client, staged_name, codes)
            except promote.PromotionError as exc:
                promote.discard_play_edit(client, edit_id)
                raise TrainError(str(exc)) from exc
            if lifecycle != PLAY_PUBLISHED:
                promote.discard_play_edit(client, edit_id)
                return f"android=staged {staged_version} {codes[0]} @{current:.0%} parked ({lifecycle or 'unverified review state'})"
        # Evaluate auto-brake BEFORE ceiling hold and receipt stamping so even a
        # ceiling-capped rollout (e.g. 1698 at 1%) is halted immediately on a
        # confirmed Play Vitals or capture-health breach (F6).
        # Existing sub-10% releases get the same thin-sample gate as new
        # admissions to 10%. Subsequent hops require the full sample floors.
        hop = next((step for step in STAGED_ROLLOUT_LADDER if step > current + 1e-9), None)
        stage = "admit" if hop == STAGED_ROLLOUT_FRACTION else "hop"
        hop_verdict = evaluate_rollout_health("android", build=codes[0], stage=stage)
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
                    automatic_review=automatic_review,
                    retained_releases=retained_base,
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
        # A publication stamp also writes the staged release. Hold before that
        # write when the next ladder step has no authorization.
        ceiling_hold = _android_ceiling_hold(codes[0], current, hop if hop is not None else current)
        if ceiling_hold:
            promote.discard_play_edit(client, edit_id)
            log(f"Android rollout hold: code {codes[0]} at {current:.2%}; {ceiling_hold}")
            return f"android=staged {staged_version} {codes[0]} @{current:.0%} held ({ceiling_hold})"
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
                ceiling_hold = _android_ceiling_hold(candidate.version_code, current, current)
                if ceiling_hold:
                    reason = f"replacement code {candidate.version_code} at {current:.2%}; {ceiling_hold}"
                    log(f"Android rollout hold: {reason}")
                    return f"android=staged {staged_version} {codes[0]} @{current:.0%} held ({reason})"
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
                release_path = ensure_release_notes(candidate.version, release_date, write=not dry_run)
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
                        release_name=_staged_name_with_receipt(candidate.version),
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
        # Evaluate auto-brake already ran above (before ceiling hold and receipt stamping).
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
                    release_name=_staged_name_with_receipt(staged_version, observed=automatic_review),
                    automatic_review=automatic_review,
                    retained_releases=retained_base,
                )
            except promote.PromotionError as exc:
                raise TrainError(str(exc)) from exc
            return (
                f"android=staged {staged_version} {codes[0]} @{current:.0%} "
                f"({reason}; stamped, holding {ROLLOUT_HOP_MIN_HOURS:g}h)"
            )
        remaining = (receipt + timedelta(hours=ROLLOUT_HOP_MIN_HOURS) - now).total_seconds()
        if automatic_review and not dry_run and 0 < remaining <= PLAY_WINDOW_WAIT_SECONDS:
            # The four-hour watch can start just before the previous run's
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
        if hop_verdict.should_hold:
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
                    release_name=_staged_name_with_receipt(staged_version)
                    + (ANDROID_AUTO_ROLLOUT if automatic_review else ""),
                    automatic_review=automatic_review,
                )
            else:
                next_name = _staged_name_with_receipt(staged_version) + (ANDROID_AUTO_REVIEW if automatic_review else "")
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
    if STAGED_ROLLOUT_FRACTION is not None and int(candidate.version_code) in ANDROID_ROLLOUT_CEILINGS:
        ceiling_hold = _android_ceiling_hold(candidate.version_code, 0, STAGED_ROLLOUT_FRACTION)
        if ceiling_hold:
            promote.discard_play_edit(client, edit_id)
            return f"android=hold ({candidate.version_code}: {ceiling_hold})"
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
    release_path = ensure_release_notes(candidate.version, release_date, write=not dry_run)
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
            next_name = _staged_name_with_receipt(candidate.version) + (ANDROID_AUTO_REVIEW if automatic_review else "")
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
            promote.submit_android(client, edit_id, candidate.version, candidate.version_code, notes, status="draft")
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
    selected_platform = scoped_platform or args.platform
    if args.platform not in ("both", selected_platform):
        parser.error("--platform conflicts with the admitted TRAIN_PLATFORM scope")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.date):
        parser.error("--date must be YYYY-MM-DD")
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
