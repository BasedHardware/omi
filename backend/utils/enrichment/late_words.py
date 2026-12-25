"""Notes rebuilds that Go asks for when words join a conversation after its notes were requested.

``go_late`` on the outbox row (backend-go/internal/adapters/batchfollow, ``lateRequest``) marks them.
Python sync, smart merge and v3 never set it, so none of this applies to their rebuilds.
"""

import random
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from prometheus_client import Counter

from config import refactor_modes
from database import action_item_refresh, late_notes_budget
from utils.conversations import summary_delivery
from utils.observability.reasons import LateNotesSkipReason, ReasonFamily, reason_label

# Runs held for the next day start at a random time in its first hours, not all at 00:00Z.
WAIT_SPREAD_SECONDS = 6 * 3600
SKIPPED = Counter(
    'omi_go_late_notes_skipped_total',
    'Extra notes runs not made: limit or unreadable per wait for the next day, expired when a waiting one stops',
    ['reason'],
)


def _alone(row: Mapping[str, Any]) -> bool:
    """Whether late words alone asked for this run, and no sync, merge, repair or person joined it since."""
    asked = (row.get('go_late') or {}).get('version')
    return asked is not None and asked == row.get('version') and not row.get('summary_repair')


def switched_off(row: Mapping[str, Any]) -> bool:
    """Whether the kill switch drops this row.

    A dropped request is settled, not held, so turning the switch on again releases nothing.
    """
    return _alone(row) and not refactor_modes.go_late_notes_rebuild_enabled()


def extra(row: Mapping[str, Any]) -> bool:
    """Whether this run would rebuild notes that were already finished once, for late words only."""
    return _alone(row) and row['go_late'].get('extra') is True


def admit(row: dict[str, Any], client: Any, transaction: Any, *, now: float) -> tuple[dict[str, Any], str | None]:
    """Take one of today's extra runs for this claim, before any model call. Each paid retry takes another.

    With a reason, the row waits for the next day: no lease, no attempt and nothing written to the conversation.
    """
    if not extra(row) or switched_off(row):
        return row, None
    reason = late_notes_budget.take(client, transaction, limit=refactor_modes.GO_LATE_NOTES_DAILY_LIMIT, now=now)
    if reason is None:
        return {**row, 'go_late': {**row['go_late'], 'waiting': False}}, None
    due = (now // 86400 + 1) * 86400 + random.uniform(0, WAIT_SPREAD_SECONDS)
    waiting = {
        **row,
        # A day later is too late to announce anything.
        'go_late': {**row['go_late'], 'waiting': True, 'quiet': True},
        'due_at': due,
        'first_pending_at': due,  # Nothing is overdue while it waits. The conversation's age still ends the wait.
        'task_due_at': due,
        'task_token': uuid.uuid4().hex,
    }
    return waiting, reason


def joined(row: dict[str, Any], *, now: float) -> dict[str, Any]:
    """A waiting row that Python's own request joins: that request is due as if the wait never began."""
    if row.get('dormant') or not (row.get('go_late') or {}).get('waiting'):
        return row
    return {**row, 'go_late': {**row['go_late'], 'waiting': False}, 'due_at': None, 'first_pending_at': now}


def record_skipped(reason: str | None) -> None:
    if reason:
        SKIPPED.labels(reason=reason_label(ReasonFamily.CONSUMER, reason, LateNotesSkipReason)).inc()


def record_expired(row: Mapping[str, Any]) -> None:
    """Count a run that was waiting for a later day when the 72-hour rule stopped it; ``row`` as it was before."""
    if extra(row) and row['go_late'].get('waiting'):
        record_skipped('expired')


@contextmanager
def applied(row: Mapping[str, Any]) -> Iterator[None]:
    """Decide what the rebuild may do with tasks before it writes, for as long as it runs."""
    late = row.get('go_late')
    rules = None
    if late:
        rules = {
            'conversation_id': row['conversation_id'],
            'keep_tasks': action_item_refresh.keeps_tasks(
                row['uid'],
                row['conversation_id'],
                earlier_notes_made_any=late.get('tasks') == 'keep',
                effects_only=bool(row.get('effects_only')),
            ),
            'quiet': late.get('quiet') is True,
        }
    token = summary_delivery.LATE_CONTEXT.set(rules)
    try:
        yield
    finally:
        summary_delivery.LATE_CONTEXT.reset(token)
