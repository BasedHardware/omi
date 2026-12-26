#!/usr/bin/env python3
"""Promote specifically identified mobile builds through Apple and Google release tracks."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

APP_ID = "6502156163"
PACKAGE_NAME = "com.friend.ios"
VERSION_RE = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
BUILD_RE = re.compile(r"^[1-9][0-9]*$")
BUILD_ID_RE = re.compile(r"^[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$")
BUILD_TAG_RE = re.compile(
    r"^v(?P<version>(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*))"
    r"\+(?P<build>[1-9][0-9]{0,9})-(?:mobile|android)-cm$"
)
# Codemagic android-internal-auto runs on 2026-10-28 at 03:18Z, 05:55Z and
# 06:24Z uploaded their bundles, then failed at Publishing with "Setting
# release for Google Play track internal failed. Changes cannot be sent for
# review automatically. Please set the query parameter changesNotSentForReview
# to true." Hold every Play commit for the Play Console -> Publishing overview
# -> Send changes for review press. The daily train reads this flag to park the
# exposure ladder because held hops are invisible to the Play API. Play's
# 2026-10-27 error said this parameter must not be set; keep this switch aligned
# with the current Play response and both Codemagic publishing blocks.
CHANGES_NOT_SENT_FOR_REVIEW = True
PLAY_EDIT_CREATE_ATTEMPTS = 5


def record_review_submission(platform: str, version: str, version_code: str | None = None) -> None:
    """Best-effort receipt for a successful store submission; never fail the release."""
    receipt_path = os.environ.get("APP_REVIEW_CONFIG_SUBMISSION_RECEIPT")
    if not receipt_path:
        return
    try:
        path = Path(receipt_path)
        records: list[dict[str, str]] = []
        if path.exists() and path.stat().st_size:
            previous = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(previous, list):
                records = [row for row in previous if isinstance(row, dict)]
        record = {"platform": platform, "version": version}
        record["submitted_at"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        if version_code is not None:
            record["version_code"] = version_code
        records.append(record)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(json.dumps(records, separators=(",", ":")), encoding="utf-8")
        temporary.replace(path)
    except (OSError, TypeError, ValueError):
        print("WARN: app-review receipt could not be recorded; store submission already succeeded", file=sys.stderr)


# A version in any of these states is in Apple's hands or approved and waiting.
# Withdrawing it to submit a newer build sends the app to the back of the review
# queue (2026-10-23: three overnight withdrawals kept 1.0.572-1.0.574 out of the
# store), so a newer build waits until the in-flight version is released.
IOS_REVIEW_HOLD_STATES = (
    "WAITING_FOR_REVIEW",
    "IN_REVIEW",
    "WAITING_FOR_EXPORT_COMPLIANCE",
    "PENDING_APPLE_RELEASE",
    "PROCESSING_FOR_APP_STORE",
    "PENDING_DEVELOPER_RELEASE",
)


def submission_hold(platform: str, version: str, build: str) -> str | None:
    """Why this build may not be submitted to its store, or None when the variable names exactly it."""
    name = f"{platform.upper()}_SUBMIT_ALLOWED_BUILD"
    allowed = os.environ.get(name, "").strip()
    if allowed == f"{version}/{build}":
        return None
    return f"{name} {f'is {allowed!r}' if allowed else 'is not set'}, not {version}/{build}; nothing submitted"


class PromotionError(ValueError):
    pass


class PlayReviewBlocked(PromotionError):
    """Google requires the current automatic edit to wait or be handled in Console."""


PLAY_HELD_REQUIRED = "set the query parameter changesnotsentforreview to true"


@dataclass(frozen=True)
class IOSBuild:
    id: str
    version: str
    build_number: str


def version_parts(version: str) -> tuple[int, int, int]:
    if not VERSION_RE.fullmatch(version):
        raise PromotionError("marketing version must be strict X.Y.Z")
    return tuple(int(part) for part in version.split("."))


def require_build(value: str | None, label: str) -> str:
    if value is None or not BUILD_RE.fullmatch(value):
        raise PromotionError(f"{label} must be a positive integer")
    return value


def require_build_id(value: str | None, label: str = "CM_BUILD_ID") -> str:
    if value is None or not BUILD_ID_RE.fullmatch(value):
        raise PromotionError(f"{label} must be a UUID")
    return value.lower()


def require_build_tag(value: str | None, version: str, label: str = "CM_TAG") -> str:
    match = BUILD_TAG_RE.fullmatch(value or "")
    if match is None or match.group("version") != version or int(match.group("build")) > 2_100_000_000:
        raise PromotionError(f"{label} must be a valid Android release tag for {version}")
    return value


def require_notes(path: Path, version: str, platform: str) -> str:
    if not path.is_file():
        raise PromotionError(f"release notes file is missing: {path}")
    try:
        from importlib.util import module_from_spec, spec_from_file_location

        spec = spec_from_file_location(
            "mobile_changelog", Path(__file__).resolve().parents[2] / ".github/scripts/mobile-changelog.py"
        )
        if spec is None or spec.loader is None:
            raise PromotionError("mobile changelog tooling unavailable")
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        notes = module.store_notes(version, platform, release_path=path)
    except (ValueError, OSError) as exc:
        raise PromotionError(f"release notes are invalid: {exc}") from exc
    if not isinstance(notes, str) or not notes.strip():
        raise PromotionError("release notes must not be empty")
    limit = 4000 if platform == "ios" else 500
    if len(notes) > limit:
        raise PromotionError("store notes exceed the platform character limit")
    return notes


def check_live_ios_version(version: str) -> None:
    request = urllib.request.Request(
        f"https://itunes.apple.com/lookup?id={APP_ID}", headers={"Accept": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            listing = json.load(response)
    except (OSError, ValueError) as exc:
        raise PromotionError("iTunes public-version lookup failed") from exc
    if not isinstance(listing, dict):
        raise PromotionError("iTunes public-version lookup returned an invalid listing")
    results = listing.get("results")
    if listing.get("resultCount") != 1 or not isinstance(results, list) or len(results) != 1:
        raise PromotionError("iTunes public-version lookup returned no unique listing")
    live = results[0]
    if not isinstance(live, dict) or str(live.get("trackId")) != APP_ID:
        raise PromotionError("iTunes listing does not match the iOS app")
    if version_parts(version) < version_parts(live.get("version", "")):
        raise PromotionError("iOS target is older than the live public version")


def cli_json(*args: str) -> object:
    command = ["app-store-connect", *args, "--json"]
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=True, timeout=60)
        return json.loads(result.stdout)
    except subprocess.CalledProcessError as exc:
        raise PromotionError(
            f"App Store Connect lookup failed: {' '.join(args[:3])}\n{(exc.stderr or '')[-2000:]}"
        ) from exc
    except (subprocess.TimeoutExpired, OSError, ValueError) as exc:
        raise PromotionError("App Store Connect build lookup failed") from exc


def _resources(payload: object) -> list[dict]:
    if isinstance(payload, dict):
        payload = payload.get("data", payload)
    if isinstance(payload, dict):
        payload = [payload]
    return [r for r in payload if isinstance(r, dict)] if isinstance(payload, list) else []


def _resource_attrs(resource: dict) -> dict:
    attrs = resource.get("attributes", resource)
    return attrs if isinstance(attrs, dict) else {}


def ios_live_locales() -> list[str]:
    """Every locale of the live App Store version.

    Apple rejects a submission whose new version lacks What's New for any locale the app
    ships in; a bare --whats-new covers only the primary one (seen live 2026-10-16:
    1.0.564 was refused). The daily train has always passed these; manual promotion must too.
    """
    live = _resources(cli_json("apps", "app-store-versions", APP_ID, "--platform", "IOS", "--state", "READY_FOR_SALE"))
    newest = None
    for resource in live:
        version = _resource_attrs(resource).get("versionString")
        # Old live versions can be loose ("1.0"); like the train, only strict X.Y.Z can be newest.
        if isinstance(version, str) and VERSION_RE.fullmatch(version) and resource.get("id"):
            if newest is None or version_parts(version) > version_parts(newest[0]):
                newest = (version, str(resource["id"]))
    if newest is None:
        raise PromotionError("App Store Connect reports no live iOS version to copy locales from")
    locales = sorted(
        {
            locale
            for resource in _resources(cli_json("app-store-versions", "localizations", newest[1]))
            if isinstance(locale := _resource_attrs(resource).get("locale"), str) and locale
        }
    )
    if not locales:
        raise PromotionError(f"live iOS version {newest[0]} has no localizations")
    return locales


def select_ios_build(payload: object, version: str, build_number: str) -> IOSBuild:
    builds = payload.get("data", payload.get("builds")) if isinstance(payload, dict) else payload
    if not isinstance(builds, list):
        raise PromotionError("App Store Connect returned an invalid build list")
    matches = []
    for build in builds:
        if not isinstance(build, dict):
            raise PromotionError("App Store Connect returned an invalid build")
        attrs = build.get("attributes", build)
        if not isinstance(attrs, dict):
            raise PromotionError("App Store Connect returned an invalid build")
        if str(attrs.get("version")) != build_number:
            continue
        state = attrs.get("processingState", attrs.get("processing_state"))
        if state != "VALID" or attrs.get("expired", False):
            raise PromotionError("iOS build is processing, invalid or expired")
        build_id = build.get("id")
        if not isinstance(build_id, str) or not build_id:
            raise PromotionError("iOS build has no App Store Connect ID")
        matches.append(IOSBuild(build_id, version, build_number))
    if len(matches) != 1:
        raise PromotionError("iOS build/version did not resolve to exactly one valid build")
    return matches[0]


def check_no_ios_version_in_review(version: str) -> None:
    """Refuse to submit while another version is in review or approved and unreleased.

    Submitting the same version again is fine (nothing is withdrawn); anything else
    would need the in-flight version withdrawn first, which this pipeline never does.
    """
    held = []
    for state in IOS_REVIEW_HOLD_STATES:
        for resource in _resources(
            cli_json("apps", "app-store-versions", APP_ID, "--platform", "IOS", "--state", state)
        ):
            other = _resource_attrs(resource).get("versionString")
            if other != version:
                held.append(f"{other} {state}")
    if held:
        raise PromotionError(
            f"iOS {', '.join(held)} is already with Apple; never withdraw it to submit {version}. "
            "Wait until it is released, then promote the newer build"
        )


def prepare_ios(version: str, build_number: str) -> IOSBuild:
    for name in ("APP_STORE_CONNECT_ISSUER_ID", "APP_STORE_CONNECT_KEY_IDENTIFIER", "APP_STORE_CONNECT_PRIVATE_KEY"):
        if not os.environ.get(name):
            raise PromotionError(f"missing Codemagic iOS integration credential: {name}")
    check_live_ios_version(version)
    check_no_ios_version_in_review(version)
    builds = cli_json(
        "builds",
        "list",
        "--app-id",
        APP_ID,
        "--platform",
        "IOS",
        "--pre-release-version",
        version,
        "--build-version-number",
        build_number,
    )
    selected = select_ios_build(builds, version, build_number)
    prerelease = cli_json("builds", "pre-release-version", selected.id)
    attrs = prerelease.get("attributes", prerelease) if isinstance(prerelease, dict) else None
    if not isinstance(attrs, dict) or attrs.get("version") != version:
        raise PromotionError("iOS build marketing version does not match PROMOTE_VERSION")
    return selected


def ios_localizations(locales: Sequence[str], notes: str) -> list[dict[str, str]]:
    """What's New for every App Store locale; Apple rejects a submission when any locale lacks it."""
    unique = sorted(set(locales))
    if not unique or any(not isinstance(locale, str) or not locale for locale in unique):
        raise PromotionError("App Store locales must be a non-empty list of locale codes")
    return [{"locale": locale, "whats_new": notes} for locale in unique]


