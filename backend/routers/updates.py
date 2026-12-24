from html import escape as html_escape
import hmac
import hashlib
import json
import logging
import os
import random
import re
from datetime import datetime, timezone
from typing import Any, Optional, List, Dict, Literal, Tuple
from xml.sax.saxutils import escape as xml_escape

from fastapi import APIRouter, HTTPException, Header, Query
from fastapi.responses import Response, HTMLResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from desktop_download_page import download_landing_html
from database.desktop_previews import delist_preview, get_current_preview, get_preview_manifest, publish_preview
from database.desktop_update_channels import (
    admit_qualified_beta_manifest,
    capture_beta_admission,
    get_release_manifest,
    promote_channel,
    register_release_manifest,
    reserve_beta_candidate,
    set_beta_admission_enabled,
)
from database.desktop_beta_breakglass import emergency_rollout_beta, rollback_beta
from utils.admin_key import has_valid_admin_key
from database.redis_db import delete_generic_cache
from database.desktop_update_cache import BetaCacheUnavailable
from utils.desktop_update_resolver import live_cache_key, publish_beta_pointer_release, resolve_pointer_release
from utils.executors import db_executor, run_blocking
from utils.github_releases import (
    extract_key_value_pairs,
    get_omi_github_release_by_tag,
    get_omi_github_releases,
)
from utils.beta_candidate_evidence import BetaCandidateAdmissionError
from utils.beta_breakglass_evidence import build_emergency_beta_manifest, build_signed_beta_manifest
from utils.log_sanitizer import sanitize
from utils.metrics import (
    DESKTOP_UPDATE_FEED_VALID,
    DESKTOP_UPDATE_POINTER_MISMATCH_TOTAL,
    DESKTOP_UPDATE_RESOLUTION_TOTAL,
)
from utils.observability.fallback import record_fallback

router = APIRouter()
logger = logging.getLogger(__name__)


def _sanitize_update_error(exc: ValueError) -> str:
    """Sanitize internal ValueError strings to prevent API state leaks."""
    msg = str(exc)
    logger.warning("Sanitized internal exception: %s", msg)
    if "generation mismatch:" in msg:
        return "invalid_update_generation_state"
    if "current release mismatch" in msg:
        return "invalid_update_release_state"
    if "release_id already exists" in msg or "immutable metadata" in msg:
        return "invalid_update_immutable_conflict"
    if "invalid platform" in msg or "invalid channel" in msg:
        return "invalid_update_target"
    if "must be a" in msg or "is required" in msg or "is invalid" in msg or "must be 40" in msg or "must be ISO" in msg:
        return "invalid_update_parameter"
    if "missing" in msg or "does not exist" in msg or "unavailable" in msg or "disabled" in msg:
        return "invalid_update_precondition"
    return "invalid_update_state"


class DesktopWindowsUpdateFeedResponse(BaseModel):
    """Platform-scoped electron-updater feed selected by the backend."""

    requested_channel: Literal["beta", "stable"]
    served_channel: Literal["beta", "stable"]
    version: str
    feed_url: str


class ClearCacheResponse(BaseModel):
    """Ack for clearing the desktop releases cache."""

    success: bool = Field(description='Whether the cache was cleared.')
    message: str = Field(description='Human-readable confirmation.')


_SERVING_SHA_RE = re.compile(r"^[0-9a-f]{40}$")


class DesktopBackendServingObservation(BaseModel):
    """Live desktop-backend identity observed at pointer transition time."""

    model_config = ConfigDict(extra="forbid")

    release_sha: Optional[str] = None
    release_channel: Optional[str] = None
    chat_contract_version: Optional[str] = None
    health_url: str = Field(min_length=1)

    @field_validator("release_sha")
    @classmethod
    def _desktop_release_sha(cls, value: Optional[str]) -> Optional[str]:
        if value is None or _SERVING_SHA_RE.fullmatch(value):
            return value
        raise ValueError("release_sha must be 40 lowercase hex or null")


class ApiBackendServingObservation(BaseModel):
    """Live shared Python backend identity observed at pointer transition time."""

    model_config = ConfigDict(extra="forbid")

    release_sha: Optional[str] = None
    health_url: str = Field(min_length=1)

    @field_validator("release_sha")
    @classmethod
    def _api_release_sha(cls, value: Optional[str]) -> Optional[str]:
        if value is None or _SERVING_SHA_RE.fullmatch(value):
            return value
        raise ValueError("release_sha must be 40 lowercase hex or null")


class ServingBackendsObservation(BaseModel):
    """Provenance for the backends that were serving when a pointer moved."""

    model_config = ConfigDict(extra="forbid")

    desktop_backend: DesktopBackendServingObservation
    api_backend: ApiBackendServingObservation
    captured_at: str = Field(min_length=1)

    @field_validator("captured_at")
    @classmethod
    def _captured_at_utc(cls, value: str) -> str:
        try:
            moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("captured_at must be ISO-8601 UTC") from exc
        if moment.tzinfo is None or moment.utcoffset() is None:
            raise ValueError("captured_at must be ISO-8601 UTC")
        return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class DesktopChannelPromotionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    platform: str = Field(pattern="^(macos|windows|linux)$")
    channel: str = Field(pattern="^(beta|stable)$")
    release_id: str
    expected_generation: Optional[int] = Field(default=None, ge=0)
    expected_current_release_id: Optional[str] = None
    operation: Literal["promote", "repoint"] = "promote"
    serving_backends: Optional[ServingBackendsObservation] = None


class BetaCandidatePromotionRequest(BaseModel):
    """The caller can name one immutable macOS candidate and nothing else."""

    model_config = ConfigDict(extra="forbid")

    tag: str = Field(pattern=r"^v[0-9]+\.[0-9]+\.[0-9]+\+[1-9][0-9]*-macos$")


class BetaAdmissionControlRequest(BaseModel):
    """The operator can pause/resume only the one server-owned Beta fence."""

    model_config = ConfigDict(extra="forbid")

    promotion_enabled: StrictBool


class BetaBreakglassRequest(BaseModel):
    """Bound incident evidence and CAS inputs for one macOS Beta emergency."""

    model_config = ConfigDict(extra="forbid")

    operation: Literal["rollback", "rollout"]
    current_release_id: str = Field(pattern=r"^v[0-9]+\.[0-9]+(?:\.[0-9]+)?\+[1-9][0-9]*-macos$")
    target_release_id: str = Field(pattern=r"^v[0-9]+\.[0-9]+(?:\.[0-9]+)?\+[1-9][0-9]*-macos$")
    expected_generation: int = Field(ge=0)
    actor: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=1, max_length=1000)
    incident_url: str = Field(
        pattern=r"^https://github\.com/BasedHardware/omi/(?:issues|discussions)/[1-9][0-9]*(?:[/?#].*)?$"
    )
    request_id: str = Field(
        pattern=r"^https://github\.com/BasedHardware/omi/actions/runs/[1-9][0-9]*/attempts/[1-9][0-9]*$"
    )
    normal_path_unavailable: Optional[str] = Field(default=None, min_length=1, max_length=1000)


