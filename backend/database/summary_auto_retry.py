"""Claim side of the automatic summary retry queue (SCA-6950).

The sweep reads armed rows by their due clock, then claims each one in a transaction
that re-reads the conversation, the attention item and the shared generation-fenced
retry claim (``processing_attention.claim_in_transaction``), reserves the daily
budgets and records the per-input attempt marker. Every claim or skip clears the due
clock, so a row is selected once per arm. Writers live in ``summary_auto_retry_arm``.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from database import processing_attention as attention, summary_attempts
from database._client import get_firestore_client
from database.summary_auto_retry_arm import DUE, QUEUE, TERMINAL_V3_REASONS, settle_delay
from models.finalization_owner import python_owns_finalization

SUMMARY_AUTO_RETRY_OWNER_DAILY_CAP_ENV = 'SUMMARY_AUTO_RETRY_OWNER_DAILY_CAP'
SUMMARY_AUTO_RETRY_GLOBAL_DAILY_CAP_ENV = 'SUMMARY_AUTO_RETRY_GLOBAL_DAILY_CAP'

GLOBAL_BUDGET = 'summary_auto_retry_budget'
# The owner's daily counter shares the queue collection. It never carries a due clock,
# so the due query cannot select it; conversation ids never start with an underscore.
OWNER_BUDGET_ID = '_budget'

DEFAULT_OWNER_DAILY_CAP = 10
DEFAULT_GLOBAL_DAILY_CAP = 500
# Home hides failures older than seven days; an automatic retry never revives one.
MAX_ARM_AGE = timedelta(days=7)
# Nothing left to retry for these rows: drop the queue document instead of keeping the marker.
FORGET_OUTCOMES = frozenset({'skipped_missing', 'skipped_resolved', 'skipped_account'})


def _cap(name: str, default: int) -> int:
    try:
        return max(0, int(os.getenv(name, '') or default))
    except ValueError:
        return default


def owner_daily_cap() -> int:
    return _cap(SUMMARY_AUTO_RETRY_OWNER_DAILY_CAP_ENV, DEFAULT_OWNER_DAILY_CAP)


def global_daily_cap() -> int:
    return _cap(SUMMARY_AUTO_RETRY_GLOBAL_DAILY_CAP_ENV, DEFAULT_GLOBAL_DAILY_CAP)


def day_key(now: datetime) -> str:
    return now.astimezone(timezone.utc).strftime('%Y-%m-%d')


def _next_day(now: datetime) -> datetime:
    return now.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)


def due_page(
    now: datetime, limit: int, *, after: tuple[Any, str] | None = None, firestore_client: Any | None = None
) -> list[Any]:
    """Oldest armed rows past their settle delay; the writer's due clock bounds the page.

    ``after`` is the last row's ``(due_at, document path)``: the page continues behind it (SCA-7909)."""
    client = firestore_client or get_firestore_client()
    query = client.collection_group(QUEUE).where(filter=FieldFilter(DUE, '<=', now)).order_by(DUE)
    if after is not None:
        # The implicit order of a single inequality, made explicit for the cursor: no new index. A
        # collection-group cursor names the full document path.
        query = query.order_by('__name__').start_after({DUE: after[0], '__name__': client.document(after[1])})
    return list(query.limit(limit).stream(timeout=30))


def _data(snapshot: Any) -> dict[str, Any]:
    return (snapshot.to_dict() or {}) if getattr(snapshot, 'exists', False) else {}


def _utc(value: Any) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def stored_skip_reason(
    row: dict[str, Any], item: dict[str, Any] | None, queue: dict[str, Any], now: datetime
) -> str | None:
    """Skip checks on the stored row (segments may be encrypted) inside the claim transaction."""
    if not row or row.get('deleted') or row.get('is_deleted'):
        return 'skipped_missing'
    if row.get('discarded') or row.get('is_locked') or row.get('backfilled') or not python_owns_finalization(row):
        return 'skipped_not_owned'
    if not attention.unresolved(row):
        return 'skipped_resolved'
    if not row.get('summary_retryable'):
        return 'skipped_not_retryable'
    if row.get('v3_process_failure_reason') in TERMINAL_V3_REASONS or (
        item is not None and item.get('failure_code') in attention.PERMANENTLY_NON_RETRYABLE_FAILURE_CODES
    ):
        return 'skipped_terminal'
    armed_at = _utc(queue.get('armed_at'))
    if armed_at is None or armed_at < now - MAX_ARM_AGE:
        return 'skipped_aged'
    return None