def submit_ios(
    build: IOSBuild,
    notes: str,
    *,
    locales: Sequence[str] | None = None,
    release_type: str = "MANUAL",
    phased: bool = False,
) -> None:
    """Submit a processed build for review.

    release_type MANUAL holds the approved version for an explicit developer
    release command (App Store Connect has no API to issue that command, so
    MANUAL versions pile up approved-but-unreleased); AFTER_APPROVAL lets
    Apple release on approval. phased=True (AFTER_APPROVAL only) requests the
    7-day automatic phased rollout, which is pausable from App Store Connect
    as a post-release brake.
    """
    if release_type not in ("MANUAL", "AFTER_APPROVAL"):
        raise PromotionError("iOS release type must be MANUAL or AFTER_APPROVAL")
    if phased and release_type != "AFTER_APPROVAL":
        raise PromotionError("phased release requires release type AFTER_APPROVAL")
    command = [
        "app-store-connect",
        "builds",
        "submit-to-app-store",
        "--max-build-processing-wait",
        "0",
        "--platform",
        "IOS",
        "--release-type",
        release_type,
        "--version-string",
        build.version,
    ]
    localizations_file: Path | None = None
    if locales is None:
        command += ["--whats-new", notes]
    else:
        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        with handle:
            json.dump(ios_localizations(locales, notes), handle)
        localizations_file = Path(handle.name)
        command += ["--app-store-version-localizations", f"@file:{localizations_file}"]
    command += ["--phased-release"] if phased else ["--no-phased-release"]
    command.append(build.id)
    try:
        subprocess.run(command, capture_output=True, text=True, check=True, timeout=600)
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or "")[-2000:]
        raise PromotionError(f"App Store Connect rejected the selected build for review\n{detail}") from exc
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise PromotionError("App Store Connect rejected the selected build for review") from exc
    finally:
        if localizations_file is not None:
            localizations_file.unlink(missing_ok=True)


