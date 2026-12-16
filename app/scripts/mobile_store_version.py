#!/usr/bin/env python3
"""Parse mobile store version lookups without conflating empty and failed reads."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Mapping

from mobile_release_identity import MAX_BUILD_NUMBER
from mobile_store_promote import production_release_version, version_parts

VERSION_RE = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
BUILD_RE = re.compile(r"^[1-9][0-9]*$")
PROVIDERS = frozenset({"testflight", "app_store", "play", "play_bundles", "play_production"})
PLAY_BUNDLE_FIELDS = frozenset({"versionCode", "sha1", "sha256"})
SHOREBIRD_VERSION_RE = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\+([1-9][0-9]*)$")


class StoreLookupError(ValueError):
    """A store command failed or returned an invalid successful response."""


@dataclass(frozen=True)
class StoreSnapshot:
    provider: str
    status: str
    version: str | None = None
    build_number: int | None = None

    @classmethod
    def empty(cls, provider: str) -> "StoreSnapshot":
        return cls(provider=provider, status="empty")

    @classmethod
    def available(cls, provider: str, version: str | None, build_number: int) -> "StoreSnapshot":
        return cls(provider=provider, status="available", version=version, build_number=build_number)


@dataclass(frozen=True)
class ReleasePlan:
    platform: str
    version: str
    build_number: int


def _require_build(value: object, label: str) -> int:
    if isinstance(value, bool):
        raise StoreLookupError(f"{label} must be a positive integer")
    if isinstance(value, int):
        build = value
    elif isinstance(value, str) and BUILD_RE.fullmatch(value):
        build = int(value)
    else:
        raise StoreLookupError(f"{label} must be a positive integer")
    if build <= 0:
        raise StoreLookupError(f"{label} must be a positive integer")
    if build > MAX_BUILD_NUMBER:
        raise StoreLookupError(f"{label} must be <= {MAX_BUILD_NUMBER}")
    return build


def _require_version(value: object, label: str) -> str:
    if not isinstance(value, str) or not VERSION_RE.fullmatch(value):
        raise StoreLookupError(f"{label} must be a strict major.minor.patch version")
    return value


def _require_success(returncode: int, provider: str) -> None:
    if returncode != 0:
        raise StoreLookupError(f"{provider} lookup failed with exit code {returncode}")


def parse_app_store_output(raw: str, *, provider: str, returncode: int = 0) -> StoreSnapshot:
    """Parse app-store-connect JSON output.

    Blank output, JSON ``null``, and an empty list are explicit empty-history
    results.  Every other malformed or partial response is an error.
    """
    if provider not in {"testflight", "app_store"}:
        raise StoreLookupError("app-store provider must be testflight or app_store")
    _require_success(returncode, provider)
    if not raw.strip():
        return StoreSnapshot.empty(provider)
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as error:
        raise StoreLookupError(f"{provider} returned invalid JSON") from error
    if payload is None or payload == []:
        return StoreSnapshot.empty(provider)
    if not isinstance(payload, dict):
        raise StoreLookupError(f"{provider} returned a non-object result")
    # Codemagic's app-store lookup includes an opaque buildId alongside the
    # version/build number. It is provider metadata, not a second version
    # source, so accept it while keeping the numeric fields strict.
    if set(payload) - {"version", "buildNumber", "buildId"} or "version" not in payload or "buildNumber" not in payload:
        raise StoreLookupError(f"{provider} returned an incomplete result")
    version = _require_version(payload["version"], f"{provider}.version")
    build = _require_build(payload["buildNumber"], f"{provider}.buildNumber")
    return StoreSnapshot.available(provider, version, build)


def parse_play_output(raw: str, *, returncode: int = 0) -> StoreSnapshot:
    """Parse google-play's plain latest-build output."""
    provider = "play"
    _require_success(returncode, provider)
    value = raw.strip()
    if not value:
        return StoreSnapshot.empty(provider)
    return StoreSnapshot.available(provider, None, _require_build(value, "play.build_number"))


def parse_play_bundles_output(raw: str, *, returncode: int = 0) -> StoreSnapshot:
    """Parse google-play's ``bundles list --json`` output.

    The bundle list covers every version code Google Play has already
    accepted, including bundles orphaned by a rejected release that no track
    references anymore; a track-only lookup cannot see those, yet their
    version codes are burned forever.  A successful listing always carries a
    JSON array, so blank output and ``null`` are errors and an empty list is
    the only valid empty-history result.
    """
    provider = "play_bundles"
    _require_success(returncode, provider)
    if not raw.strip():
        raise StoreLookupError(f"{provider} returned a blank response")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as error:
        raise StoreLookupError(f"{provider} returned invalid JSON") from error
    if not isinstance(payload, list):
        raise StoreLookupError(f"{provider} returned a non-list result")
    builds: list[int] = []
    for bundle in payload:
        if not isinstance(bundle, dict) or "versionCode" not in bundle or set(bundle) - PLAY_BUNDLE_FIELDS:
            raise StoreLookupError(f"{provider} returned an incomplete result")
        builds.append(_require_build(bundle["versionCode"], f"{provider}.versionCode"))
    if not builds:
        return StoreSnapshot.empty(provider)
    return StoreSnapshot.available(provider, None, max(builds))


