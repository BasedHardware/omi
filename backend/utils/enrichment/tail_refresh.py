"""Bound automatic notes refreshes for late speech on one conversation's existing outbox row."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Mapping, NamedTuple
import uuid

from prometheus_client import Counter, Histogram

from config.summary_guarantee import first_summary_pending
from database.enrichment_outbox_schema import ENRICHMENT_OUTBOX_COLLECTION, key, summary_receipt_fields
from models.finalization_owner import python_owns_finalization

PENDING = 'live_tail_pending_at'
HALF_HOUR = 30 * 60
DAY = 24 * 60 * 60
HALF_HOUR_LIMIT = 6
DAY_LIMIT = 12
WARMING = 'dependency_warming'
WARMING_RETRY_SECONDS = 15 * 60
INITIAL_QUIET_SECONDS = 10
MAX_QUIET_SECONDS = 600

STARTS = Histogram(
    'omi_enrichment_tail_starts_per_conversation',
    'Rolling refresh starts for the conversation at each committed late-speech lease',
    ['window'],
    buckets=tuple(range(1, 2 * DAY_LIMIT + 1)),
)
WARMING_FAILURES = Counter(
    'omi_enrichment_tail_warming_total',
    'Late-speech leases moved to the warming budget before any summary write',
)
LIMITED = Counter(
    'omi_enrichment_tail_limited_total',
    'Late-speech refreshes deferred by a rolling per-conversation limit',
    ['window'],
)


class EnqueueFailed(RuntimeError):
    """Abort the entire speech transaction before falling back to durable pending work."""


def retry_commit(error: Exception, uid: str, cid: str) -> bool:
    """An outbox write can first fail at commit. A lost reply is safe to replay by segment ID."""
    from database._client import firestore_error_document_path, is_retryable_firestore_transaction_error

    return (
        isinstance(error, TimeoutError)
        or is_retryable_firestore_transaction_error(error)
        or firestore_error_document_path(error) == (ENRICHMENT_OUTBOX_COLLECTION, key(uid, cid))
    )


def eligible(current: dict) -> bool:
    return (
        current.get('status') in ('processing', 'completed')
        and not any(
            current.get(k)
            for k in (
                'discarded',
                'deleted',
                'deferred',
                'is_locked',
                'processing_deferred',
                'terminal_no_derived_effects',
                'listen_finalization_requires_byok',
                'sync_merged_into',
                'recording',
                'v3_derived',
                'record_lane_owner',
            )
        )
        and current.get('processing_state') != 'local_pending'
        and python_owns_finalization(current)
    )


def require_retry_source(client, tx, uid, cid, snapshot, epoch):
    """The fresh read can change the decision to enqueue. Check authority even on that path."""
    from database.conversation_effect_fence import (
        ConversationEffectSourceChanged,
        require_active_account,
        require_conversation_not_tombstoned,
    )

    current = snapshot.to_dict() or {}
    if not eligible(current) or current.get('finalization_owner_epoch') != epoch:
        raise ConversationEffectSourceChanged('late speech owner changed')
    require_active_account(tx, client, uid)
    require_conversation_not_tombstoned(tx, client, uid, cid)


def metadata(conversation: dict[str, Any]) -> dict[str, bool]:
    """An inline Finish can deliver notes without creating a queue receipt."""
    from utils.conversations.summary_delivery import present
    from utils.sync import processing_hold

    return {
        'tail_summary_seen': conversation.get('summary_output_present') is True
        or present(conversation.get('structured')),
        'sync_hold': bool(conversation.get(processing_hold.FIELD)),
    }


def pending(row: Mapping[str, Any] | None) -> bool:
    return bool(
        row and row.get('tail_version') and not row.get('dormant') and row['tail_version'] == row.get('version')
    )


def _starts(row: dict[str, Any], now: float, field: str = 'tail_starts') -> list[float]:
    return [at for at in row.get(field, ()) if at > now - DAY]


def _quiet(count: int) -> int:
    return min(MAX_QUIET_SECONDS, INITIAL_QUIET_SECONDS * 2**count)


def protect_first(row: dict[str, Any]) -> None:
    """A new tail cannot postpone the first summary, even on an older over-budget row."""
    if pending(row) and first_summary_pending(row):
        row['due_at'] = min(
            row['due_at'],
            row.get('summary_deadline_at', float('inf')),
            row['latest_pending_at'] + INITIAL_QUIET_SECONDS,
        )


def schedule(row: dict[str, Any], old: dict[str, Any] | None, now: float) -> None:
    if (
        old
        and old.get('due_at') is not None
        and not old.get('dormant')
        and not pending(old)
        and (old.get('lease_until') or 0) <= now
    ):
        # An unrelated pending summary keeps its own schedule and admission policy.
        row['due_at'] = (
            min(old['due_at'], row.get('summary_deadline_at', float('inf')))
            if first_summary_pending(row)
            else old['due_at']
        )
        return
    # Keep extending quiet from the latest word without shortening an active cap.
    active = old if old and pending(old) else {}
    count = len(_starts(row, now)) + len(_starts(row, now, 'tail_warming_starts'))
    row.update(tail_version=row['version'], due_at=max(active.get('due_at') or 0, now + _quiet(count)))
    protect_first(row)


class Decision(NamedTuple):
    deferred: bool
    window: str = ''
    recent: int = 0
    daily: int = 0


def admit(row: dict[str, Any], now: float) -> Decision | None:
    """Reserve a start in the lease transaction. A failed or superseded run still spent its slot."""
    if not pending(row) or first_summary_pending(row):
        return None
    regular = _starts(row, now)
    warming = _starts(row, now, 'tail_warming_starts')
    starts = sorted(regular + warming)
    recent = sum(at > now - HALF_HOUR for at in starts)
    due = max(row['latest_pending_at'], starts[-1] if starts else 0) + _quiet(len(starts))
    if warming:
        due = max(due, warming[-1] + WARMING_RETRY_SECONDS)
    window = ''
    # The outcome is unknown until settlement. A start needs room in either daily budget.
    if recent >= HALF_HOUR_LIMIT and starts[-HALF_HOUR_LIMIT] + HALF_HOUR > due:
        due, window = starts[-HALF_HOUR_LIMIT] + HALF_HOUR, '30m'
    for history, label in ((regular, '24h'), (warming, 'warming_24h')):
        if len(history) >= DAY_LIMIT and history[-DAY_LIMIT] + DAY > due:
            due, window = history[-DAY_LIMIT] + DAY, label
    if due > now:
        row.update(due_at=due, task_due_at=due, task_token=uuid.uuid4().hex)
        return Decision(True, window)
    row['tail_starts'] = [*regular, now]
    if 'tail_warming_starts' in row:
        row['tail_warming_starts'] = warming
    return Decision(False, recent=recent + 1, daily=len(starts) + 1)


def charged_at(row: Mapping[str, Any]) -> float | None:
    if pending(row) and not first_summary_pending(row) and row.get('tail_starts'):
        return row['tail_starts'][-1]
    return None


@dataclass
class Attempt:
    started_at: float
    writing: bool = False

    @property
    def retry_at(self) -> float:
        return self.started_at + WARMING_RETRY_SECONDS


_ACTIVE: ContextVar[Attempt | None] = ContextVar('tail_refresh_attempt', default=None)


@contextmanager
def track(started_at: float | None):
    if started_at is None:
        yield None
        return
    attempt = Attempt(started_at)
    token = _ACTIVE.set(attempt)
    try:
        yield attempt
    finally:
        _ACTIVE.reset(token)


def writing_summary() -> None:
    # A lost commit response is ambiguous. Keep that start in the regular budget.
    attempt = _ACTIVE.get()
    if attempt:
        attempt.writing = True


def settle_warming(old: dict, row: dict, started_at: float | None, due: float) -> float:
    """The caller fenced the lease. Its version can change when speech lands under the worker."""
    regular = old.get('tail_starts') or []
    if started_at is None or not regular or regular[-1] != started_at or old.get('summary_seen_by') == old.get('owner'):
        return due
    row['tail_starts'] = regular[:-1]
    row['tail_warming_starts'] = [*old.get('tail_warming_starts', ()), started_at]
    if not pending(row):
        return old['due_at']  # A non-tail producer owns the next wake.
    return max(old['due_at'], due, started_at + WARMING_RETRY_SECONDS)


def record_warming(row: dict, started_at: float | None) -> None:
    if started_at is not None and (row.get('tail_warming_starts') or [None])[-1] == started_at:
        WARMING_FAILURES.inc()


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
    if not _starts(row, now) and not _starts(row, now, 'tail_warming_starts'):
        return None
    return {**row, **summary_receipt_fields(row, now), 'summary_seen': bool(row.get('summary_seen'))}
