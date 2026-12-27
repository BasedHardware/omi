"""Pure predicates and constants for pre-pairing untrusted audio quarantine."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
import hashlib
from typing import Any

QUARANTINE_FIELD = 'pre_pairing_quarantined'
QUARANTINE_REASON = 'pre_account_untrusted_capture'
# What the first check below reads, for queries that name their fields.
PAIRING_READ_FIELDS = (QUARANTINE_FIELD, 'home_hidden_reason')
WITHHELD_FIELDS = (*PAIRING_READ_FIELDS, 'hidden', 'suppressed', 'promotion')
QUARANTINE_EXPIRES_FIELD = 'pre_pairing_quarantine_expires_at'
QUARANTINE_HOLD_FIELD = 'pre_pairing_quarantine_hold'
# On one recording or card: Support opened exactly this one for the account's owner. It is not judged by its date again.
OPENED_FIELD = 'early_recording_opened'
SKEW_MARGIN = timedelta(minutes=15)
RETENTION_DAYS = 30
DEVICE_KEY_HASH_LENGTH = 32


def _field(row: Mapping[str, Any] | Any, key: str) -> Any:
    if isinstance(row, Mapping):
        return row.get(key)
    return getattr(row, key, None)


def is_pre_pairing_quarantined(row: Mapping[str, Any] | Any | None) -> bool:
    """Return True when a conversation or recording is quarantined under Legal pre-pairing rules."""
    if row is None:
        return False
    # Strict `is True` avoids MagicMock child attributes evaluating truthy in unit tests.
    return _field(row, QUARANTINE_FIELD) is True or _field(row, 'home_hidden_reason') == QUARANTINE_REASON


def is_withheld(row: Mapping[str, Any] | Any | None) -> bool:
    """Return True when a stored row is marked or hidden, on the row itself or, for a memory, under ``promotion``."""
    return any(
        is_pre_pairing_quarantined(part) or _field(part, 'hidden') is True or _field(part, 'suppressed') is True
        for part in (row, _field(row, 'promotion'))
    )


def is_pairing_pending(row: Mapping[str, Any] | Any | None) -> bool:
    """Return True while a recording still waits for the pairing that dates it. Either mark alone is enough."""
    return _field(row, 'pairing_pending') is True or _field(row, 'home_hidden_reason') == 'pairing_pending'


def is_opened(row: Mapping[str, Any] | Any | None) -> bool:
    """Return True when Support opened this recording or card for the account's owner."""
    return row is not None and _field(row, OPENED_FIELD) is True


def is_pre_pairing_quarantine_held(row: Mapping[str, Any] | Any | None) -> bool:
    """Return True when a quarantined row is under an indefinite legal hold (no 30-day TTL)."""
    if row is None:
        return False
    return _field(row, QUARANTINE_HOLD_FIELD) is True


def utc_datetime(value: Any) -> datetime | None:
    """Normalize datetime / ISO-8601 string / epoch seconds to an aware UTC datetime."""
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        try:
            parsed = datetime.fromisoformat(stripped.replace('Z', '+00:00'))
        except ValueError:
            return None
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value <= 0:
            return None
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            return None
    return None


def hash_device_key(device_key: str) -> str:
    """Hash a raw BLE MAC / hardware identifier into a fixed-width hex token."""
    normalized = device_key.strip().lower()
    if not normalized:
        raise ValueError('device_key must not be blank')
    return hashlib.sha256(normalized.encode('utf-8')).hexdigest()[:DEVICE_KEY_HASH_LENGTH]
