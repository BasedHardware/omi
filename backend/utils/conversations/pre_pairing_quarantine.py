"""Pre-pairing untrusted audio quarantine anchor resolution and gating."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any

from database._client import get_firestore_client
from utils.other.list_budget import ListReadBudget, budgeted_document_get
from models.pre_pairing_quarantine import (
    DEVICE_KEY_HASH_LENGTH,
    OPENED_FIELD,
    QUARANTINE_EXPIRES_FIELD,
    QUARANTINE_FIELD,
    QUARANTINE_HOLD_FIELD,
    QUARANTINE_REASON,
    RETENTION_DAYS,
    SKEW_MARGIN,
    hash_device_key,
    is_opened,
    is_pre_pairing_quarantine_held,
    is_pre_pairing_quarantined,
    utc_datetime,
)

__all__ = [
    'AccountDateUnavailable',
    'DEVICE_KEY_HASH_LENGTH',
    'OPENED_FIELD',
    'QUARANTINE_EXPIRES_FIELD',
    'QUARANTINE_FIELD',
    'QUARANTINE_HOLD_FIELD',
    'QUARANTINE_REASON',
    'RETENTION_DAYS',
    'SKEW_MARGIN',
    'group_quarantined',
    'has_untrusted_recording',
    'hash_device_key',
    'is_opened',
    'is_pre_pairing_quarantine_held',
    'is_pre_pairing_quarantined',
    'resolve_pairing_anchor',
    'settle_quarantine',
    'should_quarantine_derived',
    'should_quarantine_untrusted_conversation',
    'stamp_quarantine',
    'utc_datetime',
]


class AccountDateUnavailable(TimeoutError):
    """The account service did not say when the account was created. That says nothing about the account."""


def _iter_recordings(
    recordings: Mapping[str, Mapping[str, Any]] | Iterable[Mapping[str, Any]],
) -> Iterable[Mapping[str, Any]]:
    if isinstance(recordings, Mapping):
        return recordings.values()
    return recordings


def has_untrusted_recording(
    recordings: Mapping[str, Mapping[str, Any]] | Iterable[Mapping[str, Any]] | None,
) -> bool:
    """Return True iff at least one recording has ``capture_time_trust == 'untrusted'``."""
    if not recordings:
        return False
    return any(rec.get('capture_time_trust') == 'untrusted' for rec in _iter_recordings(recordings))


def _candidate_device_keys(
    recordings: Mapping[str, Mapping[str, Any]] | Iterable[Mapping[str, Any]] | None,
    device_key: str | None,
) -> list[str]:
    keys: list[str] = []
    if isinstance(device_key, str) and device_key.strip():
        keys.append(device_key.strip())
    if not recordings:
        return keys
    for rec in _iter_recordings(recordings):
        if rec.get('capture_time_trust') != 'untrusted':
            continue
        for field in ('device_key', 'capture_device_key'):
            value = rec.get(field)
            if isinstance(value, str) and value.strip():
                keys.append(value.strip())
    return list(dict.fromkeys(keys))


def _device_paired_at(user_data: Mapping[str, Any], candidate_keys: Sequence[str]) -> datetime | None:
    pendants = user_data.get('paired_pendants')
    if not isinstance(pendants, Mapping):
        return None
    matches: list[datetime] = []
    for raw_key in candidate_keys:
        try:
            hashed = hash_device_key(raw_key)
        except ValueError:
            continue
        for lookup in (hashed, raw_key.lower(), raw_key):
            entry = pendants.get(lookup)
            if isinstance(entry, Mapping):
                paired_at = utc_datetime(entry.get('first_paired_at'))
                if paired_at is not None:
                    matches.append(paired_at)
    return min(matches) if matches else None


def earliest_pendant_paired_at(user_data: Mapping[str, Any]) -> datetime | None:
    """Return the earliest valid first_paired_at recorded on ``users/{uid}``."""
    candidates: list[datetime] = []
    top_level = utc_datetime(user_data.get('first_device_paired_at'))
    if top_level is not None:
        candidates.append(top_level)
    pendants = user_data.get('paired_pendants')
    if isinstance(pendants, Mapping):
        for entry in pendants.values():
            if isinstance(entry, Mapping):
                paired_at = utc_datetime(entry.get('first_paired_at'))
                if paired_at is not None:
                    candidates.append(paired_at)
    return min(candidates) if candidates else None


def pairing_anchor_from_snapshot(user_data, recordings, device_key) -> datetime | None:
    """Resolve from the current account snapshot without a second client or Auth lookup."""
    if isinstance(user_data, Mapping):
        candidates = _candidate_device_keys(recordings, device_key)
        if candidates:
            device_anchor = _device_paired_at(user_data, candidates)
            if device_anchor is not None:
                return device_anchor
        earliest_pair = earliest_pendant_paired_at(user_data)
        if earliest_pair is not None:
            return earliest_pair
        first_pairing_seen = utc_datetime(user_data.get('first_pairing_seen_at'))
        if first_pairing_seen is not None:
            return first_pairing_seen
        account_created = utc_datetime(user_data.get('created_at'))
        if account_created is not None:
            return account_created
    return None


def resolve_pairing_anchor(
    uid: str,
    *,
    recordings: Mapping[str, Mapping[str, Any]] | Iterable[Mapping[str, Any]] | None = None,
    device_key: str | None = None,
    firestore_client: Any = None,
    strict: bool = False,
    budget: ListReadBudget | None = None,
) -> datetime | None:
    """Resolve the owner's earliest safe capture anchor when untrusted recordings exist.

    Returns ``None`` with zero Firestore reads when ``recordings`` is provided and
    contains no ``capture_time_trust == 'untrusted'`` rows. ``strict`` raises a failed
    account lookup, but not one that found no account or no creation time.
    """
    if not uid:
        return None
    if recordings is not None and not has_untrusted_recording(recordings):
        return None

    client = firestore_client if firestore_client is not None else get_firestore_client()
    snapshot = budgeted_document_get(client.collection('users').document(uid), budget)
    user_data = snapshot.to_dict() if getattr(snapshot, 'exists', False) else None
    anchor = pairing_anchor_from_snapshot(user_data, recordings, device_key)
    if anchor is not None:
        return anchor

    from database import sync_capture_clock

    try:
        auth_ts = sync_capture_clock.account_created_at(uid)
    except Exception as exc:
        if strict and not isinstance(exc, (ValueError, sync_capture_clock.auth.UserNotFoundError)):
            raise AccountDateUnavailable from exc
        return None
    return utc_datetime(auth_ts)


def should_quarantine_derived(
    row: Mapping[str, Any],
    source_recordings: Sequence[Mapping[str, Any] | None],
    anchor: datetime | None,
) -> bool:
    """Return True iff a V3-derived row must enter pre-pairing quarantine."""
    if not row.get('v3_derived') or not source_recordings:
        return False
    if row.get('manual_end') or any(bool(rec and rec.get('manual_end')) for rec in source_recordings):
        return False
    if any(not rec or rec.get('capture_time_trust') != 'untrusted' for rec in source_recordings):
        return False
    if all(is_opened(rec) for rec in source_recordings):
        return False  # one source that Support did not open keeps the whole card under the rule
    anchor_utc = utc_datetime(anchor)
    if anchor_utc is None:
        return False
    started = utc_datetime(row.get('started_at'))
    finished = utc_datetime(row.get('finished_at'))
    bounds = [bound for bound in (started, finished) if bound is not None]
    if not bounds:
        return False
    return min(bounds) < anchor_utc - SKEW_MARGIN


def should_quarantine_untrusted_conversation(
    row: Mapping[str, Any] | None,
    anchor: datetime | None,
) -> bool:
    """Return True iff a non-V3 untrusted conversation falls before the pre-pairing anchor."""
    if not isinstance(row, Mapping) or row.get('v3_derived'):
        return False
    if row.get('capture_time_trust') != 'untrusted' or row.get('manual_end') or is_opened(row):
        return False
    anchor_utc = utc_datetime(anchor)
    if anchor_utc is None:
        return False
    started = utc_datetime(row.get('started_at'))
    finished = utc_datetime(row.get('finished_at'))
    bounds = [bound for bound in (started, finished) if bound is not None]
    if not bounds:
        return False
    return min(bounds) < anchor_utc - SKEW_MARGIN


def group_quarantined(
    group: Mapping[str, Any],
    recordings: Mapping[str, Mapping[str, Any]] | None,
    anchor: datetime | None,
) -> bool:
    """Return True when an outline stretch group would quarantine without invoking the outline LLM."""
    if anchor is None or not recordings:
        return False
    lines = group.get('lines') or ()
    sources = [recordings.get(line.get('conversation_id')) for line in lines]
    starts = [line.get('start') for line in lines if line.get('start') is not None]
    ends = [line.get('end') for line in lines if line.get('end') is not None]
    if not starts and not ends:
        return False
    candidate = {
        'v3_derived': True,
        'manual_end': bool(group.get('manual_end') or any(line.get('manual_end') for line in lines)),
        'started_at': min(starts) if starts else min(ends),
        'finished_at': max(ends) if ends else max(starts),
    }
    return should_quarantine_derived(candidate, sources, anchor)


def stamp_quarantine(
    row: dict[str, Any],
    *,
    now: datetime,
    existing: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Stamp all Legal pre-pairing quarantine + zero-effect terminal fields on ``row``."""
    held = is_pre_pairing_quarantine_held(existing) or is_pre_pairing_quarantine_held(row)
    row['home_hidden'] = True
    row['home_hidden_reason'] = QUARANTINE_REASON
    row[QUARANTINE_FIELD] = True
    row.pop(OPENED_FIELD, None)
    if held:
        row[QUARANTINE_HOLD_FIELD] = True
        row.pop(QUARANTINE_EXPIRES_FIELD, None)
    else:
        prior_expires = utc_datetime((existing or {}).get(QUARANTINE_EXPIRES_FIELD))
        now_utc = utc_datetime(now) or now
        expires_at = (
            prior_expires
            if (existing and is_pre_pairing_quarantined(existing) and prior_expires is not None)
            else now_utc + timedelta(days=RETENTION_DAYS)
        )
        row[QUARANTINE_EXPIRES_FIELD] = expires_at
    row['terminal_no_derived_effects'] = True
    row['status'] = 'completed'
    row['tile_state'] = 'done'
    row['v3_process_pending'] = False
    row['v3_unlocked'] = False
    return row


