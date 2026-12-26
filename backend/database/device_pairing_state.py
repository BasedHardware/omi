"""Per-device and earliest-account pendant pairing state persisted on ``users/{uid}``."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
import logging
from typing import Any

from google.cloud.firestore_v1 import transactional

from database._client import get_firestore_client, run_transactional
from database.firestore_retry import FIRESTORE_NO_RETRY
from database.notifications import OMI_DEVICE_SOURCES
from models.pre_pairing_quarantine import FIRST_USE_FIELD, hash_device_key, is_pre_pairing_quarantined, utc_datetime
from models.recorded_span import RecordedClock

logger = logging.getLogger(__name__)

_MAX_PAIRED_PENDANTS = 50
_FIRST_USE_ROWS = 300
_FIRST_USE_TIMEOUT_SECONDS = 3.0
_PENDANT_SOURCES = (*OMI_DEVICE_SOURCES, 'sdcard')
_GUESSED_CLOCKS = (RecordedClock.estimated_device.value, RecordedClock.imported.value)


def _iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    normalized = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    return normalized.isoformat()


def _extract_pairing_state(
    user_data: Mapping[str, Any], device_hash: str
) -> tuple[bool, datetime | None, datetime | None, datetime | None]:
    pendants = user_data.get('paired_pendants')
    device_first_paired_at: datetime | None = None
    earliest_candidates: list[datetime] = []
    top_level = utc_datetime(user_data.get('first_device_paired_at'))
    if top_level is not None:
        earliest_candidates.append(top_level)
    if isinstance(pendants, Mapping):
        entry = pendants.get(device_hash)
        if isinstance(entry, Mapping):
            device_first_paired_at = utc_datetime(entry.get('first_paired_at'))
        for pendant_entry in pendants.values():
            if isinstance(pendant_entry, Mapping):
                paired_at = utc_datetime(pendant_entry.get('first_paired_at'))
                if paired_at is not None:
                    earliest_candidates.append(paired_at)
    earliest = min(earliest_candidates) if earliest_candidates else None
    account_created = utc_datetime(user_data.get('created_at'))
    return device_first_paired_at is not None, device_first_paired_at, earliest, account_created


def _resolve_account_created_at(uid: str, doc_created_at: datetime | None) -> datetime | None:
    if doc_created_at is not None:
        return doc_created_at
    from database import sync_capture_clock

    try:
        auth_ts = sync_capture_clock.account_created_at(uid)
    except Exception:
        return None
    return utc_datetime(auth_ts)


def _bound_paired_pendants(pendants: dict[str, dict[str, Any]], keep_hash: str) -> dict[str, dict[str, Any]]:
    if len(pendants) <= _MAX_PAIRED_PENDANTS:
        return pendants
    others = [(key, entry) for key, entry in pendants.items() if key != keep_hash]
    others.sort(
        key=lambda item: (
            utc_datetime(item[1].get('last_seen_at'))
            or utc_datetime(item[1].get('first_paired_at'))
            or datetime.min.replace(tzinfo=timezone.utc)
        ),
        reverse=True,
    )
    return {keep_hash: pendants[keep_hash], **dict(others[: _MAX_PAIRED_PENDANTS - 1])}


def _has_prior_non_untrusted_conversation(user_ref: Any) -> bool:
    docs = user_ref.collection('conversations').select(['capture_time_trust']).limit(5).stream()
    for doc in docs:
        data = doc.to_dict() if callable(getattr(doc, 'to_dict', None)) else None
        if isinstance(data, Mapping) and data.get('capture_time_trust') != 'untrusted':
            return True
    return False


def first_trusted_omi_use(user_ref: Any, before: datetime) -> datetime | None:
    """When the account's oldest Omi recording with a trusted clock started, among those older than ``before``."""
    docs = (
        user_ref.collection('conversations')
        .order_by('created_at')
        .select(
            [
                'source',
                'started_at',
                'created_at',
                'capture_time_trust',
                'clock',
                'pre_pairing_quarantined',
                'home_hidden_reason',
            ]
        )
        .limit(_FIRST_USE_ROWS)
        .stream(timeout=_FIRST_USE_TIMEOUT_SECONDS, retry=FIRESTORE_NO_RETRY)
    )
    starts: list[datetime] = []
    for doc in docs:
        row = doc.to_dict() or {}
        if (
            row.get('source') not in _PENDANT_SOURCES
            or row.get('capture_time_trust') == 'untrusted'
            or row.get('clock') in _GUESSED_CLOCKS
            or is_pre_pairing_quarantined(row)
        ):
            continue
        started = utc_datetime(row.get('started_at')) or utc_datetime(row.get('created_at'))
        if started is not None and started < before:
            starts.append(started)
    return min(starts) if starts else None


def _first_use_before_first_pairing(user_ref: Any, device_hash: str, now_utc: datetime) -> datetime | None:
    """Look only while no pairing date is stored. A failed look keeps the pairing date as the only date."""
    try:
        snap = user_ref.get(
            field_paths=['first_device_paired_at', 'paired_pendants'],
            timeout=_FIRST_USE_TIMEOUT_SECONDS,
            retry=FIRESTORE_NO_RETRY,
        )
        _, _, earliest, _ = _extract_pairing_state(snap.to_dict() or {}, device_hash)
        return first_trusted_omi_use(user_ref, now_utc) if earliest is None else None
    except Exception as error:
        logger.warning('event=first_pairing_first_use outcome=failed error=%s', type(error).__name__)
        return None


