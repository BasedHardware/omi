"""First-summary worker fence using the conversation snapshot already loaded.

One conditional claim write, zero extra reads. The request heartbeats its
outbox lease; only a replacement owner fences the lifecycle writer.
"""

import logging
import time
import uuid
from enum import Enum
from typing import Any

from google.api_core.exceptions import DeadlineExceeded, FailedPrecondition, NotFound
from utils.observability import batch_rollout
from utils.observability.queue_flow_transaction import stage_queue_rows, track_queue_transaction
from google.cloud import firestore

from database import conversation_headroom
from database._client import firestore_failure_reason, is_retryable_firestore_transaction_error, run_transactional
from models.finalization_owner import python_owns_finalization
from database.enrichment_outbox_schema import summary_receipt_fields
from utils.conversations.summary_delivery import (
    PROCESS_CONTEXT,
    MAX_EMPTY_REARMS,
    EMPTY_BLOCKED_REASON,
    EMPTY_LIFETIME_BLOCKED_REASON,
)

MAX_EMPTY_FAILURES = 3

logger = logging.getLogger(__name__)


class EmptyFailureOutcome(Enum):
    RETRY = 'retry'
    BLOCKED = 'blocked'
    OWNER_MISMATCH = 'owner_mismatch'
    STALE = 'stale'
    # The row's content version moved on while this attempt ran, so its empty
    # output is not evidence about the current content. No strike is charged;
    # the caller re-arms the row for the newer version.
    SUPERSEDED = 'superseded'
    # The strike write itself could not land (expired transaction id or exhausted
    # contention). Nothing was recorded, so the caller must re-arm the row for a
    # bounded retry instead of failing the request.
    UNAVAILABLE = 'unavailable'


def claim_from_snapshot(client: Any, uid: str, conversation_id: str, row: dict[str, Any]) -> bool:
    if not python_owns_finalization(row):
        return False
    context = PROCESS_CONTEXT.get()
    if context is None or row.get('summary_completed_at'):
        return True
    if context['lease_until'] <= time.time():
        return False
    revision = row.get('updated_at')
    if revision is None:
        return False
    reference = client.collection('users').document(uid).collection('conversations').document(conversation_id)
    try:
        patch = {'summary_processing_owner': context['owner'], 'summary_processing_lease_until': context['lease_until']}
        if row.get('source') == 'external_integration' and conversation_headroom.enabled():

            @firestore.transactional
            def claim(tx):
                snapshot = reference.get(transaction=tx)
                if not snapshot.exists or snapshot.update_time != revision or context['lease_until'] <= time.time():
                    return False
                conversation_headroom.check_owner(tx, client, uid)
                changes = dict(patch)
                conversation_headroom.make_space(tx, reference, uid, snapshot.to_dict(), changes)
                tx.update(reference, changes)
                return True

            if not run_transactional(client, claim):
                return False
        else:
            reference.update(patch, option=firestore.LastUpdateOption(revision))
    except (FailedPrecondition, NotFound):
        return False
    context['claimed'] = True
    return True


