"""Classify enrichment receipt transitions shared by inline and batch writers."""

from datetime import datetime, timedelta, timezone


def flow_state(row: dict[str, object] | None) -> str:
    if row is None:
        return 'absent'
    if not row.get('dormant'):
        return 'live'
    if row.get('summary_seen') and not row.get('uid') and not row.get('conversation_id'):
        return 'receipt'
    return 'held'


def flow_event(before: str, new: dict[str, object] | None) -> str | None:
    after = flow_state(new)
    if before == after:
        return None
    if after == 'live':
        return 'released' if before == 'held' else 'in'
    if before == 'live':
        return 'parked' if after == 'held' else 'done'
    return None


def first_summary_receipt_expiry(now: float) -> datetime:
    return datetime.fromtimestamp(now, timezone.utc) + timedelta(days=30)
