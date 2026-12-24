"""Lifecycle for submitted store versions. It never adds to ``hidden_versions``.

Store reviewers must see the same subscription screens as customers, so a
submission is only recorded with a deadline. The app-review reader deliberately
remains unaware of that metadata: only ``hidden_versions`` is part of its serving
contract. Live or expired records remove a matching hide that is already listed,
while unmatched legacy hides remain untouched.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import google.auth
from google.oauth2.service_account import Credentials
import jwt
import requests
from google.auth.transport.requests import AuthorizedSession
from google.cloud import firestore

from database._client import get_firestore_client, run_transactional
from database.announcements import compare_versions
from database.cache import get_memory_cache
from utils.metrics import (
    OMI_APP_REVIEW_CONFIG_ALERT_TOTAL,
    OMI_APP_REVIEW_CONFIG_LAST_ALERT_TIMESTAMP,
    OMI_APP_REVIEW_CONFIG_LAST_SWEEP_TIMESTAMP,
    OMI_APP_REVIEW_CONFIG_SWEEP_TOTAL,
)
from utils.observability.reasons import (
    AppReviewConfigOutcome,
    AppReviewConfigReason,
    FallbackReason,
    ReasonFamily,
    reason_label,
)
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

PROJECT_ID = 'based-hardware'
APPLE_APP_ID = '6502156163'
ANDROID_PACKAGE = 'com.friend.ios'
APPLE_API = 'https://api.appstoreconnect.apple.com/v1'
PLAY_API = 'https://androidpublisher.googleapis.com/androidpublisher/v3/applications'
APPLE_REVIEW_STATES = frozenset({'WAITING_FOR_REVIEW', 'IN_REVIEW'})
APPLE_CLEAR_STATES = frozenset({'PENDING_DEVELOPER_RELEASE', 'READY_FOR_SALE', 'REJECTED'})
DEFAULT_TTL = timedelta(days=14)
SECRET_NAMES = {
    'submission': 'APP_REVIEW_CONFIG_SUBMISSION_TOKEN',
    'apple': 'APP_REVIEW_ASC_API_KEY_JSON',
    'play': 'APP_REVIEW_PLAY_SERVICE_ACCOUNT_JSON',
}
PLATFORMS = ('ios', 'android')
_CACHE_KEY_PREFIX = 'app_review_config:'
_VISIBLE_VERSION_PATTERN = re.compile(r"^(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)(?:\+[0-9]+)?$")
_PLAY_RELEASE_NAME_VERSION_PATTERN = re.compile(
    r"^\s*v?((?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*))(?=$|[\s(\[+])"
)
SUBMISSION_SECRET_CACHE_TTL_SECONDS = 60
_submission_secret_cache_lock = threading.Lock()
_submission_secret_cache: tuple[str | None, float] | None = None


class StoreCredentialsUnavailable(RuntimeError):
    """A configured read-only store credential could not be loaded."""


class SubmissionConfigConflict(RuntimeError):
    """The submission receipt could not be associated with an active lease."""


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    except ValueError:
        return None


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


def is_recent_submission_timestamp(value: datetime, *, now: datetime | None = None) -> bool:
    if value.tzinfo is None or value.utcoffset() is None:
        return False
    age = (now or _now_utc()) - value.astimezone(timezone.utc)
    return timedelta(minutes=-5) <= age <= timedelta(minutes=15)


def _entries(config: dict[str, Any]) -> list[dict[str, Any]]:
    raw = config.get('review_submission_entries')
    return [dict(row) for row in raw if isinstance(row, dict)] if isinstance(raw, list) else []


def _hidden(config: dict[str, Any]) -> list[Any]:
    raw = config.get('hidden_versions')
    return list(raw) if isinstance(raw, list) else []


def _same_visible_version(candidate: object, version: str) -> bool:
    """Match hidden versions exactly as the serving reader matches builds."""
    if not isinstance(candidate, str):
        return False
    candidate = candidate.strip()
    version = version.strip()
    if candidate == version:
        return True
    if not _VISIBLE_VERSION_PATTERN.fullmatch(candidate) or not _VISIBLE_VERSION_PATTERN.fullmatch(version):
        return False
    return compare_versions(candidate, version) == 0


def _remove_review_hidden(hidden: list[Any], entry: dict[str, Any]) -> bool:
    version = entry.get('version')
    if not isinstance(version, str):
        return False
    before = len(hidden)
    hidden[:] = [item for item in hidden if not _same_visible_version(item, version)]
    return len(hidden) != before


def _new_record(platform: str, version: str, version_code: str | None, now: datetime, source: str) -> dict[str, Any]:
    row = {
        'platform': platform,
        'version': version,
        'submitted_at': _iso(now),
        'expires_at': _iso(now + DEFAULT_TTL),
        'state': 'active',
        'source': source,
    }
    return row if version_code is None else {**row, 'version_code': version_code}


def _track_listed_hide(
    hidden: list[Any],
    entries: list[dict[str, Any]],
    platform: str,
    version: str,
    version_code: str | None,
    now: datetime,
) -> None:
    """Give a hide that is already listed a deadline when its receipt is missing. Never adds a hide."""
    if not any(_same_visible_version(item, version) for item in hidden):
        return
    for entry in entries:
        if entry.get('platform') != platform or entry.get('state') not in ('active', 'expired'):
            continue
        if platform == 'ios' and entry.get('version') == version:
            return
        if (
            platform == 'android'
            and entry.get('version_code') == version_code
            and _same_visible_version(entry.get('version'), version)
        ):
            return
    entries.append(_new_record(platform, version, version_code, now, 'reconciliation'))


def record_submission_config(
    config: dict[str, Any],
    *,
    platform: str,
    version: str,
    version_code: str | None,
    now: datetime,
) -> dict[str, Any]:
    """Record or refresh one submission while preserving all other fields."""
    entries = _entries(config)
    previous = next(
        (
            entry
            for entry in reversed(entries)
            if entry.get('platform') == platform
            and entry.get('version') == version
            and entry.get('state') == 'active'
            and (platform != 'android' or entry.get('version_code') == version_code)
        ),
        None,
    )
    if previous is not None:
        previous_deadline = _parse_time(previous.get('expires_at'))
        if previous_deadline is None or previous_deadline <= now:
            # A fresh, authenticated receipt can race the expiry sweep. Do not
            # adopt an already-dead lease: the next sweep would tombstone it.
            previous = None
    entries = [
        entry for entry in entries if not (entry.get('platform') == platform and entry.get('version') == version)
    ]
    row: dict[str, Any] = (
        dict(previous) if previous is not None else _new_record(platform, version, version_code, now, 'submission')
    )
    # Replayed receipts for an active lease must not extend its deadline.
    if version_code is not None:
        row['version_code'] = version_code
    entries.append(row)
    result = dict(config)
    result['review_submission_entries'] = entries
    return result


def expire_config_entries(config: dict[str, Any], *, now: datetime) -> tuple[dict[str, Any], int]:
    """Expire active TTLs and remove their hides; keep the expired records."""
    hidden = _hidden(config)
    entries = _entries(config)
    expired = 0
    for entry in entries:
        if entry.get('state') != 'active':
            continue
        deadline = _parse_time(entry.get('expires_at'))
        if deadline is not None and deadline > now:
            continue
        # An unexpired record of the same version, such as a replacement build, still covers the hide.
        version = entry.get('version')
        if not isinstance(version, str) or not any(
            other is not entry
            and other.get('platform') == entry.get('platform')
            and other.get('state') == 'active'
            and (_parse_time(other.get('expires_at')) or now) > now
            and _same_visible_version(other.get('version'), version)
            for other in entries
        ):
            _remove_review_hidden(hidden, entry)
        entry['state'] = 'expired'
        expired += 1
    if not expired:
        return config, 0
    result = dict(config)
    result['hidden_versions'] = hidden
    result['review_submission_entries'] = entries
    return result, expired


def reconcile_ios_config(
    config: dict[str, Any], *, version_states: dict[str, str], now: datetime
) -> tuple[dict[str, Any], int]:
    """Clear hides of versions that left review and track listed ones. Returns config, clears."""
    hidden = _hidden(config)
    entries = _entries(config)
    clears = 0

    for version, state in version_states.items():
        if state in APPLE_REVIEW_STATES:
            _track_listed_hide(hidden, entries, 'ios', version, None, now)
        if state not in APPLE_CLEAR_STATES:
            continue
        before_hidden = len(hidden)
        hidden = [item for item in hidden if not _same_visible_version(item, version)]
        entries = [
            entry for entry in entries if not (entry.get('platform') == 'ios' and entry.get('version') == version)
        ]
        if len(hidden) != before_hidden:
            clears += 1

    if hidden == _hidden(config) and entries == _entries(config):
        return config, clears
    result = dict(config)
    result['hidden_versions'] = hidden
    result['review_submission_entries'] = entries
    return result, clears


def reconcile_android_config(
    config: dict[str, Any],
    *,
    production_codes: set[str],
    pending_versions_by_code: dict[str, str] | None = None,
    now: datetime | None = None,
) -> tuple[dict[str, Any], int]:
    """Clear hides once production is completed and track listed ones. Returns config, clears."""
    hidden = _hidden(config)
    entries = _entries(config)
    clears = 0
    pending_versions_by_code = pending_versions_by_code or {}
    for code, version in pending_versions_by_code.items():
        _track_listed_hide(hidden, entries, 'android', version, code, now or _now_utc())

    kept: list[dict[str, Any]] = []
    for entry in entries:
        code = entry.get('version_code')
        if entry.get('platform') == 'android' and isinstance(code, str) and code in production_codes:
            version = entry.get('version')
            was_hidden = isinstance(version, str) and any(_same_visible_version(item, version) for item in hidden)
            other_pending = isinstance(version, str) and any(
                other_code != code
                and _same_visible_version(other_version, version)
                and any(
                    entry.get('platform') == 'android'
                    and entry.get('version_code') == other_code
                    and entry.get('state') == 'active'
                    for entry in entries
                )
                for other_code, other_version in pending_versions_by_code.items()
            )
            if isinstance(version, str) and not other_pending:
                hidden[:] = [item for item in hidden if not _same_visible_version(item, version)]
            if was_hidden and isinstance(version, str) and not other_pending:
                clears += 1
            continue
        kept.append(entry)

    if hidden != _hidden(config) or kept != _entries(config):
        result = dict(config)
        result['hidden_versions'] = hidden
        result['review_submission_entries'] = kept
        return result, clears
    return config, 0


def report_lifecycle_alert(platform: str, reason: str, message: str) -> None:
    OMI_APP_REVIEW_CONFIG_ALERT_TOTAL.labels(
        platform=platform,
        reason=reason_label(ReasonFamily.APP_REVIEW_CONFIG, reason, AppReviewConfigReason),
    ).inc()
    OMI_APP_REVIEW_CONFIG_LAST_ALERT_TIMESTAMP.labels(
        platform=platform,
        reason=reason_label(ReasonFamily.APP_REVIEW_CONFIG, reason, AppReviewConfigReason),
    ).set(time.time())
    logger.error('app_review_config alert platform=%s reason=%s %s', platform, reason, message)


def _firestore_config(platform: str) -> dict[str, Any]:
    snapshot = get_firestore_client().collection('app_review_config').document(platform).get()
    if not getattr(snapshot, 'exists', False):
        return {}
    raw = snapshot.to_dict()
    return raw if isinstance(raw, dict) else {}


def _update_config(platform: str, transform: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    client = get_firestore_client()
    reference = client.collection('app_review_config').document(platform)

    @firestore.transactional
    def update(transaction: Any) -> dict[str, Any]:
        snapshot = reference.get(transaction=transaction)
        current = snapshot.to_dict() if getattr(snapshot, 'exists', False) else {}
        current = current if isinstance(current, dict) else {}
        updated = transform(current)
        if updated != current:
            transaction.set(reference, updated, merge=True)
        return updated

    updated = run_transactional(client, update, transient=True)
    get_memory_cache().delete(f"{_CACHE_KEY_PREFIX}{platform}")
    return updated


def load_secret(secret_name: str) -> str:
    """Read a Secret Manager value through the runtime identity; never log payloads."""
    try:
        credentials, _ = google.auth.default(scopes=['https://www.googleapis.com/auth/cloud-platform'])
        session = AuthorizedSession(credentials)
        url = (
            f"https://secretmanager.googleapis.com/v1/projects/{PROJECT_ID}/secrets/"
            f"{secret_name}/versions/latest:access"
        )
        response = session.get(url, timeout=10)
        if response.status_code == 404:
            raise StoreCredentialsUnavailable(f"secret {secret_name} is not configured")
        response.raise_for_status()
        payload = response.json().get('payload', {}).get('data')
        if not isinstance(payload, str):
            raise StoreCredentialsUnavailable(f"secret {secret_name} has no payload")
        value = base64.b64decode(payload, validate=True).decode('utf-8').strip()
        if not value:
            raise StoreCredentialsUnavailable(f"secret {secret_name} is empty")
        return value
    except StoreCredentialsUnavailable:
        raise
    except Exception as exc:
        raise StoreCredentialsUnavailable(f"secret {secret_name} could not be read") from exc


def load_submission_token() -> str:
    """Cache the Codemagic token briefly to bound unauthenticated Secret Manager reads."""
    global _submission_secret_cache
    with _submission_secret_cache_lock:
        now = time.monotonic()
        if _submission_secret_cache is not None and _submission_secret_cache[1] > now:
            value = _submission_secret_cache[0]
            if value is None:
                raise StoreCredentialsUnavailable("submission token is unavailable")
            return value
        try:
            value = load_secret(SECRET_NAMES["submission"])
        except StoreCredentialsUnavailable:
            _submission_secret_cache = (None, now + SUBMISSION_SECRET_CACHE_TTL_SECONDS)
            raise
        _submission_secret_cache = (value, now + SUBMISSION_SECRET_CACHE_TTL_SECONDS)
        return value


def _apple_versions() -> dict[str, str]:
    try:
        raw = json.loads(load_secret(SECRET_NAMES['apple']))
        issuer = raw['issuer_id']
        key_id = raw['key_id']
        private_key = raw['private_key']
        now = int(time.time())
        bearer = jwt.encode(
            {'iss': issuer, 'iat': now, 'exp': now + 900, 'aud': 'appstoreconnect-v1'},
            private_key,
            algorithm='ES256',
            headers={'kid': key_id, 'typ': 'JWT'},
        )
        headers = {'Authorization': f"Bearer {bearer}", 'Accept': 'application/json'}
        url = f"{APPLE_API}/apps/{APPLE_APP_ID}/appStoreVersions"
        params = {
            'filter[platform]': 'IOS',
            'limit': '200',
            'fields[appStoreVersions]': 'versionString,appStoreState',
        }
        states: dict[str, str] = {}
        while url:
            if not url.startswith(f"{APPLE_API}/"):
                raise ValueError('ASC pagination URL escaped the API origin')
            response = requests.get(url, headers=headers, params=params, timeout=15)
            response.raise_for_status()
            data = response.json()
            rows = data.get('data', [])
            if not isinstance(rows, list):
                raise ValueError('ASC versions response is invalid')
            for row in rows:
                attributes = row.get('attributes', {}) if isinstance(row, dict) else {}
                version = attributes.get('versionString') if isinstance(attributes, dict) else None
                state = attributes.get('appStoreState') if isinstance(attributes, dict) else None
                if isinstance(version, str) and isinstance(state, str):
                    states[version] = state
            links = data.get('links', {})
            next_url = links.get('next') if isinstance(links, dict) else None
            url = next_url if isinstance(next_url, str) else ''
            params = None
        return states
    except StoreCredentialsUnavailable:
        raise
    except Exception as exc:
        raise RuntimeError('App Store Connect state read failed') from exc


def _play_release_version(name: object) -> str | None:
    if not isinstance(name, str):
        return None
    match = _PLAY_RELEASE_NAME_VERSION_PATTERN.match(name)
    return match.group(1) if match else None


def _play_production_state() -> tuple[set[str], dict[str, str]]:
    edit_id: str | None = None
    session: Any = None
    try:
        raw = json.loads(load_secret(SECRET_NAMES['play']))
        credentials = Credentials.from_service_account_info(
            raw, scopes=['https://www.googleapis.com/auth/androidpublisher']
        )
        session = AuthorizedSession(credentials)
        app_url = f"{PLAY_API}/{ANDROID_PACKAGE}/edits"
        created = None
        for attempt in range(5):
            created = session.post(app_url, json={}, timeout=15)
            if created.status_code != 409 or attempt == 4:
                break
            # Play allows one open edit per app. Exponential backoff absorbs
            # short collisions with the train, rollout watcher, or brake while
            # remaining well inside the scheduler's 300-second attempt limit.
            time.sleep(2**attempt)
        if created is None:
            raise RuntimeError("Play edit creation returned no response")
        created.raise_for_status()
        edit = created.json()
        edit_id = edit.get('id') if isinstance(edit, dict) else None
        if not isinstance(edit_id, str) or not edit_id:
            raise ValueError('Play edit response is invalid')
        track_url = f"{app_url}/{edit_id}/tracks/production"
        response = session.get(track_url, timeout=15)
        response.raise_for_status()
        track = response.json()
        releases = track.get('releases', []) if isinstance(track, dict) else []
        if not isinstance(releases, list):
            raise ValueError('Play production track response is invalid')
        completed_codes: set[str] = set()
        pending_versions_by_code: dict[str, str] = {}
        for release in releases:
            if not isinstance(release, dict):
                continue
            raw_codes = release.get('versionCodes', [])
            if not isinstance(raw_codes, list):
                continue
            codes = {str(code) for code in raw_codes}
            if release.get('status') == 'completed':
                completed_codes.update(codes)
            elif isinstance(release.get('status'), str):
                version = _play_release_version(release.get('name'))
                if version is not None:
                    pending_versions_by_code.update({code: version for code in codes})
        return completed_codes, pending_versions_by_code
    except StoreCredentialsUnavailable:
        raise
    except Exception as exc:
        raise RuntimeError('Google Play production state read failed') from exc
    finally:
        if edit_id is not None and session is not None:
            try:
                response = session.delete(f"{PLAY_API}/{ANDROID_PACKAGE}/edits/{edit_id}", timeout=15)
                response.raise_for_status()
            except Exception as exc:
                # A failed uncommitted-edit cleanup makes this polling tick
                # unhealthy; do not silently claim a successful read.
                logger.error('app_review_config Play temporary edit cleanup failed')
                raise RuntimeError('Google Play temporary edit cleanup failed') from exc


def submit_review_version(platform: str, version: str, version_code: str | None) -> dict[str, Any]:
    now = _now_utc()
    updated = _update_config(
        platform,
        lambda config: record_submission_config(
            config,
            platform=platform,
            version=version,
            version_code=version_code,
            now=now,
        ),
    )
    active = next(
        (
            row
            for row in reversed(_entries(updated))
            if row.get('platform') == platform and row.get('version') == version and row.get('state') == 'active'
        ),
        None,
    )
    deadline = active.get("expires_at") if active is not None else None
    if not isinstance(deadline, str):
        raise SubmissionConfigConflict("submission lease was not retained")
    return {'accepted': True, 'expires_at': deadline}


def run_app_review_config_sweep(*, now: datetime | None = None) -> dict[str, int]:
    """Run TTL first, then reconcile each platform independently and fail open."""
    current = now or _now_utc()
    summary = {'expired': 0, 'cleared': 0, 'store_errors': 0}

    for platform in PLATFORMS:
        before = _firestore_config(platform)
        _, newly_expired = expire_config_entries(before, now=current)
        _update_config(platform, lambda config: expire_config_entries(config, now=current)[0])
        summary['expired'] += newly_expired

    for platform in PLATFORMS:
        try:
            if platform == 'ios':
                states = _apple_versions()
                before = _firestore_config(platform)
                _, clears = reconcile_ios_config(before, version_states=states, now=current)
                _update_config(
                    platform,
                    lambda config: reconcile_ios_config(config, version_states=states, now=current)[0],
                )
            else:
                codes, pending_versions = _play_production_state()
                before = _firestore_config(platform)
                updated, clears = reconcile_android_config(
                    before,
                    production_codes=codes,
                    pending_versions_by_code=pending_versions,
                    now=current,
                )
                if updated != before:
                    _update_config(
                        platform,
                        lambda config: reconcile_android_config(
                            config,
                            production_codes=codes,
                            pending_versions_by_code=pending_versions,
                            now=current,
                        )[0],
                    )
            summary['cleared'] += clears
            if clears:
                report_lifecycle_alert(platform, 'live_hide_cleared', f"count={clears}")
        except StoreCredentialsUnavailable:
            summary['store_errors'] += 1
            report_lifecycle_alert(
                platform,
                'credentials_unavailable',
                'using TTL-only cleanup for this platform',
            )
            record_fallback(
                component='app_review_config',
                from_mode='store_api',
                to_mode='ttl_only',
                reason=FallbackReason.STORE_CREDENTIALS_UNAVAILABLE,
                outcome='degraded',
            )
            logger.warning(
                'app_review_config store credentials unavailable platform=%s; TTL continues',
                platform,
            )
        except Exception:
            summary['store_errors'] += 1
            report_lifecycle_alert(platform, 'store_api_error', 'using TTL-only cleanup for this platform')
            record_fallback(
                component='app_review_config',
                from_mode='store_api',
                to_mode='ttl_only',
                reason=FallbackReason.STORE_API_ERROR,
                outcome='degraded',
            )
            logger.exception(
                'app_review_config store read failed platform=%s; TTL continues',
                platform,
            )

    OMI_APP_REVIEW_CONFIG_LAST_SWEEP_TIMESTAMP.set(time.time())
    outcome = (
        AppReviewConfigOutcome.OK
        if summary['store_errors'] == 0
        else (
            AppReviewConfigOutcome.ERROR
            if summary["store_errors"] == len(PLATFORMS)
            else AppReviewConfigOutcome.PARTIAL
        )
    )
    OMI_APP_REVIEW_CONFIG_SWEEP_TOTAL.labels(
        outcome=reason_label(ReasonFamily.APP_REVIEW_CONFIG, outcome, AppReviewConfigOutcome)
    ).inc()
    return summary