def release_codes(release: dict[str, object]) -> list[str]:
    codes = release.get("versionCodes")
    if not isinstance(codes, list) or not codes or any(not BUILD_RE.fullmatch(str(code)) for code in codes):
        raise PromotionError("Play track contains invalid version codes")
    return [str(code) for code in codes]


def select_play_release(
    source: object, production: object, version: str, build_number: str, *, source_track: str = "alpha"
) -> None:
    if not isinstance(source, dict) or source.get("track") != source_track:
        raise PromotionError(f"Play {source_track} track lookup failed")
    if not isinstance(production, dict) or production.get("track") != "production":
        raise PromotionError("Play production track lookup failed")
    source_releases = source.get("releases", [])
    production_releases = production.get("releases", [])
    if not isinstance(source_releases, list) or not isinstance(production_releases, list):
        raise PromotionError("Play track releases are invalid")
    matches = []
    for release in source_releases:
        if not isinstance(release, dict):
            raise PromotionError(f"Play {source_track} release is invalid")
        codes = release_codes(release)
        if build_number in codes:
            name = release.get("name")
            if (
                codes != [build_number]
                or not isinstance(name, str)
                or production_release_version(name, codes) != version
                or release.get("status") not in ("completed", "inProgress")
            ):
                raise PromotionError(f"Play {source_track} build does not match the exact version and code")
            matches.append(release)
    if len(matches) != 1:
        raise PromotionError(f"Play {source_track} track has no unique matching build")
    for release in production_releases:
        if not isinstance(release, dict) or not isinstance(release.get("name"), str):
            raise PromotionError("Play public release lacks a marketing version")
        codes = release_codes(release)
        live_version = production_release_version(release["name"], codes)
        if live_version is not None and version_parts(version) < version_parts(live_version):
            raise PromotionError("Android target is older than the live public version")