class DesktopPreviewPublishRequest(BaseModel):
    """Immutable metadata for a signed desktop preview artifact."""

    slug: str
    source_sha: str
    dmg_url: str
    dmg_sha256: str
    app_name: str
    bundle_id: str
    url_scheme: str
    built_at: str
    signer: str
    notarization: str
    notes: Optional[str] = None
    backend_url: Optional[str] = None
    expected_generation: Optional[int] = Field(default=None, ge=0)


class DesktopPreviewDelistRequest(BaseModel):
    """Compare-and-delete request for a mutable preview landing-page pointer."""

    expected_generation: int = Field(ge=0)


VALID_CHANNELS = {"beta", "stable"}
# The +build component is optional: Windows releases (desktop_windows_release.yml)
# tag v{major}.{minor}.{patch}-windows with no build number; macOS/Codemagic tags
# always carry one.
DESKTOP_RELEASE_TAG_PATTERN = re.compile(
    r'^v?\d+\.\d+(?:\.\d+)?(?:\+\d+)?-(?:desktop|macos|windows|linux)(?:-(?:cm|auto))?$',
    re.IGNORECASE,
)

_XML_ATTR_ENTITIES = {'"': '&quot;', "'": '&apos;'}


def _xml_attr(value: str) -> str:
    """Escape a string for use inside XML double-quoted attributes."""
    return xml_escape(value, _XML_ATTR_ENTITIES)


def _parse_desktop_version(tag_name: str) -> Optional[Dict[str, str]]:
    """
    Parse desktop version from tag name.
    Expected format: v1.0.77+464-desktop-cm or v1.0.77+464-macos-cm or v1.0.77+464-desktop-auto or v0.6.4+6004-macos
    The patch component is optional (newer tags use 2-component versions, e.g. v11.0+11000-macos);
    it defaults to "0" when absent. The +build component is optional for
    Windows only (desktop_windows_release.yml tags v1.2.0-windows with no
    build); every other platform's grammar still requires it.
    Returns dict with version info or None if invalid.
    """
    # Match pattern: v{major}.{minor}[.{patch}][+{build}]-{platform}[-{cm|auto}]
    pattern = r'^v?(\d+)\.(\d+)(?:\.(\d+))?(?:\+(\d+))?-(desktop|macos|windows|linux)(?:-(?:cm|auto))?$'
    match = re.match(pattern, tag_name, re.IGNORECASE)

    if not match:
        return None

    major, minor, patch, build, tag_platform = match.groups()
    if build is None and tag_platform.lower() != 'windows':
        return None
    patch = patch if patch is not None else '0'
    version = f"{major}.{minor}.{patch}" if build is None else f"{major}.{minor}.{patch}+{build}"
    build = build if build is not None else '0'

    return {
        'major': major,
        'minor': minor,
        'patch': patch,
        'build': build,
        'version': version,
        'tag_name': tag_name,
    }


def _parse_changelog_to_changes(changelog: List[str], release_body: str) -> List[Dict[str, str]]:
    """
    Parse changelog into desktop_updater changes format.

    Args:
        changelog: List of changelog items from KEY_VALUE_START section
        release_body: Full release body for fallback parsing

    Returns:
        List of change objects with type and message
    """
    changes = []

    # First try to use the structured changelog from KEY_VALUE section
    if changelog:
        for item in changelog:
            item = item.strip()
            if not item:
                continue

            # Try to detect type from keywords
            change_type = "feature"
            item_lower = item.lower()
            if any(word in item_lower for word in ["fix", "fixed", "bug", "issue"]):
                change_type = "fix"
            elif any(word in item_lower for word in ["improve", "performance", "optimization"]):
                change_type = "improvement"
            elif any(word in item_lower for word in ["breaking", "deprecated"]):
                change_type = "breaking"

            changes.append({"type": change_type, "message": item})

    # If no structured changelog, try to parse "What's Changed" section
    if not changes and release_body:
        lines = release_body.split('\n')
        in_changes_section = False

        for line in lines:
            line = line.strip()

            # Detect "What's Changed" section
            if "what's changed" in line.lower():
                in_changes_section = True
                continue

            # Stop at next section or HTML comment
            if in_changes_section and (line.startswith('##') or line.startswith('<!--')):
                break

            # Parse bullet points
            if in_changes_section and line.startswith('*'):
                message = line.lstrip('*').strip()
                if message and not message.startswith('http'):  # Skip PR links
                    # Detect change type
                    change_type = "feature"
                    message_lower = message.lower()
                    if any(word in message_lower for word in ["fix", "fixed", "bug"]):
                        change_type = "fix"
                    elif any(word in message_lower for word in ["improve", "performance"]):
                        change_type = "improvement"

                    changes.append({"type": change_type, "message": message})

    # Default fallback
    if not changes:
        changes.append({"type": "feature", "message": "New version available"})

    return changes


def _get_sparkle_zip_download_url(release: Dict) -> Optional[str]:
    """Get the Sparkle ZIP download URL from GitHub release assets."""
    for asset in release.get("assets", []):
        if asset.get("name", "") == "Omi.zip":
            return asset.get("browser_download_url")
    return None


def _get_dmg_download_url(release: Dict) -> Optional[str]:
    """Get only the canonical lowercase ``omi.dmg`` installer URL.

    The release contract is case-sensitive.  Legacy names (including Omi Beta
    and arbitrary ``*.dmg`` assets) are deliberately ignored for both beta and
    stable fallback routes.
    """
    for asset in release.get("assets", []):
        if asset.get("name") == "omi.dmg":
            return asset.get("browser_download_url")
    return None


# Assets for the separately-installable "Omi Beta" identity (side-by-side with
# stable, PR #10059 re-land). Releases predating the dual-identity pipeline lack them.
BETA_IDENTITY_SPARKLE_ASSET = "Omi.Beta.zip"
BETA_IDENTITY_DMG_ASSET = "omi-beta.dmg"


def _get_asset_download_url(release: Dict, names: set) -> Optional[str]:
    for asset in release.get("assets", []):
        if asset.get("name", "") in names:
            return asset.get("browser_download_url")
    return None


async def _find_desktop_release_by_tag(tag_name: str) -> Optional[Dict]:
    """Raw GitHub release by tag, without the isLive filter.

    Pointer entries fabricate their asset list, so beta-identity asset lookups
    need the underlying release; the pointer itself already authorizes liveness.
    """
    if not tag_name:
        return None
    releases = await get_omi_github_releases("github_releases_desktop", tag_filter=DESKTOP_RELEASE_TAG_PATTERN)
    for release in releases or []:
        if release.get("tag_name") == tag_name:
            return release
    return None


