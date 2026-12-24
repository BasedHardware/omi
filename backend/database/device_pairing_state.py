"""Per-device and earliest-account pendant pairing state persisted on ``users/{uid}``."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from google.cloud.firestore_v1 import transactional

from database._client import get_firestore_client, run_transactional
from models.pre_pairing_quarantine import hash_device_key, utc_datetime

_MAX_PAIRED_PENDANTS = 50
_FIRST_USE_SAMPLE = 20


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


def _first_omi_use(user_ref: Any, now_utc: datetime) -> datetime | None:
    """When an account that is only now asking about a pendant can first have used an Omi.

    Its earliest dated Omi conversation, else now. None when the oldest rows cannot tell.
    """
    query = user_ref.collection('conversations').select(['capture_time_trust', 'source', 'created_at', 'started_at'])
    rows = [doc.to_dict() or {} for doc in query.order_by('created_at').limit(_FIRST_USE_SAMPLE).stream()]
    used = [
        at
        for row in rows
        if row.get('capture_time_trust') != 'untrusted' and row.get('source') in (None, 'omi', 'friend')
        for at in (utc_datetime(row.get('created_at')), utc_datetime(row.get('started_at')))
        if at is not None
    ]
    if used:
        return min(now_utc, *used)
    return now_utc if len(rows) < _FIRST_USE_SAMPLE else None


def read_first_omi_use(uid: str, *, firestore_client: Any = None) -> datetime | None:
    """The earliest moment recorded for the account's first Omi connection, if one was."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    snap = client.collection('users').document(uid).get()
    raw = snap.to_dict() if getattr(snap, 'exists', False) else None
    user_data = raw if isinstance(raw, Mapping) else {}
    seen = [utc_datetime(user_data.get(field)) for field in ('first_pairing_seen_at', 'first_omi_use_at')]
    return min((at for at in seen if at is not None), default=None)


def _stamp_first(client: Any, user_ref: Any, field: str, at: datetime) -> datetime:
    @transactional
    def _stamp(transaction):
        snap = user_ref.get(transaction=transaction)
        exists = bool(getattr(snap, 'exists', False))
        raw = snap.to_dict() if exists else None
        user_data = raw if isinstance(raw, Mapping) else {}
        existing = utc_datetime(user_data.get(field))
        if existing is not None:
            return existing
        updates = {field: at}
        if exists:
            transaction.update(user_ref, updates)
        else:
            transaction.set(user_ref, updates, merge=True)
        return at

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
            if utc_datetime(user_data.get('first_omi_use_at')) is None:
                first_use = _first_omi_use(user_ref, utc_datetime(now) or datetime.now(timezone.utc))
                if first_use is not None:
                    _stamp_first(client, user_ref, 'first_omi_use_at', first_use)
        else:
            now_utc = utc_datetime(now) or datetime.now(timezone.utc)
            persisted_seen = _stamp_first(client, user_ref, 'first_pairing_seen_at', now_utc)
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