PRODUCTION_NAME_VERSION_RE = re.compile(
    r"^\s*v?((?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*))"
    r"(?:\+[1-9][0-9]{0,9}-(?:mobile|ios|android)-cm)?"
    r"(?:\s*\(.*\)|\s*\[[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\])?\s*$"
)


PLAY_DEFAULT_RELEASE_NAME_RE = re.compile(r"\s*([1-9][0-9]*)\s*\(([^()]+)\)\s*")


def production_release_version(name: str, version_codes: object = None) -> str | None:
    """Return the X.Y.Z a Play production release name carries, if any.

    Play Console labels a production release by its build name and may suffix the
    version code ("1.0.552 (1246)"). The code-first default ("1605 (1.0.595)")
    is recognized only when the named code is in versionCodes. Codemagic
    internal releases use their versioned tag and build UUID
    ("v1.0.552+1246-android-cm [UUID]"). Older or hand-named releases may
    carry no version; only a recognised version participates in the ordering check.
    """
    match = PRODUCTION_NAME_VERSION_RE.fullmatch(name)
    if match:
        return match.group(1)
    default_name = PLAY_DEFAULT_RELEASE_NAME_RE.fullmatch(name)
    if default_name and isinstance(version_codes, list):
        code, version = default_name.groups()
        if VERSION_RE.fullmatch(version) and any(code == str(value) for value in version_codes):
            return version
    return None