def parse_play_production_output(raw: str, *, returncode: int = 0) -> StoreSnapshot:
    """Read the public version independently of the highest uploaded Play code."""
    provider = "play_production"
    _require_success(returncode, provider)
    try:
        track = json.loads(raw)
    except json.JSONDecodeError as error:
        raise StoreLookupError("invalid Play production JSON") from error
    if not isinstance(track, dict) or track.get("track") != "production":
        raise StoreLookupError("expected the Play production track")
    releases = track.get("releases", [])
    if not isinstance(releases, list):
        raise StoreLookupError("invalid Play production releases")
    versions: list[str] = []
    builds: list[int] = []
    for release in releases:
        if not isinstance(release, dict) or release.get("status") not in ("draft", "halted", "completed", "inProgress"):
            raise StoreLookupError("invalid Play production release")
        # Match the train's live set. Its separate halt and draft gates still apply.
        if release["status"] in ("draft", "halted"):
            continue
        codes = release.get("versionCodes")
        name = release.get("name")
        if not isinstance(codes, list) or not codes or not isinstance(name, str):
            raise StoreLookupError("incomplete Play production release")
        builds.extend(_require_build(code, provider) for code in codes)
        versions.append(_require_version(production_release_version(name, codes), provider))
    if not versions:
        return StoreSnapshot.empty(provider)
    return StoreSnapshot.available(provider, max(versions, key=version_parts), max(builds))


def parse_shorebird_releases_output(raw: str, *, returncode: int = 0) -> StoreSnapshot:
    """Parse ``shorebird releases list --flavor prod --json`` (CLI v1.6.156).

    ``shorebird release`` registers ``version+build`` before the store upload,
    so a failed upload leaves a Shorebird release the stores never saw. Both
    platforms share one prod Shorebird app, so the highest registered build
    across every release is a floor for either platform.
    """
    provider = "shorebird"
    _require_success(returncode, provider)
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as error:
        raise StoreLookupError(f"{provider} returned invalid JSON") from error
    if not isinstance(payload, dict) or payload.get("status") != "success":
        raise StoreLookupError(f"{provider} did not return a success envelope")
    data = payload.get("data")
    releases = data.get("releases") if isinstance(data, dict) else None
    if not isinstance(releases, list):
        raise StoreLookupError(f"{provider} returned no release list")
    builds: list[int] = []
    for release in releases:
        version = release.get("version") if isinstance(release, dict) else None
        match = SHOREBIRD_VERSION_RE.fullmatch(version) if isinstance(version, str) else None
        if match is None:
            raise StoreLookupError(f"{provider} release version must use major.minor.patch+build form")
        builds.append(_require_build(match.group(4), f"{provider}.build_number"))
    if not builds:
        return StoreSnapshot.empty(provider)
    return StoreSnapshot.available(provider, None, max(builds))


def _parse_pubspec_version(value: str) -> tuple[str, int]:
    try:
        version, build = value.split("+", 1)
    except ValueError as error:
        raise StoreLookupError("pubspec version must use version+build form") from error
    return _require_version(version, "pubspec.version"), _require_build(build, "pubspec.build_number")


def _bump_patch(version: str) -> str:
    major, minor, patch = (int(part) for part in version.split("."))
    return f"{major}.{minor}.{patch + 1}"


