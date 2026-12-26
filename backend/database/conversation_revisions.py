"""Firestore revision normalization shared by conversation persistence paths."""

from datetime import datetime, timezone
import math
from typing import Any, Optional


def ensure_timezone_aware(value: datetime) -> datetime:
    """Return an aware datetime, treating legacy naive values as UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def firestore_revision_datetime(value: Any) -> Optional[datetime]:
    """Normalize Firestore snapshot metadata to an aware API datetime."""
    if isinstance(value, datetime):
        return ensure_timezone_aware(value)

    to_datetime = getattr(value, 'ToDatetime', None)
    if callable(to_datetime):
        try:
            try:
                converted = to_datetime(tzinfo=timezone.utc)
            except TypeError:
                converted = to_datetime()
            return ensure_timezone_aware(converted) if isinstance(converted, datetime) else None
        except Exception:
            return None

    try:
        seconds = getattr(value, 'seconds')
        nanos = getattr(value, 'nanos')
        if isinstance(seconds, str) and isinstance(nanos, str):
            timestamp = float(f'{seconds}.{nanos}')
        else:
            sec_val = float(seconds)
            nano_val = float(nanos)
            if math.isnan(sec_val) or math.isnan(nano_val) or math.isinf(sec_val) or math.isinf(nano_val):
                return None
            timestamp = sec_val + (nano_val / 1_000_000_000)
        if math.isnan(timestamp) or math.isinf(timestamp):
            return None
        return datetime.fromtimestamp(timestamp, tz=timezone.utc)
    except (AttributeError, IndexError, TypeError, ValueError, OverflowError, OSError):
        return None