def play_edit(*, release_lifecycle: bool = False) -> tuple[object, str]:
    """Authenticate with the Codemagic Google Play credentials and open an edit."""
    credentials_raw = os.environ.get("GCLOUD_SERVICE_ACCOUNT_CREDENTIALS")
    if not credentials_raw:
        raise PromotionError("missing Codemagic Google Play credentials")
    try:
        from google.oauth2 import service_account
        from googleapiclient.discovery import build

        credentials = service_account.Credentials.from_service_account_info(
            json.loads(credentials_raw), scopes=["https://www.googleapis.com/auth/androidpublisher"]
        )
        client = build(
            "androidpublisher", "v3", credentials=credentials, cache_discovery=False,
            static_discovery=not release_lifecycle,
        )
    except Exception as exc:
        raise PromotionError("Google Play authentication failed") from exc
    return client, open_play_edit(client)


def open_play_edit(client: object) -> str:
    """Create a fresh edit on an already authenticated client."""
    for attempt in range(PLAY_EDIT_CREATE_ATTEMPTS):
        try:
            response = client.edits().insert(packageName=PACKAGE_NAME, body={}).execute()
            edit_id = response.get("id") if isinstance(response, dict) else None
            if not isinstance(edit_id, str) or not edit_id:
                raise PromotionError("Google Play edit creation returned an invalid response")
            return edit_id
        except PromotionError:
            raise
        except Exception as exc:
            response = getattr(exc, "resp", None)
            status = getattr(response, "status", None)
            if status is None:
                status = getattr(exc, "status_code", None)
            if status == 409 and attempt + 1 < PLAY_EDIT_CREATE_ATTEMPTS:
                time.sleep(2**attempt)
                continue
            raise PromotionError("Google Play edit creation failed") from exc
    raise PromotionError("Google Play edit creation failed after bounded retries")


def play_track(client: object, edit_id: str, track: str) -> object:
    try:
        return client.edits().tracks().get(packageName=PACKAGE_NAME, editId=edit_id, track=track).execute()
    except Exception as exc:
        raise PromotionError(f"Google Play {track} track lookup failed") from exc


def play_release_lifecycle(client: object, release_name: str, codes: Sequence[str]) -> str | None:
    """Read Play's review state for an exact production release outside the edit."""
    try:
        response = client.applications().tracks().releases().list(
            parent=f"applications/{PACKAGE_NAME}/tracks/production",
        ).execute()
        releases = response.get("releases", [])
        matching = [
            release["releaseLifecycleState"] for release in releases
            if release["track"] == "production" and release["releaseName"] == release_name
            and sorted(str(artifact["versionCode"]) for artifact in release["activeArtifacts"]) == sorted(codes)
        ]
    except Exception as exc:
        raise PromotionError("Google Play production release lifecycle lookup failed") from exc
    return matching[0] if len(matching) == 1 else None