def record_empty_failure(
    client: Any,
    collection: str,
    document_id: str,
    owner: str,
    token: str,
    *,
    expected_version: int | None = None,
) -> EmptyFailureOutcome:
    """Cap empty-output retries and remove terminal debt atomically.

    Never touch structured content, including a summary committed before a
    lost acknowledgement. All reads precede writes, and both owner and task
    token must still match before this attempt can record a failure.

    ``expected_version`` fences the strike to the content the callback actually
    ran on: a sync append bumps ``version`` without rotating the task token, so
    without this fence an empty output from older content would spend a strike
    against newer content and could block a summary that would have succeeded.
    """
    outbox = client.collection(collection).document(document_id)
    confirmation: list[tuple[Any, str, str]] = []

    @track_queue_transaction(firestore.transactional)
    def commit(transaction: Any) -> tuple[EmptyFailureOutcome, tuple[str, float] | None]:
        confirmation.clear()
        old = outbox.get(transaction=transaction).to_dict() or {}
        if old.get('owner') != owner or old.get('task_token') != token or old.get('dormant'):
            return EmptyFailureOutcome.STALE, None
        if expected_version is not None and old.get('version') != expected_version:
            return EmptyFailureOutcome.SUPERSEDED, None
        reference = (
            client.collection('users').document(old['uid']).collection('conversations').document(old['conversation_id'])
        )
        conversation = reference.get(transaction=transaction).to_dict() or {}
        if not python_owns_finalization(conversation):
            return EmptyFailureOutcome.OWNER_MISMATCH, None
        enriched = bool(conversation.get('summary_output_present') or conversation.get('summary_completed_at'))
        if not enriched and conversation.get('summary_processing_owner') != owner:
            # This worker still owns the outbox, but lost the content fence.
            # Record the custody race without charging either failure budget.
            transaction.update(outbox, {'summary_empty_outcome': EmptyFailureOutcome.OWNER_MISMATCH.value})
            return EmptyFailureOutcome.OWNER_MISMATCH, None
        failures = min(MAX_EMPTY_FAILURES, old.get('summary_empty_failures', 0) + 1)
        blocked = failures >= MAX_EMPTY_FAILURES
        updates: dict[str, Any] = {
            'summary_empty_failures': failures,
            'summary_empty_outcome': 'empty_output',
            'summary_empty_version': old.get('version'),
        }
        first_week = old.get('first_week_summary')
        conversation_updates: dict[str, Any] = {}
        failed_source = None
        if isinstance(first_week, dict):
            attempts = old.get('first_week_attempts')
            attempts = attempts if type(attempts) is int and attempts > 0 else 0
            updates.update(first_week_attempts=attempts + 1, first_week_last_class='attempt_failed')
            conversation_updates.update(
                first_week_summary=first_week,
                first_week_attempts=attempts + 1,
                first_week_last_class='attempt_failed',
            )
            if 'first_week_outcome' not in conversation:
                conversation_updates['first_week_outcome'] = None
        if blocked:
            blocked_reason = (
                EMPTY_LIFETIME_BLOCKED_REASON
                if conversation.get('summary_empty_rearms', 0) >= MAX_EMPTY_REARMS
                else EMPTY_BLOCKED_REASON
            )
            if not enriched:
                conversation_updates.update(
                    {
                        'summary_empty_failures': failures,
                        'summary_blocked_reason': blocked_reason,
                        'summary_due_at': None,
                    },
                )
                # A per-revision park can reopen. Only the lifetime cap settles
                # the obligation, using the existing conversation write as its receipt.
                if blocked_reason == EMPTY_LIFETIME_BLOCKED_REASON and not conversation.get(
                    batch_rollout.SESSION_ERROR_RECEIPT
                ):
                    failed_source = batch_rollout.summary_source(old)
                    if failed_source is not None:
                        conversation_updates[batch_rollout.SESSION_ERROR_RECEIPT] = uuid.uuid4().hex
            updates.update(
                dormant=True,
                due_at=None,
                lease_until=0,
                summary_seen=enriched,
                summary_blocked_reason=None if enriched else blocked_reason,
            )
            if enriched:
                # The conversation already owns the banked summary. Keep the
                # same content-free coalescing receipt as a normal completion.
                updates.update(summary_receipt_fields(old, time.time()))
            stage_queue_rows(transaction, 'enrichment_outbox', 'done' if enriched else 'parked')
            if not enriched and conversation.get('summary_due_at') is not None:
                stage_queue_rows(transaction, 'summary_debt', 'parked')
        if conversation_updates:
            transaction.update(reference, conversation_updates)
        transaction.update(outbox, updates)
        if failed_source is not None:
            confirmation.append(
                (reference, conversation_updates[batch_rollout.SESSION_ERROR_RECEIPT], failed_source[0])
            )
        return (EmptyFailureOutcome.BLOCKED if blocked else EmptyFailureOutcome.RETRY), failed_source

    try:
        # ``_Transactional`` replays the same transaction id on contention, which cannot
        # work once Firestore has retired that id; ``run_transactional`` restarts with a
        # fresh one. A strike that still cannot land must not fail the request: the row
        # keeps its debt and the caller re-arms it for a bounded retry.
        result, failed_source = run_transactional(client, commit)
    except Exception as error:
        if not is_retryable_firestore_transaction_error(error):
            raise
        if isinstance(error, DeadlineExceeded) and confirmation:
            # Only this invocation can report its receipt. An uncommitted
            # write or another worker's settlement cannot confirm it.
            reference, receipt, engine = confirmation[0]
            # The parked row will reject the next delivery as stale. Retry
            # confirmation here, keeping the total RPC timeout budget at 3s.
            for _ in range(2):
                try:
                    committed = reference.get(retry=None, timeout=1.5).to_dict() or {}
                except Exception as read_error:
                    if not is_retryable_firestore_transaction_error(read_error):
                        raise
                    continue
                if committed.get(batch_rollout.SESSION_ERROR_RECEIPT) == receipt:
                    batch_rollout.observe_session(engine, 'error')
                    return EmptyFailureOutcome.BLOCKED
                break
            else:
                logger.warning('event=batch_rollout_session outcome=unconfirmed engine=%s', engine)
        logger.warning('event=summary_empty_failure outcome=unavailable reason=%s', firestore_failure_reason(error))
        return EmptyFailureOutcome.UNAVAILABLE
    if failed_source is not None:
        batch_rollout.observe_session(failed_source[0], 'error')
    return result


def record_first_week_attempt_failure(
    client: Any,
    collection: str,
    document_id: str,
    owner: str,
    token: str,
    *,
    expected_version: int | None = None,
) -> bool:
    """Persist a failed first-week generation attempt under the active lease fence."""
    outbox = client.collection(collection).document(document_id)

    @firestore.transactional
    def commit(transaction: Any) -> bool:
        old = outbox.get(transaction=transaction).to_dict() or {}
        if old.get('owner') != owner or old.get('task_token') != token or old.get('dormant'):
            return False
        if expected_version is not None and old.get('version') != expected_version:
            return False
        first_week = old.get('first_week_summary')
        if not isinstance(first_week, dict):
            return False
        uid = old.get('uid')
        conversation_id = old.get('conversation_id')
        if not isinstance(uid, str) or not uid or not isinstance(conversation_id, str) or not conversation_id:
            return False
        reference = client.collection('users').document(uid).collection('conversations').document(conversation_id)
        conversation = reference.get(transaction=transaction).to_dict() or {}
        if not python_owns_finalization(conversation):
            return False
        # A callback may have committed a usable summary and then lost its ack.
        if conversation.get('summary_output_present') or conversation.get('summary_completed_at'):
            return False
        if conversation.get('summary_processing_owner') != owner:
            return False
        attempts = old.get('first_week_attempts')
        attempts = attempts if type(attempts) is int and attempts > 0 else 0
        next_attempts = attempts + 1
        transaction.update(
            outbox,
            {'first_week_attempts': next_attempts, 'first_week_last_class': 'attempt_failed'},
        )
        conversation_updates: dict[str, Any] = {
            'first_week_summary': first_week,
            'first_week_attempts': next_attempts,
            'first_week_last_class': 'attempt_failed',
        }
        if 'first_week_outcome' not in conversation:
            conversation_updates['first_week_outcome'] = None
        transaction.update(reference, conversation_updates)
        return True

    return bool(run_transactional(client, commit))