async def _resolve_beta_identity_enclosure(entry: Dict) -> Optional[tuple]:
    """(download_url, ed_signature) of the Omi Beta artifact for this entry's release.

    None when the release predates the dual-identity pipeline — the item is then
    omitted from the beta feed rather than served with a stable-identity artifact.
    """
    release = entry["release"]
    metadata = entry.get("metadata") or {}
    url = _get_asset_download_url(release, {BETA_IDENTITY_SPARKLE_ASSET})
    signature = (metadata.get("betaEdSignature") or "").strip()
    if not url:
        tag = (entry.get("version_info") or {}).get("tag_name") or release.get("tag_name", "")
        gh_release = await _find_desktop_release_by_tag(tag)
        if not gh_release:
            return None
        url = _get_asset_download_url(gh_release, {BETA_IDENTITY_SPARKLE_ASSET})
        signature = (extract_key_value_pairs(gh_release.get("body", "")).get("betaEdSignature") or "").strip()
    if not url or not signature:
        return None
    return url, signature


async def _resolve_beta_identity_dmg(entry: Dict) -> Optional[str]:
    """Beta-identity DMG URL for this entry's release, or None when it predates
    the dual-identity pipeline."""
    url = _get_asset_download_url(entry["release"], {BETA_IDENTITY_DMG_ASSET})
    if url:
        return url
    tag = (entry.get("version_info") or {}).get("tag_name") or entry["release"].get("tag_name", "")
    gh_release = await _find_desktop_release_by_tag(tag)
    if not gh_release:
        return None
    return _get_asset_download_url(gh_release, {BETA_IDENTITY_DMG_ASSET})


def _get_windows_installer_download_url(release: Dict) -> Optional[str]:
    """Get only the canonical lowercase ``omi-setup.exe`` installer URL.

    Mirrors the case-sensitive macOS ``omi.dmg`` contract: versioned or
    otherwise-named ``*.exe`` assets are deliberately ignored.
    desktop_windows_release.yml uploads this canonical copy next to the
    versioned installer.
    """
    for asset in release.get("assets", []):
        if asset.get("name") == "omi-setup.exe":
            return asset.get("browser_download_url")
    return None


def _get_windows_update_feed_url(release: Dict) -> Optional[str]:
    """Return the immutable GitHub directory containing one Windows latest.yml."""
    tag_name = release.get("tag_name", "")
    version_info = _parse_desktop_version(tag_name)
    if not version_info or not tag_name.lower().endswith("-windows"):
        return None
    if not any(asset.get("name") == "latest.yml" for asset in release.get("assets", [])):
        return None
    return f"https://github.com/BasedHardware/omi/releases/download/{tag_name}/"


def _get_installer_download_url(release: Dict, platform: str) -> Optional[str]:
    """Resolve the manual-download installer asset for one platform."""
    if platform == "windows":
        return _get_windows_installer_download_url(release)
    return _get_dmg_download_url(release)


async def _get_legacy_live_desktop_releases(platform: str) -> List[Dict]:
    """
    Fetch and filter live desktop releases for a given platform.
    Returns list of releases sorted by published date (newest first).
    Each entry includes release, version_info, metadata (KEY_VALUE_START fields),
    and channel (beta or stable).
    """
    cache_key = "github_releases_desktop"
    # Paginate the legacy fallback so a stable release cannot silently vanish
    # when it rolls off GitHub's first 100 releases (root cause of #9079).
    releases = await get_omi_github_releases(cache_key, tag_filter=DESKTOP_RELEASE_TAG_PATTERN)

    if not releases:
        return []

    desktop_releases = []
    for release in releases:
        if release.get("draft") or not release.get("published_at"):
            continue

        tag_name = release.get("tag_name", "")

        if not (
            tag_name.endswith("-desktop-cm")
            or tag_name.endswith(f"-{platform}-cm")
            or tag_name.endswith("-desktop-auto")
            or tag_name.endswith(f"-{platform}")
        ):
            continue

        version_info = _parse_desktop_version(tag_name)
        if not version_info:
            continue

        kv = extract_key_value_pairs(release.get("body", ""))
        if platform == "windows" and "isLive" not in kv:
            # Windows releases (desktop_windows_release.yml) carry no KEY_VALUE
            # block; GitHub's own release state is the contract there: every
            # published release is live, and the prerelease flag IS the channel
            # (auto-cut = prerelease/beta; a human promotes to stable by
            # clearing the flag). An explicit KEY_VALUE block still wins.
            is_live = True
            channel = "beta" if release.get("prerelease") else "stable"
        else:
            is_live = kv.get("isLive", "false").lower() == "true"
            channel = kv.get("channel", "beta").lower()
        if not is_live:
            continue

        if channel not in VALID_CHANNELS:
            channel = "beta"

        desktop_releases.append(
            {
                "release": release,
                "version_info": version_info,
                "metadata": kv,
                "channel": channel,
            }
        )

    desktop_releases.sort(key=lambda x: x["release"].get("published_at", ""), reverse=True)
    return desktop_releases


def _pointer_release_to_entry(release: Dict[str, Any], channel: str, source: str) -> Dict[str, Any]:
    manifest = release["manifest"]
    assets = [{"name": "Omi.zip", "browser_download_url": manifest["zip_url"]}]
    if manifest.get("dmg_url"):
        assets.append({"name": "omi.dmg", "browser_download_url": manifest["dmg_url"]})

    return {
        "channel": channel,
        "source": source,
        "release": {
            "tag_name": manifest["release_id"],
            "published_at": manifest.get("published_at") or manifest["created_at"],
            "body": "",
            "assets": assets,
        },
        "version_info": {
            "version": manifest["version"],
            "build": str(manifest["build_number"]),
            "tag_name": manifest["release_id"],
        },
        "metadata": {
            "edSignature": manifest["ed_signature"],
            "changelog": manifest.get("changelog", []),
            "mandatory": "true" if manifest.get("mandatory") else "false",
            "sourceSha": manifest["app_source_sha"],
        },
    }


def _reconciliation_sample_rate() -> float:
    try:
        return min(1.0, max(0.0, float(os.getenv("DESKTOP_UPDATE_RECONCILE_SAMPLE_RATE", "0.01"))))
    except ValueError:
        return 0.01


def _newest_release_by_channel(entries: List[Dict]) -> Dict[str, Dict]:
    newest: Dict[str, Dict] = {}
    for entry in entries:
        channel = entry["channel"]
        current = newest.get(channel)
        if current is None or entry["release"].get("published_at", "") > current["release"].get("published_at", ""):
            newest[channel] = entry
    return newest