def promote_internal_android_to_alpha(
    client: object, edit_id: str, version: str, build_number: str, build_tag: str, build_id: str
) -> None:
    """Promote only this Codemagic run's completed internal release to alpha."""
    version_parts(version)
    build_number = require_build(build_number, "BUILD_NUMBER")
    build_tag = require_build_tag(build_tag, version)
    build_id = require_build_id(build_id)
    expected_name = f"{build_tag} [{build_id}]"
    try:
        internal = play_track(client, edit_id, "internal")
        alpha = play_track(client, edit_id, "alpha")
        if not isinstance(internal, dict) or internal.get("track") != "internal":
            raise PromotionError("Google Play internal track lookup failed")
        if not isinstance(alpha, dict) or alpha.get("track") != "alpha":
            raise PromotionError("Google Play alpha track lookup failed")
        releases = internal.get("releases", [])
        if not isinstance(releases, list):
            raise PromotionError("Google Play internal track releases are invalid")

        matches: list[dict[str, object]] = []
        for release in releases:
            if not isinstance(release, dict):
                raise PromotionError("Google Play internal release is invalid")
            codes = release_codes(release)
            if build_number not in codes:
                continue
            name = release.get("name")
            if codes != [build_number] or name != expected_name or release.get("status") != "completed":
                raise PromotionError("Play internal release does not match this exact completed build")
            matches.append(release)
        if len(matches) != 1:
            raise PromotionError("Play internal track has no unique release for this Codemagic build")

        alpha_releases = alpha.get("releases", [])
        if not isinstance(alpha_releases, list):
            raise PromotionError("Google Play alpha track releases are invalid")
        expected_releases: list[dict[str, object]] = []
        matching_alpha_releases = 0
        for release in alpha_releases:
            if not isinstance(release, dict):
                raise PromotionError("Google Play alpha release is invalid")
            codes = release_codes(release)
            if build_number not in codes:
                expected_releases.append(dict(release))
                continue
            if codes != [build_number] or release.get("name") != expected_name or release.get("status") != "completed":
                raise PromotionError("Play alpha already contains a conflicting release for this build")
            matching_alpha_releases += 1
            if matching_alpha_releases > 1:
                raise PromotionError("Play alpha contains duplicate releases for this Codemagic build")

        promoted_release = dict(matches[0])
        promoted_release["status"] = "completed"
        promoted_release.pop("userFraction", None)
        expected_releases.append(promoted_release)
        updated = (
            client.edits()
            .tracks()
            .update(
                packageName=PACKAGE_NAME,
                editId=edit_id,
                track="alpha",
                body={"track": "alpha", "releases": expected_releases},
            )
            .execute()
        )
        if (
            not isinstance(updated, dict)
            or updated.get("track") != "alpha"
            or updated.get("releases") != expected_releases
        ):
            raise PromotionError("Play alpha update response did not preserve releases and match this build")
        # Play rejects changesNotSentForReview whenever the parameter is
        # present at all, so pass it only while held-changes mode is on.
        commit_kwargs: dict[str, object] = {"packageName": PACKAGE_NAME, "editId": edit_id}
        if CHANGES_NOT_SENT_FOR_REVIEW:
            commit_kwargs["changesNotSentForReview"] = True
        client.edits().commit(**commit_kwargs).execute()
    except PromotionError:
        try:
            client.edits().delete(packageName=PACKAGE_NAME, editId=edit_id).execute()
        except Exception:
            pass
        raise
    except Exception as exc:
        try:
            client.edits().delete(packageName=PACKAGE_NAME, editId=edit_id).execute()
        except Exception:
            pass
        detail = f": {exc}" if str(exc).strip() else ""
        raise PromotionError(f"Google Play rejected exact internal-to-alpha promotion{detail}") from exc


def discard_play_edit(client: object, edit_id: str) -> None:
    """Best-effort abandonment after a failed operation; preserve the root error."""
    try:
        client.edits().delete(packageName=PACKAGE_NAME, editId=edit_id).execute()
    except Exception:
        print("WARN: uncommitted Play edit cleanup failed; the edit will expire", file=sys.stderr)


def prepare_android(version: str, build_number: str) -> tuple[object, str]:
    client, edit_id = play_edit()
    try:
        alpha = play_track(client, edit_id, "alpha")
        production = play_track(client, edit_id, "production")
        select_play_release(alpha, production, version, build_number)
        return client, edit_id
    except Exception:
        discard_play_edit(client, edit_id)
        raise


PLAY_RELEASE_STATUSES = ("completed", "draft", "inProgress", "halted")
ANDROID_INITIAL_ROLLOUT_FRACTION = 0.10


def submit_android(
    client: object,
    edit_id: str,
    version: str,
    build_number: str,
    notes: str,
    *,
    status: str | None = None,
    user_fraction: float | None = None,
    extra_codes: Sequence[str] = (),
    base_release: dict[str, object] | None = None,
    release_name: str | None = None,
    retained_releases: Sequence[dict[str, object]] = (),
    automatic_review: bool = False,
    hold_if_required: bool = False,
) -> bool:
    """Submit production changes. Return whether Play held the commit for manual review."""
    try:
        return _submit_android_edit(
            client,
            edit_id,
            version,
            build_number,
            notes,
            status=status,
            user_fraction=user_fraction,
            extra_codes=extra_codes,
            base_release=base_release,
            release_name=release_name,
            retained_releases=retained_releases,
            automatic_review=automatic_review,
            hold_if_required=hold_if_required,
        )
    except Exception:
        discard_play_edit(client, edit_id)
        raise