def resolve_next_release(
    platform: str,
    pubspec_version: str,
    snapshots: Mapping[str, StoreSnapshot],
    *,
    shorebird: StoreSnapshot | None = None,
) -> ReleasePlan:
    """Choose the next release from already-parsed, successful store reads.

    ``shorebird`` is the registered Shorebird release floor; its build number
    is never reused, but it never sets the marketing version.
    """
    if platform not in {"ios", "android"}:
        raise StoreLookupError("platform must be exactly ios or android")
    expected = frozenset({"testflight", "app_store"}) if platform == "ios" else PROVIDERS
    if set(snapshots) != expected:
        missing = sorted(expected - set(snapshots))
        extra = sorted(set(snapshots) - expected)
        detail = []
        if missing:
            detail.append("missing " + ", ".join(missing))
        if extra:
            detail.append("unknown " + ", ".join(extra))
        raise StoreLookupError("store snapshot set is invalid: " + "; ".join(detail))
    version, pubspec_build = _parse_pubspec_version(pubspec_version)

    available = [snapshot for snapshot in snapshots.values() if snapshot.status == "available"]
    invalid_status = [snapshot.provider for snapshot in snapshots.values() if snapshot.status not in {"empty", "available"}]
    if invalid_status:
        raise StoreLookupError("invalid store status: " + ", ".join(sorted(invalid_status)))
    floors = list(available)
    if shorebird is not None:
        if shorebird.provider != "shorebird" or shorebird.status not in {"empty", "available"}:
            raise StoreLookupError("invalid shorebird snapshot")
        if shorebird.status == "available":
            floors.append(shorebird)
    if not floors:
        return ReleasePlan(platform=platform, version=version, build_number=pubspec_build)

    builds = [snapshot.build_number for snapshot in floors]
    assert all(build is not None for build in builds)
    # Once a store has history, it is authoritative. The pubspec build only
    # seeds a genuinely empty history and must not force a jump over the store.
    next_build = max(build for build in builds if build is not None) + 1
    if next_build > MAX_BUILD_NUMBER:
        raise StoreLookupError(f"next build number must be <= {MAX_BUILD_NUMBER}")
    testflight = snapshots["testflight"]
    app_store = snapshots["app_store"]
    if testflight.status == "available" and app_store.status == "available":
        assert testflight.version is not None and app_store.version is not None
        next_version = testflight.version if tuple(map(int, testflight.version.split("."))) > tuple(map(int, app_store.version.split("."))) else _bump_patch(app_store.version)
    elif testflight.status == "available":
        assert testflight.version is not None
        next_version = testflight.version
    elif app_store.status == "available":
        assert app_store.version is not None
        next_version = _bump_patch(app_store.version)
    else:
        next_version = version
    if platform == "android":
        # A Play hotfix can ship ahead of iOS. The train requires a strictly
        # newer version name even when our new version code clears every track.
        live = snapshots["play_production"].version
        if live is not None and version_parts(next_version) <= version_parts(live):
            next_version = _bump_patch(live)
    return ReleasePlan(platform=platform, version=next_version, build_number=next_build)


def shorebird_plan(plan: ReleasePlan) -> ReleasePlan:
    # One Shorebird app uses one Flutter revision per version+build, even
    # across platforms. The two store lanes can read the same floor at once.
    parity = 0 if plan.platform == "ios" else 1
    number = plan.build_number
    if number % 2 != parity:
        number += 1
    return ReleasePlan(plan.platform, plan.version, _require_build(number, "Shorebird build number"))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", required=True, choices=("ios", "android"))
    parser.add_argument("--pubspec-version", required=True)
    parser.add_argument("--input", required=True, help="JSON file or - on stdin")
    return parser


def _read_input(path: str) -> dict[str, Any]:
    raw = Path(path).read_text(encoding="utf-8") if path != "-" else sys.stdin.read()
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as error:
        raise StoreLookupError("input must be valid JSON") from error
    if not isinstance(value, dict):
        raise StoreLookupError("input must be a JSON object")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        inputs = _read_input(args.input)
        snapshots: dict[str, StoreSnapshot] = {
            "testflight": parse_app_store_output(
                str(inputs["testflight"]["stdout"]),
                provider="testflight",
                returncode=int(inputs["testflight"].get("exit_code", 0)),
            ),
            "app_store": parse_app_store_output(
                str(inputs["app_store"]["stdout"]),
                provider="app_store",
                returncode=int(inputs["app_store"].get("exit_code", 0)),
            ),
        }
        if args.platform == "android":
            snapshots["play"] = parse_play_output(
                str(inputs["play"]["stdout"]),
                returncode=int(inputs["play"].get("exit_code", 0)),
            )
            snapshots["play_bundles"] = parse_play_bundles_output(
                str(inputs["play_bundles"]["stdout"]),
                returncode=int(inputs["play_bundles"].get("exit_code", 0)),
            )
            snapshots["play_production"] = parse_play_production_output(
                str(inputs["play_production"]["stdout"]),
                returncode=int(inputs["play_production"].get("exit_code", 0)),
            )
        shorebird_enabled = os.environ.get(f"OMI_SHOREBIRD_{args.platform.upper()}") == "true"
        shorebird = None
        if shorebird_enabled:
            # Required: a Shorebird store build must clear every registered release.
            shorebird = parse_shorebird_releases_output(
                str(inputs["shorebird"]["stdout"]),
                returncode=int(inputs["shorebird"].get("exit_code", 0)),
            )
        plan = resolve_next_release(args.platform, args.pubspec_version, snapshots, shorebird=shorebird)
        if shorebird_enabled:
            plan = shorebird_plan(plan)
    except (KeyError, TypeError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps({"platform": plan.platform, "version": plan.version, "build_number": plan.build_number}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