def _record_pointer_mismatches(platform: str, pointer_entries: List[Dict], legacy_entries: List[Dict]) -> None:
    legacy_by_channel = _newest_release_by_channel(legacy_entries)
    for pointer in pointer_entries:
        channel = pointer["channel"]
        legacy = legacy_by_channel.get(channel)
        if legacy is None:
            DESKTOP_UPDATE_POINTER_MISMATCH_TOTAL.labels(platform=platform, channel=channel, field="missing").inc()
            continue
        comparisons = {
            "build": (pointer["version_info"]["build"], legacy["version_info"]["build"]),
            "zip_url": (
                _get_sparkle_zip_download_url(pointer["release"]),
                _get_sparkle_zip_download_url(legacy["release"]),
            ),
            "dmg_url": (_get_dmg_download_url(pointer["release"]), _get_dmg_download_url(legacy["release"])),
        }
        for field, (pointer_value, legacy_value) in comparisons.items():
            if pointer_value != legacy_value:
                DESKTOP_UPDATE_POINTER_MISMATCH_TOTAL.labels(platform=platform, channel=channel, field=field).inc()
                logger.warning(
                    "desktop_update_pointer_mismatch platform=%s channel=%s field=%s",
                    platform,
                    channel,
                    field,
                )


async def _get_live_desktop_releases(platform: str) -> List[Dict]:
    """Resolve explicit pointers first, then exact-channel legacy releases.

    A validated pointer LKG is used before the legacy GitHub scan. Stable never
    falls through to beta. Set DESKTOP_UPDATE_POINTERS_MODE=legacy as a kill
    switch while the dual-path rollout is being observed.
    """
    if os.getenv("DESKTOP_UPDATE_POINTERS_MODE", "primary").lower() == "legacy":
        releases = await _get_legacy_live_desktop_releases(platform)
        record_fallback(
            component='other',
            from_mode='desktop_update_pointer',
            to_mode='desktop_update_legacy',
            reason='policy',
            outcome='degraded',
            log=logger,
        )
        for entry in releases:
            DESKTOP_UPDATE_RESOLUTION_TOTAL.labels(
                platform=platform, channel=entry["channel"], source="legacy_forced", app_build="unknown"
            ).inc()
            DESKTOP_UPDATE_FEED_VALID.labels(platform=platform, channel=entry["channel"]).set(1)
        return releases

    pointer_entries: List[Dict] = []
    missing: Dict[str, str] = {}
    for channel in ("stable", "beta"):
        release, source, reason = await run_blocking(db_executor, resolve_pointer_release, platform, channel)
        if release is None:
            # A Redis outage can hide a pending rollback. Only an authoritative
            # miss permits legacy macOS Beta when no validated cache remains.
            if (platform, channel) != ("macos", "beta") or reason == "pointer_missing":
                missing[channel] = reason or "pointer_missing"
            continue
        pointer_entries.append(_pointer_release_to_entry(release, channel, source))

    legacy_entries: List[Dict] = []
    should_reconcile = bool(pointer_entries) and random.random() < _reconciliation_sample_rate()
    if missing or should_reconcile:
        legacy_entries = await _get_legacy_live_desktop_releases(platform)

    if should_reconcile:
        _record_pointer_mismatches(platform, pointer_entries, legacy_entries)

    resolved = list(pointer_entries)
    legacy_by_channel = _newest_release_by_channel(legacy_entries)
    for channel, reason in missing.items():
        legacy = legacy_by_channel.get(channel)
        if legacy is None:
            continue
        legacy = {**legacy, "source": "legacy_fallback"}
        resolved.append(legacy)
        record_fallback(
            component='other',
            from_mode='desktop_update_pointer_lkg',
            to_mode='desktop_update_legacy',
            reason='config_incomplete' if reason == 'pointer_missing' else 'other',
            outcome='recovered',
            log=logger,
        )
        DESKTOP_UPDATE_RESOLUTION_TOTAL.labels(
            platform=platform, channel=channel, source="legacy_fallback", app_build="unknown"
        ).inc()
        DESKTOP_UPDATE_FEED_VALID.labels(platform=platform, channel=channel).set(1)

    resolved.sort(key=lambda entry: entry["release"].get("published_at", ""), reverse=True)
    return resolved


def _pick_installer_entry(desktop_releases: List[Dict], platform: str, channel: str) -> Optional[Tuple[Dict, str]]:
    """Newest entry in one channel that carries a resolvable installer asset."""
    for entry in desktop_releases:
        if entry["channel"] != channel:
            continue
        installer_url = _get_installer_download_url(entry["release"], platform)
        if installer_url:
            return entry, installer_url
    return None


def _pick_windows_update_feed_entry(entries: List[Dict], channel: str) -> Optional[Tuple[Dict, str]]:
    """Pick the newest release in one channel that carries updater metadata."""
    for entry in entries:
        if entry["channel"] != channel:
            continue
        feed_url = _get_windows_update_feed_url(entry["release"])
        if feed_url:
            return entry, feed_url
    return None


