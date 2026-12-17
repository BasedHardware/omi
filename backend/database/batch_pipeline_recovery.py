"""Restrictive lease revocation for privacy-fenced work, without resurrection."""

from typing import Any
from utils.observability.queue_flow_transaction import track_queue_transaction
from database import batch_pipeline_queue_flow as flow
from google.cloud import firestore
from database.batch_pipeline_privacy import BatchPrivacyBlocked, BatchPrivacyReason, assert_batch_write_allowed
from database.batch_pipeline_shadow_hook import mirror_refresh

# A provider-STT unit (C8) has no lease to revoke. Every fenced release (provider or GPU) clears
# merge_pending so OrderedMerge stops holding the owner's later captures behind it (no purge
# follows every fence).
PROVIDER_STATES = frozenset({'provider_pending', 'provider_running', 'vendor_held'})
QUARANTINE_STATES = frozenset({'leased', 'retry', 'allowance_held'}) | PROVIDER_STATES
# Fences that refuse a unit through its conversation's (or capture source's) state rather than the whole
# owner. Only these retire a result_ready merge head, and the retired result is dropped for good.
# recording_privacy_changed also fires on an account-level sync-off (recording_policy_denies) and on a
# revoked pendant journal generation, so those heads are dropped too. An owner-wide fence refuses every
# row behind the head as well, so it keeps the head (and strict order) until it lifts or erasure runs.
CONVERSATION_FENCE_REASONS = frozenset(
    {BatchPrivacyReason.CONVERSATION_DELETED, BatchPrivacyReason.RECORDING_PRIVACY_CHANGED}
)


def fenced_merge_head(job: dict) -> bool:
    """A pending result the ordered merge reached first; ``revoke_fenced_merge_head`` may retire it."""
    return job.get('state') == 'result_ready' and job.get('merge_pending') is True


def merge_head_conversation_ids(job: dict) -> tuple[str, ...]:
    """The conversations the commit fence checks for this row (batch_privacy_write_authority), so a head
    refused through its capture source is rechecked through the same conversation."""
    return tuple(value for value in (job.get('conversation_id'), job.get('capture_source_conversation_id')) if value)


def _job_conversation_ids(job: dict) -> tuple[str, ...]:
    return (job['conversation_id'],) if job.get('conversation_id') else ()


def quarantine_fenced(client: Any, namespace: str, segment_id: str, now: float) -> bool:
    """Remove only fenced detached leases/retries from recovery scans.

    Rechecks the fence in this transaction. It cannot clear the privacy fence,
    requeue content, change its immutable identity or publish any result.
    D's erasure outbox retains ownership of audio and ordered-log cleanup.
    """
    return _revoke_fenced(
        client, namespace, segment_id, now, lambda job: job.get('state') in QUARANTINE_STATES, _job_conversation_ids
    )


def revoke_fenced_merge_head(client: Any, namespace: str, segment_id: str, now: float) -> bool:
    """Retire an owner's result_ready merge head refused for a CONVERSATION_FENCE_REASONS reason (#28578).

    The ordered merge commits strictly from the head, so a ready catch-up row whose conversation or
    capture source was deleted (or whose recording's sync policy now denies it) refused every commit
    and held all of the owner's later catch-up rows indefinitely. The result is dropped for good. Same recheck and terminal, revoke-only write as
    ``quarantine_fenced``; the result is never published and erasure still owns its cleanup.
    """
    return _revoke_fenced(
        client,
        namespace,
        segment_id,
        now,
        fenced_merge_head,
        merge_head_conversation_ids,
        CONVERSATION_FENCE_REASONS,
    )


def _revoke_fenced(client, namespace, segment_id, now, revocable, conversation_ids, reasons=None) -> bool:
    reference = client.collection(f'{namespace}_jobs').document(segment_id)

    @track_queue_transaction(firestore.transactional)
    def revoke(transaction):
        job = reference.get(transaction=transaction).to_dict() or {}
        if not revocable(job):
            return False
        try:
            assert_batch_write_allowed(
                client,
                transaction,
                job['owner_id'],
                conversation_ids=conversation_ids(job),
                expected_generation=job.get('privacy_generation'),
            )
            # A revoked journal generation leaves the account privacy row unchanged.
            if job.get('journal_generation') is not None:
                from database.pendant_journal_intake import check_journal_generation

                check_journal_generation(client, transaction, job['owner_id'], job['journal_generation'])
        except BatchPrivacyBlocked as error:
            if reasons is not None and error.reason not in reasons:
                return False
            # privacy_blocked is terminal (nothing resurrects a fenced unit), so every fenced
            # unit leaves the owner's merge, as provider fences, owner cancel and purge do.
            # A GPU unit that kept merge_pending stayed the owner's head forever: OrderedMerge
            # never skips privacy_blocked, so every later capture, fresh ones included, waited
            # behind it (2026-12-03: 1,167 such heads across 65 owners, 9-28 days old).
            update = {
                'state': 'privacy_blocked',
                'token': '',
                'lease_until': 0.0,
                'privacy_blocked_at': now,
                'merge_pending': False,
            }
            flow.stage_job(transaction, job, {**job, **update})
            transaction.update(reference, update)
            return True
        return False

    revoked = revoke(client.transaction())
    if revoked:
        mirror_refresh(namespace, [('jobs', segment_id)])  # A2 shadow: no-op unless shadow mode
    return revoked