def _submit_android_edit(
    client: object,
    edit_id: str,
    version: str,
    build_number: str,
    notes: str,
    *,
    status: str | None = None,
    user_fraction: float | None = None,
    extra_codes: Sequence[str] = (),
    base_release: dict[str, object] | None = None,
    release_name: str | None = None,
    retained_releases: Sequence[dict[str, object]] = (),
    automatic_review: bool = False,
    hold_if_required: bool = False,
) -> bool:
    """Write one production release for the given code(s).

    status "completed" = fully live; "draft" = Play Console draft; "inProgress"
    = staged rollout (with user_fraction, e.g. 0.05) that is haltable from the
    Play Console as a post-release brake. userFraction is rejected for
    completed/draft releases; when status is omitted, held-review mode writes a
    draft and ordinary mode writes completed. A completed release cannot later
    be halted, so decide the exposure path before writing. extra_codes carries any
    additional versionCodes an existing in-flight release already had (a
    multi-APK rollout must not lose its variants when the track is rewritten).
    base_release is that existing server-returned release: advancing it keeps
    its metadata (countryTargeting, localized releaseNotes,
    inAppUpdatePriority, ...) and changes only name/codes/status/fraction —
    the derived single-locale notes are used only when it carries none.
    release_name overrides the written name (defaults to the bare version);
    the daily train uses it to stamp a gate receipt into the name.
    retained_releases are other server-returned releases that must stay on the
    track unchanged: Play's tracks.update replaces the whole releases list,
    so the completed base release under a staged rollout must be carried
    explicitly or it leaves the track. Only completed or draft releases may be
    retained (one staged release per PUT), and their version codes must not
    overlap the written release's.
    """
    initial_submission = (
        status == "inProgress" and user_fraction == ANDROID_INITIAL_ROLLOUT_FRACTION and base_release is None
    )
    if hold_if_required and not (automatic_review and (initial_submission or status == "halted")):
        raise PromotionError(
            f"Play held fallback is permitted only for a halt or an initial {ANDROID_INITIAL_ROLLOUT_FRACTION:.0%} submission"
        )
    if status is None:
        status = "draft" if CHANGES_NOT_SENT_FOR_REVIEW else "completed"
    if status not in PLAY_RELEASE_STATUSES:
        raise PromotionError("Play release status must be completed, draft, inProgress or halted")
    if user_fraction is not None and status not in ("inProgress", "halted"):
        raise PromotionError("userFraction requires a staged (inProgress) release")
    if status == "inProgress" and user_fraction is None:
        # fraction-less inProgress is the HALTED representation, not a writable
        # release; halting is an explicit Play Console (or halted) operation
        raise PromotionError("a staged (inProgress) release requires a userFraction")
    codes = [build_number, *extra_codes]
    if len(set(codes)) != len(codes):
        raise PromotionError("Play release version codes must be unique")
    for retained in retained_releases:
        if not isinstance(retained, dict) or retained.get("status") not in ("completed", "draft"):
            raise PromotionError("retained Play releases must be server-returned completed or draft releases")
        if set(codes) & set(release_codes(retained)):
            raise PromotionError("Play release version codes must be unique across written and retained releases")
    existing_notes = base_release.get("releaseNotes") if isinstance(base_release, dict) else None
    preserved_notes = existing_notes if isinstance(existing_notes, list) and existing_notes else None
    release: dict[str, object] = dict(base_release) if isinstance(base_release, dict) else {}
    release["name"] = release_name if release_name is not None else version
    release["versionCodes"] = codes
    release["status"] = status
    release["releaseNotes"] = preserved_notes if preserved_notes is not None else [{"language": "en-US", "text": notes}]
    release.pop("userFraction", None)
    if status != "inProgress" and "countryTargeting" in release:
        # Google permits countryTargeting only on an inProgress release;
        # carrying it into a completion PUT makes tracks.update reject the
        # whole request and wedges the rollout at its final hop.
        release.pop("countryTargeting", None)
    if user_fraction is not None:
        if not 0 < float(user_fraction) < 1:
            raise PromotionError("userFraction must be strictly between 0 and 1 (full rollout is status=completed)")
        release["userFraction"] = float(user_fraction)
    try:
        client.edits().tracks().update(
            packageName=PACKAGE_NAME,
            editId=edit_id,
            track="production",
            body={"track": "production", "releases": [release, *(dict(retained) for retained in retained_releases)]},
        ).execute()
        commit_kwargs: dict[str, object] = {"packageName": PACKAGE_NAME, "editId": edit_id}
        if automatic_review:
            commit_kwargs["changesInReviewBehavior"] = "ERROR_IF_IN_REVIEW"
            try:
                client.edits().commit(**commit_kwargs).execute()
                return False
            except Exception as exc:
                # A fallback is safe only for a new 10% submission or a halt, and only on Play's
                # explicit refusal to accept the automatic commit. A network error is ambiguous.
                if (
                    not hold_if_required
                    or getattr(getattr(exc, "resp", None), "status", None) != 400
                    or PLAY_HELD_REQUIRED not in str(exc).lower()
                ):
                    raise
                commit_kwargs["changesNotSentForReview"] = True
                client.edits().commit(**commit_kwargs).execute()
                return True
        if CHANGES_NOT_SENT_FOR_REVIEW:
            commit_kwargs["changesNotSentForReview"] = True
        client.edits().commit(**commit_kwargs).execute()
        return CHANGES_NOT_SENT_FOR_REVIEW
    except Exception as exc:
        if automatic_review and getattr(getattr(exc, "resp", None), "status", None) == 400:
            try:
                details = json.loads(getattr(exc, "content", b"{}"))["error"]["details"]
                already_in_review = any(detail.get("reason") == "CHANGES_ALREADY_IN_REVIEW" for detail in details)
            except (TypeError, ValueError, KeyError, AttributeError):
                already_in_review = False
            if already_in_review:
                raise PlayReviewBlocked("Play already has changes in review") from exc
            if PLAY_HELD_REQUIRED in str(exc).lower():
                raise PlayReviewBlocked("Play requires manual review submission") from exc
        # Surface Play's own API message (error code + field-level detail) inside
        # the train log; a bare "rejected" line cost a 2026-10-19 1%->10% ladder
        # hop its root cause — the train only printed this static string.
        detail = f": {exc}" if str(exc).strip() else ""
        raise PromotionError(f"Google Play rejected exact-code promotion to production{detail}") from exc


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm", required=True)
    parser.add_argument("--platform", required=True, choices=("ios", "android", "both"))
    parser.add_argument("--version", required=True)
    parser.add_argument("--ios-build")
    parser.add_argument("--android-build")
    parser.add_argument("--build-tag")
    parser.add_argument("--build-id")
    args = parser.parse_args()
    try:
        if args.confirm == "promote-internal-to-alpha":
            if args.platform != "android" or args.ios_build:
                raise PromotionError("internal-to-alpha promotion requires Android only")
            build_number = require_build(args.android_build, "BUILD_NUMBER")
            build_tag = require_build_tag(args.build_tag, args.version)
            build_id = require_build_id(args.build_id)
            client, edit_id = play_edit()
            promote_internal_android_to_alpha(client, edit_id, args.version, build_number, build_tag, build_id)
            print(
                f"Promoted Android {args.version} ({build_number}) from internal to alpha; held for review submission"
            )
            return 0
        if args.confirm != "submit-for-review":
            raise PromotionError("CONFIRM must be exactly submit-for-review")
        version_parts(args.version)
        ios = args.platform in ("ios", "both")
        android = args.platform in ("android", "both")
        if ios:
            require_build(args.ios_build, "PROMOTE_IOS_BUILD")
        elif args.ios_build:
            raise PromotionError("iOS build supplied for Android-only promotion")
        if android:
            require_build(args.android_build, "PROMOTE_ANDROID_BUILD")
        elif args.android_build:
            raise PromotionError("Android build supplied for iOS-only promotion")
        if ios and (hold := submission_hold("ios", args.version, args.ios_build)):
            raise PromotionError(hold)
        if android and (hold := submission_hold("android", args.version, args.android_build)):
            raise PromotionError(hold)
        release = Path(__file__).resolve().parents[1] / "changelog/releases" / f"{args.version}.json"
        ios_notes = require_notes(release, args.version, "ios") if ios else ""
        android_notes = require_notes(release, args.version, "android") if android else ""
        ios_build = prepare_ios(args.version, args.ios_build) if ios else None
        android_target = prepare_android(args.version, args.android_build) if android else None
        if ios_build:
            submit_ios(ios_build, ios_notes, locales=ios_live_locales())
            record_review_submission("ios", args.version)
        if android_target:
            submit_android(*android_target, args.version, args.android_build, android_notes)
            record_review_submission("android", args.version, args.android_build)
    except PromotionError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    print("Selected existing mobile build(s) submitted for store review")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
