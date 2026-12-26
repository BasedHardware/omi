"""Pure predicates and constants for pre-pairing untrusted audio quarantine."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
from typing import Any

QUARANTINE_FIELD = 'pre_pairing_quarantined'
QUARANTINE_REASON = 'pre_account_untrusted_capture'
QUARANTINE_EXPIRES_FIELD = 'pre_pairing_quarantine_expires_at'
QUARANTINE_HOLD_FIELD = 'pre_pairing_quarantine_hold'
SKEW_MARGIN = timedelta(minutes=15)
RETENTION_DAYS = 30
DEVICE_KEY_HASH_LENGTH = 32
# On ``users/{uid}``: when the first Omi recording with a trusted clock started, and when that was looked up.
FIRST_USE_FIELD = 'first_omi_use_at'
FIRST_USE_CHECKED_FIELD = 'first_omi_use_checked_at'
# What arrives this soon after a pairing is compared with that pairing, whatever the account recorded before.
NEW_PAIRING_WINDOW = timedelta(hours=24)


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


@dataclass(frozen=True)
class PairingDates:
    """The dates an untrusted capture is compared with once the account's first use is known.

    What arrived before ``checked_at`` keeps the first pairing date.
    """

    stamps: tuple[datetime, ...]
    first_use: datetime
    checked_at: datetime

    def for_arrival(self, arrival: Any) -> datetime:
        arrived = utc_datetime(arrival)
        if arrived is None or arrived < self.checked_at:
            return min(self.stamps)
        recent = [stamp for stamp in self.stamps if stamp <= arrived < stamp + NEW_PAIRING_WINDOW]
        return max(recent) if recent else min(self.first_use, *self.stamps)


def anchor_for(anchor: datetime | PairingDates | None, sources: Iterable[Mapping[str, Any]]) -> datetime | None:
    """The one date for a row made from ``sources``: the latest that any of them has to respect."""
    if not isinstance(anchor, PairingDates):
        return utc_datetime(anchor)
    return max((anchor.for_arrival(source.get('arrival_at')) for source in sources), default=min(anchor.stamps))