def claim_in_transaction(
    transaction: Any,
    client: Any,
    uid: str,
    conversation_id: str,
    expected_generation: str | None,
    attempt_key: str | None,
    pre_skip_reason: str | None,
    now: datetime,
) -> tuple[str, dict[str, Any] | None, str | None]:
    """Claim one automatic attempt, or clear the due clock with the reason it was skipped.

    Returns ``(outcome, operation, attention_item_id)``. Only ``claimed`` carries an
    operation, which the caller must run and finish. Every read precedes every write.
    """
    user_ref = client.collection('users').document(uid)
    conv_ref = user_ref.collection('conversations').document(conversation_id)
    queue_ref = user_ref.collection(QUEUE).document(conversation_id)
    owner_ref = user_ref.collection(QUEUE).document(OWNER_BUDGET_ID)
    global_ref = client.collection(GLOBAL_BUDGET).document(day_key(now))

    queue = _data(queue_ref.get(transaction=transaction))
    due = _utc(queue.get(DUE))
    if due is None or due > now:
        return 'skipped_not_due', None, None  # Another pass took it, or a newer failure re-armed it.
    item_id = queue.get('attention_item_id') or None
    item_ref = user_ref.collection('processing_attention_items').document(item_id) if item_id else None
    row = _data(conv_ref.get(transaction=transaction))
    item = _data(item_ref.get(transaction=transaction)) if item_ref is not None else None
    user = _data(user_ref.get(transaction=transaction))
    owner = _data(owner_ref.get(transaction=transaction))
    spent = _data(global_ref.get(transaction=transaction))

    def settle(outcome: str, due_at: Any = firestore.DELETE_FIELD) -> tuple[str, None, str | None]:
        if outcome in FORGET_OUTCOMES:
            transaction.delete(queue_ref)
        else:
            transaction.update(queue_ref, {DUE: due_at, 'last_outcome': outcome, 'updated_at': now})
        return outcome, None, item_id

    reason = pre_skip_reason or stored_skip_reason(row, item, queue, now)
    if not reason and (user.get('byok') or {}).get('active'):
        reason = 'skipped_byok'  # Background work has no BYOK credentials and never substitutes Omi keys.
    if reason:
        return settle(reason)
    if attempt_key is None or expected_generation is None or expected_generation != attention.generation(row):
        # The input changed after the product read; look again after the settle delay.
        return settle('deferred_changed', now + settle_delay())
    previous = queue.get('attempted_key') or ''
    source = attempt_key.removeprefix(expected_generation + '|')
    attempts = summary_attempts.used(row, source)
    if attempts >= summary_attempts.LIMIT or summary_attempts.already_claimed(
        previous, expected_generation, attempt_key
    ):
        return settle('skipped_already_attempted')
    day = day_key(now)
    global_count = int(spent.get('count') or 0) if spent.get('day') == day else 0
    if global_count >= global_daily_cap():
        return 'capped_global', None, item_id  # Stays due; the caller stops the pass.
    owner_count = int(owner.get('count') or 0) if owner.get('day') == day else 0
    if owner_count >= owner_daily_cap():
        return settle('capped_owner', _next_day(now))
    writes: list[Any] = []
    try:
        # A succeeded claim on an unresolved, retryable row is history (the row failed
        # again on the same generation); reprocess restarts it the same way.
        operation, owned = attention.claim_in_transaction(
            transaction, conv_ref, uid, item_ref, expected_generation, staged_writes=writes, restart_succeeded=True
        )
    except attention.ClaimRejected:
        return settle('skipped_claim_rejected')
    if not owned:
        # A user retry or reprocess holds the live lease; its outcome decides first.
        return settle('deferred_busy', now + settle_delay())
    # V3 reserves under its writer lease. Older cards have no such worker.
    if not row.get('v3_derived'):
        transaction.update(conv_ref, summary_attempts.charge(source, attempts))
    for method, args, kwargs in writes:
        getattr(transaction, method)(*args, **kwargs)
    transaction.update(
        queue_ref,
        {
            DUE: firestore.DELETE_FIELD,
            'attempted_key': attempt_key,
            'attempted_at': now,
            'operation_id': operation['operation_id'],
            'last_outcome': 'claimed',
            'updated_at': now,
        },
    )
    transaction.set(owner_ref, {'day': day, 'count': owner_count + 1, 'updated_at': now})
    transaction.set(global_ref, {'day': day, 'count': global_count + 1, 'updated_at': now})
    return 'claimed', operation, item_id


def forget_in_transaction(transaction: Any, client: Any, uid: str, conversation_id: str) -> bool:
    """After a successful retry, drop the queue document unless a newer failure re-armed it."""
    ref = client.collection('users').document(uid).collection(QUEUE).document(conversation_id)
    if _utc(_data(ref.get(transaction=transaction)).get(DUE)) is not None:
        return False
    transaction.delete(ref)
    return True


def forget(uid: str, conversation_id: str, *, firestore_client: Any | None = None) -> bool:
    client = firestore_client or get_firestore_client()
    return attention.run_transactional(
        client, firestore.transactional(forget_in_transaction), client, uid, conversation_id
    )


def claim(
    uid: str,
    conversation_id: str,
    expected_generation: str | None,
    attempt_key: str | None,
    pre_skip_reason: str | None,
    *,
    now: datetime | None = None,
    firestore_client: Any | None = None,
) -> tuple[str, dict[str, Any] | None, str | None]:
    client = firestore_client or get_firestore_client()
    return attention.run_transactional(
        client,
        firestore.transactional(claim_in_transaction),
        client,
        uid,
        conversation_id,
        expected_generation,
        attempt_key,
        pre_skip_reason,
        now or datetime.now(timezone.utc),
    )