def _preview_download_landing_html(manifest: Dict[str, Any]) -> str:
    """Render a public preview landing page from already-validated metadata.

    The registry still treats notes and app identity as untrusted text because
    they originate with a CI payload. Escape every dynamic HTML value rather
    than relying on the publisher's credentials as an XSS boundary.
    """
    app_name = html_escape(str(manifest["app_name"]), quote=True)
    slug = html_escape(str(manifest["slug"]), quote=True)
    source_sha = html_escape(str(manifest["source_sha"]), quote=True)
    built_at = html_escape(str(manifest["built_at"]), quote=True)
    notes = html_escape(str(manifest.get("notes") or ""), quote=True)
    dmg_url = html_escape(str(manifest["dmg_url"]), quote=True)
    notes_html = f'<p class="notes">{notes}</p>' if notes else ""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta http-equiv="refresh" content="2;url={dmg_url}">
    <title>Download {app_name} for macOS</title>
    <style>
        * {{ box-sizing: border-box; }}
        body {{ margin: 0; min-height: 100vh; display: grid; place-items: center; background: #0a0a0a;
               color: #f5f5f5; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }}
        main {{ width: min(620px, calc(100% - 48px)); padding: 40px; border: 1px solid #2a2a2a; border-radius: 16px;
               background: #121212; text-align: center; }}
        h1 {{ margin: 0 0 12px; font-size: 28px; }}
        p {{ color: #b6b6b6; line-height: 1.5; }}
        code {{ display: block; overflow-wrap: anywhere; padding: 12px; border-radius: 8px; background: #1c1c1c;
               color: #e8e8e8; font-size: 13px; }}
        a {{ color: #ffffff; }}
        .notes {{ white-space: pre-wrap; }}
        .meta {{ margin-top: 24px; text-align: left; font-size: 13px; color: #909090; }}
    </style>
</head>
<body>
    <main>
        <h1>Downloading {app_name}</h1>
        <p>Your macOS preview download should start automatically.</p>
        <p><a href="{dmg_url}">Download the preview DMG</a></p>
        {notes_html}
        <div class="meta">
            <p>Preview branch: <strong>{slug}</strong></p>
            <p>Approved source commit:</p>
            <code>{source_sha}</code>
            <p>Build time: {built_at}</p>
        </div>
    </main>
</body>
</html>"""


def _format_changelog_html(changes: List[Dict[str, str]]) -> str:
    """Format changelog as HTML for Sparkle appcast"""
    if not changes:
        return "<p>Bug fixes and improvements</p>"

    html = "<ul>"
    for change in changes:
        change_type = change.get('type') or 'improvement'
        message = str(change.get('message') or '')
        icon = {'feature': '&#10024;', 'fix': '&#128027;', 'improvement': '&#9889;', 'breaking': '&#9888;'}.get(
            change_type, '&#8226;'
        )
        html += f"<li>{icon} {xml_escape(message)}</li>"

    html += "</ul>"
    return html


def _generate_appcast_xml(items: List[Dict], platform: str) -> str:
    """
    Generate Sparkle 2.0 appcast XML with channel support.
    Stable items get no <sparkle:channel> tag (Sparkle default).
    Beta items get <sparkle:channel>beta</sparkle:channel>.
    """
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<rss version="2.0" xmlns:sparkle="http://www.andymatuschak.org/xml-namespaces/sparkle">',
        '  <channel>',
        '    <title>Omi Desktop Updates</title>',
        '    <description>Omi AI Desktop Application</description>',
        '    <language>en</language>',
    ]

    for release_item in items:
        version = str(release_item.get('version') or '')
        short_version = str(release_item.get('shortVersion') or '')
        changes_html = _format_changelog_html(release_item.get('changes') or [])
        pub_date = str(release_item.get('date') or '')
        url = str(release_item.get('url') or '')
        ed_signature = str(release_item.get('edSignature') or '').strip()
        channel = release_item.get('channel') or 'beta'

        if not url:
            continue

        # Escape CDATA-unsafe sequences in changelog HTML
        safe_html = changes_html.replace(']]>', ']]]]><![CDATA[>')

        lines.append('    <item>')
        lines.append(f'      <title>Omi {xml_escape(version)}</title>')
        lines.append(f'      <sparkle:version>{xml_escape(short_version)}</sparkle:version>')
        lines.append(f'      <sparkle:shortVersionString>{xml_escape(version)}</sparkle:shortVersionString>')
        lines.append(f'      <description><![CDATA[{safe_html}]]></description>')
        lines.append(f'      <pubDate>{xml_escape(pub_date)}</pubDate>')

        enclosure = f'      <enclosure url="{_xml_attr(url)}" type="application/octet-stream" sparkle:os="{_xml_attr(platform)}"'
        if ed_signature:
            enclosure += f' sparkle:edSignature="{_xml_attr(ed_signature)}"'
        enclosure += ' />'
        lines.append(enclosure)

        # Stable = no channel tag (Sparkle default). Beta = explicit tag.
        if channel == "beta":
            lines.append('      <sparkle:channel>beta</sparkle:channel>')

        if release_item.get('mandatory'):
            lines.append('      <sparkle:criticalUpdate />')

        lines.append('    </item>')

    lines.append('  </channel>')
    lines.append('</rss>')
    return '\n'.join(lines)


async def _appcast_items(entries: List[Dict], platform: str, identity: str) -> List[Dict]:
    """The appcast items one app identity is offered from newest-first entries."""
    # Deduplicate: latest release per channel
    seen_channels = set()
    items: List[Dict] = []

    for entry in entries:
        channel = entry["channel"]
        wanted_channel = "beta" if identity == "beta" else "stable"
        if channel != wanted_channel:
            continue
        if channel in seen_channels:
            continue
        seen_channels.add(channel)

        release = entry["release"]
        version_info = entry["version_info"]
        kv = entry["metadata"]

        changelog = kv.get("changelog") or []
        mandatory = str(kv.get("mandatory") or "false").lower() == "true"
        ed_signature = kv.get("edSignature") or ""

        changes = _parse_changelog_to_changes(changelog, release.get("body") or "")
        if identity == "beta":
            beta_enclosure = await _resolve_beta_identity_enclosure(entry)
            if beta_enclosure is None:
                seen_channels.discard(channel)
                continue
            download_url, ed_signature = beta_enclosure
        else:
            download_url = _get_sparkle_zip_download_url(release)

        if not download_url:
            seen_channels.discard(channel)
            continue

        items.append(
            {
                "version": version_info["version"],
                "shortVersion": version_info["build"],
                "changes": changes,
                "date": release.get("published_at"),
                "mandatory": mandatory,
                "url": download_url,
                "platform": platform,
                "edSignature": ed_signature,
                "channel": channel,
            }
        )
    return items


# Sparkle's User-Agent is "<app name>/<CFBundleShortVersionString> Sparkle/<version>", e.g.
# "Omi Beta/0.12.585 Sparkle/2.9.4": it carries the marketing version, not CFBundleVersion.
_SPARKLE_USER_AGENT = re.compile(r'/(\d{1,9}(?:\.\d{1,9}){0,2}) Sparkle/\d', re.ASCII)


def _sparkle_client_build(user_agent: Optional[str]) -> Optional[int]:
    """CFBundleVersion of the calling Sparkle app, or None when the caller is not Sparkle.

    desktop_auto_release.yml derives the build by folding the version's components in base
    1000 (0.12.585 -> 12585). The same fold leaves a bare build number unchanged.
    """
    match = _SPARKLE_USER_AGENT.search(user_agent or '')
    if not match:
        return None
    build = 0
    for component in match.group(1).split('.'):
        build = build * 1000 + int(component)
    return build


def _sparkle_bridge() -> Optional[Tuple[int, str]]:
    """(build, tag) of the EdDSA key-rotation bridge release, or None when it is not configured."""
    build = os.getenv('OMI_DESKTOP_SPARKLE_BRIDGE_BUILD', '').strip()
    tag = os.getenv('OMI_DESKTOP_SPARKLE_BRIDGE_TAG', '').strip()
    if not build and not tag:
        return None
    version = _parse_desktop_version(tag)
    # A build above the tag's own would offer clients already on the bridge that same release forever.
    if not version or not tag.endswith('-macos') or version['build'] != build:
        logger.warning('desktop_sparkle_bridge_misconfigured build=%s tag=%s', sanitize(build), sanitize(tag))
        return None
    return int(build), tag


async def _sparkle_bridge_items(
    platform: str, identity: str, user_agent: Optional[str], latest: List[Dict]
) -> List[Dict]:
    """The bridge release for a macOS client older than it; empty means serve `latest`.

    Only a channel whose latest is past the bridge offers it: until then that latest is signed
    with the previous key, and a bridge still on Beta must not reach Stable.

    The bridge is the last release signed with the previous Sparkle key and the first to embed
    the current one, so an app that trusts only the previous key can always install it.
    """
    bridge = _sparkle_bridge() if platform == 'macos' else None
    if bridge is None:
        return []
    bridge_build, tag = bridge
    client_build = _sparkle_client_build(user_agent)
    if client_build is None or client_build >= bridge_build:
        return []
    if not latest or int(latest[0]['shortVersion']) <= bridge_build:
        return []

    items: List[Dict] = []
    try:
        release = await _find_desktop_release_by_tag(tag) or await get_omi_github_release_by_tag(tag)
        if release and not release.get('draft'):
            version = _parse_desktop_version(tag) or {}
            entry = {
                'channel': identity,
                'release': release,
                # Shown to the user, so without "+build", as a pointer entry shows it.
                'version_info': {**version, 'version': version['version'].partition('+')[0]},
                'metadata': extract_key_value_pairs(release.get('body') or ''),
            }
            items = [item for item in await _appcast_items([entry], platform, identity) if item['edSignature']]
    except Exception as exc:
        logger.warning('desktop_sparkle_bridge_error tag=%s error=%s', tag, sanitize(str(exc)))
    if not items:
        record_fallback(
            component='other',
            from_mode='desktop_sparkle_bridge',
            to_mode='desktop_update_latest',
            reason='config_incomplete',
            outcome='degraded',
            log=logger,
        )
    return items


@router.get("/v2/desktop/appcast.xml")
async def get_desktop_appcast_xml(
    platform: str = Query(default="macos", pattern="^(macos|windows|linux)$"),
    identity: str = Query(default="stable", pattern="^(stable|beta)$"),
    user_agent: Optional[str] = Header(default=None, include_in_schema=False),
):
    """
    Sparkle appcast XML endpoint for desktop auto-updates.

    identity=beta is requested only by the separately-installable "Omi Beta" app
    (its SUFeedURL carries the parameter): it gets beta-channel items only, with
    beta-identity enclosures, so Sparkle can never replace it with a
    stable-identity bundle.

    The default (stable-identity) feed serves only the stable channel. Stable.app
    must not Sparkle-install beta-channel Omi.zip builds; that leftover path left
    the same bundle on production APIs with newer Swift. Old Stable clients that
    still request Sparkle channel=beta therefore freeze until macos-stable
    surpasses their build.

    While OMI_DESKTOP_SPARKLE_BRIDGE_BUILD and _TAG are set and the channel's latest is past
    the bridge release, a macOS Sparkle client older than the bridge is offered it first (see
    _sparkle_bridge_items).
    """
    try:
        desktop_releases = await _get_live_desktop_releases(platform)

        if not desktop_releases:
            raise HTTPException(status_code=404, detail=f"No desktop releases found for platform: {platform}")

        latest = await _appcast_items(desktop_releases, platform, identity)
        items = await _sparkle_bridge_items(platform, identity, user_agent, latest) or latest

        xml_content = _generate_appcast_xml(items, platform)

        return Response(
            content=xml_content,
            media_type="application/xml",
            headers={"Cache-Control": "max-age=300"},
        )
    except HTTPException:
        raise
    except Exception as e:
        # CWE-209: never reflect internal exception text to desktop clients.
        # Full diagnostic stays server-side, token/PII-scrubbed per logging policy.
        logger.error("Error generating appcast: %s", sanitize(str(e)), exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to generate desktop appcast.")


@router.get("/v2/desktop/download/latest")
async def download_latest_desktop_release(
    platform: str = Query(default="macos", pattern="^(macos|windows|linux)$"),
    channel: str = Query(default="stable", pattern="^(beta|stable)$"),
    identity: Optional[str] = Query(default=None, pattern="^(stable|beta)$"),
):
    """
    Serve the latest desktop release installer as an auto-download landing page.
    Both channels resolve only from their explicit channel pointer or the same
    channel in the legacy release metadata; the requested channel is strict
    (404 when empty — QA/tooling contract).
    Defaults to stable channel (for macos.omi.me). Use channel=beta for QA.
    identity selects which installer that channel serves: identity=beta is the
    separately-installable "Omi Beta" DMG that runs side-by-side with stable.
    When identity is absent it follows the channel (channel=beta alone serves
    the beta-identity DMG — the macos.omi.me/beta redirect contract); pass
    identity explicitly to request the cross product.
    """
    if identity is None:
        # macos.omi.me/beta redirects here with only channel=beta — the URL-map redirect
        # cannot add identity=beta, and defaulting identity to "stable" made the public
        # beta link serve the stable-identity omi.dmg (production bundle id, production
        # services) from the beta pointer. A user who asked for a channel implicitly
        # asked for that channel's identity; explicit identity=stable&channel=beta stays
        # available for tooling that genuinely wants the cross product.
        identity = channel
    if identity == "beta":
        channel = "beta"
    desktop_releases = await _get_live_desktop_releases(platform)
    if not desktop_releases:
        raise HTTPException(status_code=404, detail=f"No live desktop releases found for platform: {platform}")

    if identity == "beta" and platform == "macos":
        # Serve only the side-by-side Omi Beta DMG. Falling back to omi.dmg would
        # install the stable-identity app from a "get Beta" link.
        for entry in desktop_releases:
            if entry["channel"] != channel:
                continue
            installer_url = await _resolve_beta_identity_dmg(entry)
            if installer_url:
                version = entry["version_info"]["version"]
                return HTMLResponse(
                    content=download_landing_html(installer_url, channel=channel, version=version, platform=platform)
                )
        raise HTTPException(status_code=404, detail=f"No installer found for platform {platform}, channel: {channel}")

    picked = _pick_installer_entry(desktop_releases, platform, channel)
    if picked is None:
        raise HTTPException(status_code=404, detail=f"No installer found for platform {platform}, channel: {channel}")
    entry, installer_url = picked
    version = entry["version_info"]["version"]
    return HTMLResponse(
        content=download_landing_html(installer_url, channel=channel, version=version, platform=platform)
    )


@router.get("/v2/desktop/download/beta")
async def download_beta_desktop_release(
    platform: str = Query(default="macos", pattern="^(macos|windows|linux)$"),
):
    """
    Serve the latest beta release as an auto-download landing page.
    Legacy convenience route: macos.omi.me/beta now redirects straight to
    /v2/desktop/download/latest?channel=beta (URL-map urlRedirect.pathRedirect
    does carry query params); kept for old shared links. Serves the
    side-by-side Omi Beta identity once a live beta release ships it.
    """
    return await download_latest_desktop_release(platform=platform, channel="beta", identity="beta")


@router.get(
    "/v2/desktop/update-feed/windows",
    response_model=DesktopWindowsUpdateFeedResponse,
)
async def get_windows_desktop_update_feed(
    response: Response,
    channel: str = Query(default="stable", pattern="^(beta|stable)$"),
):
    """Resolve one immutable, platform-scoped electron-updater feed.

    The GitHub provider's repository-wide ``/releases/latest`` endpoint can
    select a macOS release in this multi-platform repository. Windows clients
    use this endpoint first, then point the generic provider at the selected
    release directory. Stable never falls through to beta. Beta may fall back
    to stable while the prerelease slot is empty after a promotion.
    """
    response.headers["Cache-Control"] = "no-store"
    desktop_releases = await _get_live_desktop_releases("windows")
    picked = _pick_windows_update_feed_entry(desktop_releases, channel)
    served_channel = channel
    if picked is None and channel == "beta":
        picked = _pick_windows_update_feed_entry(desktop_releases, "stable")
        if picked is not None:
            served_channel = "stable"
            record_fallback(
                component="other",
                from_mode="desktop_windows_update_feed_beta",
                to_mode="desktop_windows_update_feed_stable",
                reason="other",
                outcome="recovered",
                log=logger,
            )
    if picked is None:
        raise HTTPException(
            status_code=404,
            detail=f"No Windows update feed found for channel: {channel}",
            headers={"Cache-Control": "no-store"},
        )
    entry, feed_url = picked
    return {
        "requested_channel": channel,
        "served_channel": served_channel,
        "version": entry["version_info"]["version"],
        "feed_url": feed_url,
    }


@router.get("/v2/desktop/download/windows")
async def download_windows_desktop_release(
    channel: str = Query(default="stable", pattern="^(beta|stable)$"),
):
    """
    Serve the latest Windows release as an auto-download landing page.

    Public-link endpoint behind windows.omi.me (stable) and windows.omi.me/beta
    (channel=beta). Unlike /v2/desktop/download/latest, an empty requested
    channel falls back to the other one: the Windows beta slot empties every
    time a prerelease is promoted to stable (channel = GitHub release state),
    and a shared public link must keep serving an installer through that
    window. The landing page always shows the channel actually served.
    """
    desktop_releases = await _get_live_desktop_releases("windows")
    if not desktop_releases:
        raise HTTPException(status_code=404, detail="No live desktop releases found for platform: windows")

    served_channel = channel
    picked = _pick_installer_entry(desktop_releases, "windows", channel)
    if picked is None:
        fallback_channel = "beta" if channel == "stable" else "stable"
        picked = _pick_installer_entry(desktop_releases, "windows", fallback_channel)
        if picked is not None:
            served_channel = fallback_channel
            record_fallback(
                component='other',
                from_mode=f'desktop_download_{channel}',
                to_mode=f'desktop_download_{fallback_channel}',
                reason='other',
                # beta->stable hands out the same-or-newer qualified build;
                # stable->beta puts the public stable audience on a prerelease.
                outcome='recovered' if fallback_channel == 'stable' else 'degraded',
                log=logger,
            )
    if picked is None:
        raise HTTPException(status_code=404, detail=f"No installer found for platform windows, channel: {channel}")
    entry, installer_url = picked
    notice = ""
    if served_channel != channel:
        notice = (
            f"No {channel} build is published right now &mdash; serving the latest {served_channel} release instead."
        )
    return HTMLResponse(
        content=download_landing_html(
            installer_url,
            channel=served_channel,
            version=entry["version_info"]["version"],
            platform="windows",
            notice=notice,
        )
    )


def _preview_landing_response(result: Dict[str, Any]) -> HTMLResponse:
    return HTMLResponse(
        content=_preview_download_landing_html(result["manifest"]),
        headers={"Cache-Control": "no-store"},
    )


@router.get("/v2/desktop/previews/{slug}")
async def download_current_desktop_preview(slug: str):
    """Serve a public landing page for the current approved preview of one slug."""
    try:
        preview = await run_blocking(db_executor, get_current_preview, slug)
    except ValueError:
        raise HTTPException(status_code=404, detail="Preview not found") from None
    if preview is None:
        raise HTTPException(status_code=404, detail="Preview not found")
    return _preview_landing_response(preview)


@router.get("/v2/desktop/previews/{slug}/{source_sha}")
async def download_immutable_desktop_preview(slug: str, source_sha: str):
    """Serve a public landing page for one immutable approved preview artifact."""
    try:
        manifest = await run_blocking(db_executor, get_preview_manifest, slug, source_sha)
    except ValueError:
        raise HTTPException(status_code=404, detail="Preview not found") from None
    if manifest is None:
        raise HTTPException(status_code=404, detail="Preview not found")
    return _preview_landing_response({"manifest": manifest})


def _verify_admin_key(secret_key: str | None) -> None:
    if not has_valid_admin_key(secret_key):
        raise HTTPException(status_code=403, detail='You are not authorized to perform this action')


def _has_preview_publish_authorization(secret_key: str) -> bool:
    """Require a preview-only secret and fail closed when it is not configured."""
    preview_key = os.getenv("DESKTOP_PREVIEW_PUBLISH_KEY")
    return bool(preview_key) and hmac.compare_digest(secret_key.encode(), preview_key.encode())


def _has_beta_promotion_authorization(authorization: str | None) -> bool:
    """Keep the shared capability fail-closed and limited to this one route."""
    configured = os.getenv("BETA_PROMOTION_TOKEN")
    if not configured or not authorization or not authorization.startswith("Bearer "):
        return False
    return hmac.compare_digest(authorization.removeprefix("Bearer ").encode(), configured.encode())


@router.post("/v2/desktop/previews/publish", status_code=201)
async def publish_desktop_preview(request: DesktopPreviewPublishRequest, secret_key: str = Header(...)):
    """Register a preview artifact without touching normal desktop release state."""
    if not _has_preview_publish_authorization(secret_key):
        raise HTTPException(status_code=403, detail="You are not authorized to publish desktop previews")
    try:
        result = await run_blocking(
            db_executor,
            publish_preview,
            request.model_dump(exclude={"expected_generation"}),
            expected_generation=request.expected_generation,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=_sanitize_update_error(exc)) from exc
    return {"success": True, **result}


@router.delete("/v2/desktop/previews/{slug}")
async def delist_desktop_preview(
    slug: str,
    request: DesktopPreviewDelistRequest,
    secret_key: str = Header(...),
):
    """Remove only a slug's mutable landing-page pointer, retaining immutable artifacts."""
    if not _has_preview_publish_authorization(secret_key):
        raise HTTPException(status_code=403, detail="You are not authorized to delist desktop previews")
    try:
        result = await run_blocking(
            db_executor,
            delist_preview,
            slug,
            expected_generation=request.expected_generation,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=_sanitize_update_error(exc)) from exc
    return {"success": True, **result}


@router.post("/v2/desktop/clear-cache", response_model=ClearCacheResponse)
def clear_desktop_cache(secret_key: str = Header(...)):
    """
    Clear the GitHub releases cache for desktop updates.
    This forces the next appcast.xml request to fetch fresh data from GitHub.
    Last-known-good entries are deliberately preserved for incident recovery.
    """
    _verify_admin_key(secret_key)
    delete_generic_cache("github_releases_desktop")
    for platform in ("macos", "windows", "linux"):
        for channel in VALID_CHANNELS:
            delete_generic_cache(live_cache_key(platform, channel))
    return {"success": True, "message": "Desktop releases cache cleared successfully"}


@router.post("/v2/desktop/releases", status_code=201)
async def register_desktop_release(request: Dict[str, Any], secret_key: str = Header(...)):
    """Register an immutable release manifest without making it user-visible."""
    _verify_admin_key(secret_key)
    try:
        manifest = await run_blocking(db_executor, register_release_manifest, request)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=_sanitize_update_error(exc)) from exc
    return {"success": True, "manifest": manifest}


@router.post("/v2/desktop/beta/promote-candidate")
async def promote_beta_candidate(
    request: BetaCandidatePromotionRequest,
    authorization: str | None = Header(default=None),
):
    """Authenticate, independently admit, then atomically advance macOS Beta only."""
    if not _has_beta_promotion_authorization(authorization):
        raise HTTPException(status_code=401, detail="Unauthorized")
    try:
        control = await run_blocking(db_executor, capture_beta_admission, request.tag)
        manifest = await build_signed_beta_manifest(request.tag)
        receipt = await run_blocking(
            db_executor,
            admit_qualified_beta_manifest,
            manifest,
            control_generation=control["control_generation"],
        )
    except BetaCandidateAdmissionError:
        logger.info("beta_candidate_promotion tag=%s result=rejected", request.tag)
        raise HTTPException(status_code=422, detail="Beta candidate rejected") from None
    except ValueError:
        logger.info("beta_candidate_promotion tag=%s result=conflict", request.tag)
        raise HTTPException(status_code=409, detail="Beta candidate promotion conflict") from None
    # A prior successful commit can lose its cache deletion. Every committed
    # receipt, including an idempotent retry, repairs the Beta pointer and the
    # raw GitHub release projection used to resolve Omi.Beta.zip.
    await run_blocking(db_executor, delete_generic_cache, "github_releases_desktop")
    await run_blocking(db_executor, delete_generic_cache, live_cache_key("macos", "beta"))
    logger.info(
        "beta_candidate_promotion tag=%s result=%s", request.tag, "idempotent" if receipt["idempotent"] else "promoted"
    )
    return {
        "tag": receipt["manifest"]["release_id"],
        "release_id": receipt["manifest"]["release_id"],
        "generation": receipt["pointer"]["generation"],
        "idempotent": receipt["idempotent"],
    }


@router.post("/v2/desktop/beta/breakglass")
async def mutate_broken_beta(
    request: BetaBreakglassRequest,
    secret_key: str = Header(...),
):
    """Rollback or emergency-roll-forward only the hard-coded macOS Beta pointer."""
    # After an ambiguous rollback failure, retry the identical request (including
    # request_id). An uncommitted fence expires after five minutes. A committed
    # rollback is replayed from its audit and republishes the target.
    _verify_admin_key(secret_key)
    try:
        if request.operation == "rollback":
            receipt = await run_blocking(db_executor, rollback_beta, request.model_dump())
        else:
            if not request.normal_path_unavailable:
                raise HTTPException(
                    status_code=422, detail="Why normal Beta promotion cannot recover in time is required"
                )
            manifest = await build_emergency_beta_manifest(request.target_release_id)
            receipt = await run_blocking(db_executor, emergency_rollout_beta, request.model_dump(), manifest)
    except BetaCacheUnavailable:
        raise HTTPException(status_code=503, detail="Beta cache unavailable. Retry the same request.") from None
    except BetaCandidateAdmissionError:
        logger.info("beta_breakglass operation=rollout result=evidence_rejected")
        raise HTTPException(status_code=422, detail="Emergency Beta candidate rejected") from None
    except ValueError as exc:
        logger.info("beta_breakglass operation=%s result=conflict", request.operation)
        raise HTTPException(status_code=409, detail=_sanitize_update_error(exc)) from None
    if request.operation == "rollback":
        release = {"pointer": receipt["pointer"], "manifest": receipt["manifest"]}
        if await run_blocking(db_executor, publish_beta_pointer_release, release) is None:
            raise HTTPException(
                status_code=503, detail="Beta pointer committed. Retry the same request to refresh the feed."
            )
    else:
        await run_blocking(db_executor, delete_generic_cache, live_cache_key("macos", "beta"))
    logger.warning(
        "beta_breakglass operation=%s request_id=%s actor=%s", request.operation, request.request_id, request.actor
    )
    return {
        "operation": request.operation,
        "release_id": receipt["pointer"]["release_id"],
        "generation": receipt["pointer"]["generation"],
    }


@router.post("/v2/desktop/beta/candidates/reserve")
async def reserve_beta_candidate_endpoint(
    request: BetaCandidatePromotionRequest,
    authorization: str | None = Header(default=None),
):
    """Fence an immutable candidate before GitHub makes it canonical."""
    if not _has_beta_promotion_authorization(authorization):
        raise HTTPException(status_code=401, detail="Unauthorized")
    try:
        control = await run_blocking(db_executor, reserve_beta_candidate, request.tag)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=_sanitize_update_error(exc)) from exc
    logger.info("beta_candidate_reservation tag=%s generation=%s", request.tag, control["control_generation"])
    return {"tag": control["latest_reserved_tag"], "generation": control["control_generation"]}


@router.put("/v2/desktop/beta/admission")
async def set_beta_admission(
    request: BetaAdmissionControlRequest,
    secret_key: str | None = Header(default=None),
):
    """Allow only ADMIN_KEY operators to pause or resume the Beta fence."""
    _verify_admin_key(secret_key)
    try:
        control = await run_blocking(db_executor, set_beta_admission_enabled, request.promotion_enabled)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=_sanitize_update_error(exc)) from exc
    # The established admin-key surface has no principal header. Record only its
    # bounded actor class, never the supplied credential.
    logger.info(
        "beta_admission_control actor=admin_key promotion_enabled=%s generation=%s",
        control["promotion_enabled"],
        control["control_generation"],
    )
    return {"promotion_enabled": control["promotion_enabled"], "generation": control["control_generation"]}


@router.get("/v2/desktop/releases/{release_id}")
async def get_desktop_release_manifest(release_id: str, secret_key: str = Header(...)):
    """Return the retained manifest used for a pointer transition, not GitHub metadata."""
    _verify_admin_key(secret_key)
    manifest = await run_blocking(db_executor, get_release_manifest, release_id)
    if manifest is None:
        raise HTTPException(status_code=404, detail='desktop release manifest not found')
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {"success": True, "manifest": manifest, "manifest_sha256": hashlib.sha256(canonical).hexdigest()}


@router.post("/v2/desktop/channels/promote")
async def promote_desktop_channel(request: DesktopChannelPromotionRequest, secret_key: str = Header(...)):
    """Atomically advance or repoint one explicit qualified channel pointer."""
    _verify_admin_key(secret_key)
    if request.channel != "stable":
        # This generic ADMIN_KEY route is deliberately unable to reach Beta's
        # database transaction or cache. Beta has one admission-only path.
        raise HTTPException(status_code=409, detail="generic channel promotion is stable-only")
    try:
        pointer = await run_blocking(
            db_executor,
            promote_channel,
            request.platform,
            request.channel,
            request.release_id,
            expected_generation=request.expected_generation,
            expected_current_release_id=request.expected_current_release_id,
            operation=request.operation,
            serving_backends=(
                None if request.serving_backends is None else request.serving_backends.model_dump(mode="json")
            ),
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=_sanitize_update_error(exc)) from exc
    await run_blocking(
        db_executor,
        delete_generic_cache,
        live_cache_key(request.platform, request.channel),
    )
    return {"success": True, "pointer": pointer}