# The ONLY fields a fence-exempt privacy defer may write, one field per defer, no user data:
# a blocked record_pending row's available_at (drainer cause 2, privacy-lane ruling faf00e,
# 2026-11-07) and a blocked overflow-stamped ready row's overflow_due_at (#27881, the pump's scan).
OVERFLOW_DEFER_FIELD = 'overflow_due_at'  # provider_stt_admission.OVERFLOW_DUE_FIELD
PRIVACY_DEFER_FIELDS = frozenset({'available_at', OVERFLOW_DEFER_FIELD})


def _check_privacy_defer_fields(update: dict, field: str = 'available_at') -> dict:
    if field not in PRIVACY_DEFER_FIELDS or set(update) != {field}:
        raise ValueError(f'privacy defer may change {field} only')
    return update


def privacy_defer_update(until: float) -> dict:
    return _check_privacy_defer_fields({'available_at': float(until)})


def overflow_privacy_defer_update(until: float) -> dict:
    return _check_privacy_defer_fields({OVERFLOW_DEFER_FIELD: float(until)}, OVERFLOW_DEFER_FIELD)


def overflow_defer_due(job: dict, now: float) -> bool:
    """A row the overflow pump's scan (``aged_ready``) reads now: the only row its privacy defer may write."""
    due = job.get(OVERFLOW_DEFER_FIELD)
    return (
        job.get('state') == 'ready'
        and (job.get('compute_decision') or {}).get('outcome') == 'unattempted'
        and isinstance(due, (int, float))
        and not isinstance(due, bool)
        and due <= now
    )


def defer_privacy_blocked_record(client: Any, namespace: str, segment_id: str, until: float, now: float) -> bool:
    """Move a due, privacy-blocked record_pending row off the drain page until `until`.

    The record drainer's claim is a full job write, so the store flush privacy
    fence refuses it and the row stayed due forever, starving every row behind
    the oldest page. This write is exempt from that fence because it is an
    UPDATE of the existing job document (Firestore refuses an update of a
    missing document, so a purged job is never recreated) that changes
    available_at only. The fence is rechecked here: an allowed row is left to
    the normal claim, and erasure keeps ownership of a blocked one.
    """
    reference = client.collection(f'{namespace}_jobs').document(segment_id)

    @firestore.transactional
    def defer(transaction):
        snapshot = reference.get(transaction=transaction)
        if not snapshot.exists:
            return False
        job = snapshot.to_dict() or {}
        if job.get('state') != 'record_pending' or job.get('available_at', 0) > now:
            return False
        try:
            assert_batch_write_allowed(
                client,
                transaction,
                job['owner_id'],
                conversation_ids=(job['conversation_id'],) if job.get('conversation_id') else (),
                expected_generation=job.get('privacy_generation'),
            )
        except BatchPrivacyBlocked:
            transaction.update(reference, _check_privacy_defer_fields(privacy_defer_update(until)))
            return True
        return False

    deferred = defer(client.transaction())
    if deferred:
        mirror_refresh(namespace, [('jobs', segment_id)])  # A2 shadow: no-op unless shadow mode
    return deferred


def defer_privacy_blocked_overflow(client: Any, namespace: str, segment_id: str, until: float, now: float) -> bool:
    """Move a due, privacy-blocked overflow-stamped ready row out of the overflow pump's scan until `until`.

    The pump's move and its settle are full job writes, so the store flush privacy fence
    refuses both: a blocked owner's stamped rows stayed at the head of the bounded aged_ready
    scan and no unit behind them moved (#27881). The same contract as
    defer_privacy_blocked_record: an UPDATE of the existing job document (a purged job is never
    recreated) that changes overflow_due_at only, after the fence is rechecked in this
    transaction. The row stays ready, unattempted and stamped, so the GPU ring keeps it,
    erasure keeps ownership, and the pump reads it again at `until` if the fence has lifted.
    """
    reference = client.collection(f'{namespace}_jobs').document(segment_id)

    @firestore.transactional
    def defer(transaction):
        snapshot = reference.get(transaction=transaction)
        if not snapshot.exists:
            return False
        job = snapshot.to_dict() or {}
        if not overflow_defer_due(job, now):
            return False
        try:
            assert_batch_write_allowed(
                client,
                transaction,
                job['owner_id'],
                conversation_ids=(job['conversation_id'],) if job.get('conversation_id') else (),
                expected_generation=job.get('privacy_generation'),
            )
        except BatchPrivacyBlocked:
            update = _check_privacy_defer_fields(overflow_privacy_defer_update(until), OVERFLOW_DEFER_FIELD)
            transaction.update(reference, update)
            return True
        return False

    deferred = defer(client.transaction())
    if deferred:
        mirror_refresh(namespace, [('jobs', segment_id)])  # A2 shadow: no-op unless shadow mode
    return deferred
