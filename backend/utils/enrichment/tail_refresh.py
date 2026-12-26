"""Bound automatic notes refreshes for late speech on one conversation's existing outbox row."""

from typing import Any, NamedTuple
import uuid

from prometheus_client import Counter, Histogram

from database.enrichment_outbox_schema import summary_receipt_fields

HALF_HOUR = 30 * 60
DAY = 24 * 60 * 60
HALF_HOUR_LIMIT = 6
DAY_LIMIT = 12
MAX_QUIET_SECONDS = 600

STARTS = Histogram(
    'omi_enrichment_tail_starts_per_conversation',
    'Rolling refresh starts for the conversation at each committed late-speech lease',
    ['window'],
    buckets=tuple(range(1, DAY_LIMIT + 1)),
)
LIMITED = Counter(
    'omi_enrichment_tail_limited_total',
    'Late-speech refreshes deferred by a rolling per-conversation limit',
    ['window'],
)


def pending(row: dict[str, Any] | None) -> bool:
    return bool(
        row and row.get('tail_version') and not row.get('dormant') and row['tail_version'] == row.get('version')
    )


def _starts(row: dict[str, Any], now: float) -> list[float]:
    return [at for at in row.get('tail_starts', ()) if at > now - DAY]


def _quiet(starts: list[float]) -> int:
    return min(MAX_QUIET_SECONDS, 10 * 2 ** len(starts))


def schedule(row: dict[str, Any], old: dict[str, Any] | None, now: float) -> None:
    if (
        old
        and old.get('due_at') is not None
        and not old.get('dormant')
        and not pending(old)
        and (old.get('lease_until') or 0) <= now
    ):
        # An unrelated pending summary keeps its own schedule and admission policy.
        row['due_at'] = old['due_at']
        return
    # A fresh word must never bring forward a wait already imposed by the budget.
    previous = old.get('due_at') if old and pending(old) else None
    row.update(tail_version=row['version'], due_at=max(previous or 0, now + _quiet(_starts(row, now))))


class Decision(NamedTuple):
    deferred: bool
    window: str = ''
    recent: int = 0
    daily: int = 0


def admit(row: dict[str, Any], now: float) -> Decision | None:
    """Reserve a start in the lease transaction. A failed or superseded run still spent its slot."""
    if not pending(row):
        return None
    starts = _starts(row, now)
    recent = sum(at > now - HALF_HOUR for at in starts)
    due = max(row['latest_pending_at'], starts[-1] if starts else 0) + _quiet(starts)
    window = ''
    if recent >= HALF_HOUR_LIMIT and starts[-HALF_HOUR_LIMIT] + HALF_HOUR > due:
        due, window = starts[-HALF_HOUR_LIMIT] + HALF_HOUR, '30m'
    if len(starts) >= DAY_LIMIT and starts[-DAY_LIMIT] + DAY > due:
        due, window = starts[-DAY_LIMIT] + DAY, '24h'
    if due > now:
        row.update(due_at=due, task_due_at=due, task_token=uuid.uuid4().hex)
        return Decision(True, window)
    row['tail_starts'] = [*starts, now]
    return Decision(False, recent=recent + 1, daily=len(starts) + 1)


def record(decision: Decision | None) -> None:
    """Observe only the final committed transaction attempt."""
    if decision is None:
        return
    if decision.window:
        LIMITED.labels(window=decision.window).inc()
    elif not decision.deferred:
        STARTS.labels(window='30m').observe(decision.recent)
        STARTS.labels(window='24h').observe(decision.daily)


def retire(row: dict[str, Any], now: float) -> dict[str, Any] | None:
    """An ack without new notes must not erase the budget or invent a delivery receipt."""
    if not _starts(row, now):
        return None
    return {**row, **summary_receipt_fields(row, now), 'summary_seen': bool(row.get('summary_seen'))}