def settle_quarantine(
    row: dict[str, Any],
    sources: Sequence[Mapping[str, Any]],
    anchor: datetime | None,
    *,
    untrusted: bool,
    existing: Mapping[str, Any] | None,
    manual_end: Any,
    visibility: tuple[Any, Any],
    now: datetime,
) -> None:
    """Mark a rebuilt card, or leave it without any mark and with its own ``visibility``.

    ``untrusted``: no source has a trusted date. Such a card carries ``OPENED_FIELD`` exactly while Support has every
    source of it open and the card is not on hold; a mark it already had stays otherwise.
    """
    opened = (
        untrusted
        and bool(sources)
        and all(is_opened(source) for source in sources)
        and not is_pre_pairing_quarantine_held(existing)
    )
    kept = is_pre_pairing_quarantined(existing) and not manual_end and not opened
    if untrusted and (kept or should_quarantine_derived(row, sources, anchor)):
        stamp_quarantine(row, now=now, existing=existing)
        return
    for field in (QUARANTINE_FIELD, QUARANTINE_EXPIRES_FIELD, QUARANTINE_HOLD_FIELD, OPENED_FIELD):
        row.pop(field, None)
    if opened:
        row[OPENED_FIELD] = True
    if row.get('home_hidden_reason') == QUARANTINE_REASON:
        row['home_hidden'], row['home_hidden_reason'] = visibility
