"""Firestore revision normalization shared by conversation persistence paths."""

from datetime import datetime, timezone
from typing import Any, Optional


class SyncConversationPersistenceFenced(RuntimeError):
    """Conversation lifecycle rejected this worker's stale processing result."""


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
            timestamp = float(seconds) + (float(nanos) / 1_000_000_000)
        return datetime.fromtimestamp(timestamp, tz=timezone.utc)
    except (AttributeError, IndexError, TypeError, ValueError, OverflowError):
        return None


class SnapshotRow(dict):
    """Snapshot identity travels with the read, outside serialized fields."""

    def __init__(self, data, snapshot):
        super().__init__(data)
        self.created = (
            getattr(snapshot, 'create_time', None) if data.get('id') == getattr(snapshot, 'id', None) else None
        )

    @staticmethod
    def projected(raw, view):
        if isinstance(raw, SnapshotRow) and view is not None and view.get('id') == raw.get('id'):
            result = SnapshotRow(view, None)
            result.created = raw.created
            return result
        return view