def _stamp_first_pairing_seen(client: Any, user_ref: Any, now_utc: datetime) -> datetime:
    @transactional
    def _stamp(transaction):
        snap = user_ref.get(transaction=transaction)
        exists = bool(getattr(snap, 'exists', False))
        raw = snap.to_dict() if exists else None
        user_data = raw if isinstance(raw, Mapping) else {}
        existing_seen = utc_datetime(user_data.get('first_pairing_seen_at'))
        if existing_seen is not None:
            return existing_seen
        updates = {'first_pairing_seen_at': now_utc}
        if exists:
            transaction.update(user_ref, updates)
        else:
            transaction.set(user_ref, updates, merge=True)
        return now_utc

    return run_transactional(client, _stamp, transient=True)


def get_or_update_device_pairing_state(
    uid: str,
    device_key: str,
    *,
    firmware_version: str | None = None,
    mark_paired: bool = False,
    now: datetime | None = None,
    firestore_client: Any = None,
) -> dict[str, Any]:
    """Read or idempotently record per-device and earliest-account pendant pairing state on ``users/{uid}``."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user_ref = client.collection('users').document(uid)
    device_hash = hash_device_key(device_key)

    if not mark_paired:
        snap = user_ref.get()
        raw = snap.to_dict() if getattr(snap, 'exists', False) else None
        user_data = raw if isinstance(raw, Mapping) else {}
        previously_paired, device_first, earliest, doc_created_at = _extract_pairing_state(user_data, device_hash)
        account_created = _resolve_account_created_at(uid, doc_created_at)
        existing_seen = utc_datetime(user_data.get('first_pairing_seen_at'))

        if previously_paired or earliest is not None:
            is_first_time_buyer = False
            first_pairing_seen_at = _iso_utc(existing_seen)
        elif existing_seen is not None:
            is_first_time_buyer = True
            first_pairing_seen_at = _iso_utc(existing_seen)
        elif _has_prior_non_untrusted_conversation(user_ref):
            is_first_time_buyer = False
            first_pairing_seen_at = None
        else:
            now_utc = utc_datetime(now) or datetime.now(timezone.utc)
            persisted_seen = _stamp_first_pairing_seen(client, user_ref, now_utc)
            is_first_time_buyer = True
            first_pairing_seen_at = _iso_utc(persisted_seen)

        return {
            'previously_paired': previously_paired,
            'first_paired_at': _iso_utc(device_first),
            'first_device_paired_at': _iso_utc(earliest),
            'account_created_at': _iso_utc(account_created),
            'is_first_time_buyer': is_first_time_buyer,
            'first_pairing_seen_at': first_pairing_seen_at,
        }

    now_utc = utc_datetime(now) or datetime.now(timezone.utc)
    normalized_fw = firmware_version.strip() if isinstance(firmware_version, str) and firmware_version.strip() else None
    first_use = _first_use_before_first_pairing(user_ref, device_hash, now_utc)

    @transactional
    def _mark(transaction):
        snap = user_ref.get(transaction=transaction)
        exists = bool(getattr(snap, 'exists', False))
        raw = snap.to_dict() if exists else None
        user_data = dict(raw) if isinstance(raw, Mapping) else {}
        previously_paired, prior_device_first, prior_earliest, doc_created_at = _extract_pairing_state(
            user_data, device_hash
        )
        account_created = _resolve_account_created_at(uid, doc_created_at)
        existing_seen = utc_datetime(user_data.get('first_pairing_seen_at'))
        device_first = prior_device_first or now_utc
        earliest_first = min(prior_earliest, device_first) if prior_earliest is not None else device_first

        existing_pendants = user_data.get('paired_pendants')
        pendants: dict[str, dict[str, Any]] = (
            {str(k): dict(v) for k, v in existing_pendants.items() if isinstance(v, Mapping)}
            if isinstance(existing_pendants, Mapping)
            else {}
        )
        prior_entry = pendants.get(device_hash, {})
        resolved_fw = normalized_fw if normalized_fw is not None else prior_entry.get('firmware_version')
        entry: dict[str, Any] = {
            'first_paired_at': device_first,
            'last_seen_at': now_utc,
        }
        if resolved_fw is not None:
            entry['firmware_version'] = resolved_fw
        pendants[device_hash] = entry
        pendants = _bound_paired_pendants(pendants, device_hash)

        updates: dict[str, Any] = {'paired_pendants': pendants}
        if utc_datetime(user_data.get('first_device_paired_at')) != earliest_first:
            updates['first_device_paired_at'] = earliest_first
        if first_use is not None and prior_earliest is None:
            updates[FIRST_USE_FIELD] = first_use

        if exists:
            transaction.update(user_ref, updates)
        else:
            transaction.set(user_ref, updates, merge=True)

        return {
            'previously_paired': previously_paired,
            'first_paired_at': _iso_utc(device_first),
            'first_device_paired_at': _iso_utc(earliest_first),
            'account_created_at': _iso_utc(account_created),
            'is_first_time_buyer': False,
            'first_pairing_seen_at': _iso_utc(existing_seen),
        }

    return run_transactional(client, _mark, transient=True)
