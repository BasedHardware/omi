"""Restrictive lease revocation for privacy-fenced work, without resurrection."""

from datetime import datetime, timezone
from typing import Any, Iterable
from utils.observability.queue_flow_transaction import track_queue_transaction
from database import batch_pipeline_privacy_queries as queries, batch_pipeline_queue_flow as flow
from google.cloud import firestore
from database.batch_account_authority_schema import account_recording_policy_denies, recording_policy_denies
from database.batch_pipeline_policy import unit_privacy_ids
from database.batch_pipeline_privacy import (
    STRUCTURAL_REASONS,
    BatchPrivacyBlocked,
    BatchPrivacyReason,
    assert_batch_write_allowed,
    privacy_owner_key,
)
from database.batch_pipeline_privacy import _assert_active_account  # pyright: ignore[reportPrivateUsage]
from database.batch_pipeline_shadow_hook import mirror_refresh
from database.batch_privacy_write_authority import job_privacy_conversation_ids

# A provider-STT unit (C8) has no lease to revoke. Every fenced release (provider or GPU) clears
# merge_pending so OrderedMerge stops holding the owner's later captures behind it (no purge
# follows every fence).
PROVIDER_STATES = frozenset({'provider_pending', 'provider_running', 'vendor_held'})


def awaits_link(job: dict, error: BatchPrivacyBlocked) -> bool:
    """A vendor unit waits for a broken merge link, which may be repaired. Every other fence ends it."""
    return job.get('state') in PROVIDER_STATES and error.reason in STRUCTURAL_REASONS


def quarantine_fenced(client: Any, namespace: str, segment_id: str, now: float) -> bool:
    """Remove only fenced detached leases/retries from recovery scans.

    Rechecks the fence in this transaction. It cannot clear the privacy fence,
    requeue content, change its immutable identity or publish any result.
    D's erasure outbox retains ownership of audio and ordered-log cleanup.
    """
    reference = client.collection(f'{namespace}_jobs').document(segment_id)

    @track_queue_transaction(firestore.transactional)
    def revoke(transaction):
        job = reference.get(transaction=transaction).to_dict() or {}
        if job.get('state') not in {'leased', 'retry', 'allowance_held'} | PROVIDER_STATES:
            return False
        try:
            assert_batch_write_allowed(
                client,
                transaction,
                job['owner_id'],
                conversation_ids=unit_privacy_ids(job),
                expected_generation=job.get('privacy_generation'),
            )
        except BatchPrivacyBlocked as error:
            if awaits_link(job, error):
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


def deleted_head_update(now: float, reason: BatchPrivacyReason = BatchPrivacyReason.CONVERSATION_DELETED) -> dict:
    """The terminal fields of a retired ready FIFO head (SCA-9622)."""
    return {
        'state': 'privacy_blocked',
        'token': '',
        'lease_until': 0.0,
        'merge_pending': False,
        'next': '',
        'privacy_blocked_at': now,
        'privacy_blocked_reason': reason.value,
    }


def retirable_head_reason(client: Any, transaction: Any, job: dict) -> BatchPrivacyReason | None:
    """The refusal that retires ``job`` as a dead head, or None to keep it parked.

    Two refusals never clear while the unit waits, so its head would block the owner forever:
    - ``conversation_deleted``: the owner deleted the conversation (any cloud sync setting).
    - ``recording_privacy_changed`` while the owner's cloud sync is off now: a ``batch_live_v1``
      recording the owner opted out of keeping (David, 2026-12-17, SCA-9622: erase these heads,
      transcribe the units behind them).
    Pending account deletion, privacy holds, a generation change and a recording-policy refusal
    of a sync-on owner keep the head parked.
    """
    try:
        assert_batch_write_allowed(
            client,
            transaction,
            job['owner_id'],
            conversation_ids=job_privacy_conversation_ids(job),
            expected_generation=job.get('privacy_generation'),
        )
    except BatchPrivacyBlocked as error:
        reason = error.reason
    else:
        return None
    if reason == BatchPrivacyReason.CONVERSATION_DELETED:
        return reason
    if reason != BatchPrivacyReason.RECORDING_PRIVACY_CHANGED:
        return None
    user = client.collection('users').document(job['owner_id']).get(transaction=transaction)
    return reason if user.exists and account_recording_policy_denies(user.to_dict() or {}) else None


def retire_deleted_conversation_head(client: Any, namespace: str, segment_id: str, now: float) -> str | None:
    """Unlink a dead ready FIFO head and make it terminal ``privacy_blocked``; return the reason.

    The scheduler only rotates past a privacy-refused head, so every unit behind one waited
    forever (SCA-9622). Preconditions are re-read in this transaction: still ``ready``, no lease,
    still its queue's head, and the fence still refuses it for a retirable reason
    (``retirable_head_reason``). The unlink is the conversation purge's own (``detach_job``);
    erasure of the row and its objects stays with the conversation purge or the recording-policy
    late sweep, as for every other fenced unit. A second caller finds the head moved and writes
    nothing (None).
    """
    from database.batch_pipeline_detach import detach_job

    reference = client.collection(f'{namespace}_jobs').document(segment_id)
    touched: list[tuple[str, str]] = []

    @track_queue_transaction(firestore.transactional)
    def retire(transaction):
        touched.clear()
        job = reference.get(transaction=transaction).to_dict() or {}
        if job.get('state') != 'ready' or job.get('token'):
            return None
        queue_key = f"{job['priority']}_{job['owner_key']}"
        queue = client.collection(f'{namespace}_queues').document(queue_key).get(transaction=transaction)
        if (queue.to_dict() or {}).get('head') != segment_id:
            return None
        reason = retirable_head_reason(client, transaction, job)
        if reason is None:
            return None
        update = deleted_head_update(now, reason)
        flow.stage_job(transaction, job, {**job, **update})
        touched.extend(detach_job(client, namespace, segment_id, job, transaction))
        transaction.update(reference, update)
        touched.append(('jobs', segment_id))
        return reason.value

    retired = retire(client.transaction())
    if retired:
        mirror_refresh(namespace, touched)  # A2 shadow: no-op unless shadow mode
    return retired


def _recording_of(job: dict) -> str | None:
    """The recording a unit was cut from while it was live, None for a unit of no recording."""
    return job.get('conversation_id') if (job.get('projection_binding') or {}).get('record_origin') else None


def retire_deleted_held_units(
    client: Any, namespace: str, uid: str, conversation_id: str, segment_ids: Iterable[str], now: float
) -> int:
    """Close the held units of a recording whose owner deleted what they cover; return how many.

    Nothing else releases such a hold, so the units would stay ``allowance_held`` forever. They become
    ``conversation_deleted`` dead heads, never owner-cancelled and never linked to a replay conversation. Once the
    recording itself is deleted, ``Store.run`` refuses any write for it, so like the retirement above this one only
    makes rows terminal and runs beside the store. The account's own erasure owns the units of a deleted account.

    Their staged sound is asked to go in the same transaction: a purge of the conversation finds the units by their
    recording, and that may live on or may have been purged before. The artifact cleanup erases it with its next pass,
    or once a legal hold ends.
    """
    return _close_held_units(client, namespace, uid, segment_ids, deleted_head_update(now), {conversation_id})


def stage_held_release(
    transaction: Any,
    client: Any,
    namespace: str,
    uid: str,
    conversation_id: str,
    segment_ids: Iterable[str],
    update: dict,
    recording: dict,
) -> list[tuple[str, str]]:
    """Close the held units whose text this transaction stores in a conversation of its own; return their rows.

    All or none: if one of them is no longer held, nothing is staged and the caller refuses the whole write. ``update``
    is what the store writes for a joined recording. It refuses any write for one that is erased, so this runs beside it
    and asks what the store would: raises ``BatchPrivacyBlocked`` when the account or the ``recording`` allows no text.
    Nothing may be read after this in the transaction.
    """
    keys = set(segment_ids)
    held, hold = _read_held_units(transaction, client, namespace, uid, keys, {conversation_id, None})
    if len(held) != len(keys):
        return []
    owner: list[Any] = []
    for generation in {job.get('privacy_generation') for _, job in held}:
        assert_batch_write_allowed(
            client, transaction, uid, expected_generation=generation, live_user_out=owner, live=True
        )
    if recording_policy_denies(recording, not account_recording_policy_denies(owner[0].to_dict() or {})):
        raise BatchPrivacyBlocked(BatchPrivacyReason.RECORDING_PRIVACY_CHANGED.value)
    return _stage_closed(transaction, held, hold, update)


def _close_held_units(
    client: Any, namespace: str, uid: str, segment_ids: Iterable[str], update: dict, recordings: set[str | None]
) -> int:
    """Make held units terminal, lower their owner's count and have their sound erased. ``recordings``: whose units,
    None for those of none."""

    @track_queue_transaction(firestore.transactional)
    def retire(transaction):
        try:
            _assert_active_account(client.collection('account_deletions').document(uid).get(transaction=transaction))
        except BatchPrivacyBlocked:
            return []
        held, hold = _read_held_units(transaction, client, namespace, uid, segment_ids, recordings)
        sound = [
            row for reference, job in held for row in _own_sound(transaction, client, namespace, reference.id, job)
        ]
        closed = _stage_closed(transaction, held, hold, update)
        due = datetime.fromtimestamp(update['privacy_blocked_at'], timezone.utc)
        request = {'erasure_requested': True, 'cleanup_after': due, 'expires_at': firestore.DELETE_FIELD}
        for artifact in sound:
            transaction.update(artifact.reference, request)
        return [*closed, *(('artifacts', artifact.id) for artifact in sound)]

    touched = retire(client.transaction())
    if touched:
        mirror_refresh(namespace, touched)  # A2 shadow: no-op unless shadow mode
    return sum(table == 'jobs' for table, _ in touched)


def _own_sound(transaction: Any, client: Any, namespace: str, segment_id: str, job: dict) -> list[Any]:
    """The unit's stored objects. A native record's audio row only lists parts of the recording's own sound."""
    native = (job.get('projection_binding') or {}).get('native_record')
    rows = [(row, row.to_dict() or {}) for row in queries.segment_artifacts(client, namespace, segment_id, transaction)]
    return [
        row
        for row, data in rows
        if data.get('owner_id') == job['owner_id'] and data.get('uri') and not (native and data.get('kind') == 'audio')
    ]


def _read_held_units(
    transaction: Any, client: Any, namespace: str, uid: str, segment_ids: Iterable[str], recordings: set[str | None]
) -> tuple[list[tuple[Any, dict]], Any]:
    jobs = client.collection(f'{namespace}_jobs')
    held = []
    for snapshot in client.get_all([jobs.document(key) for key in segment_ids], transaction=transaction):
        job = snapshot.to_dict() or {}
        if (
            job.get('owner_id') == uid
            and job.get('state') == 'allowance_held'
            and not job.get('local_replay_conversation_id')
            and _recording_of(job) in recordings
        ):
            held.append((snapshot.reference, job))
    holds = client.collection(f'{namespace}_allowance_holds')
    return held, holds.document(privacy_owner_key(uid)).get(transaction=transaction)


def _stage_closed(transaction: Any, held: list[tuple[Any, dict]], hold: Any, update: dict) -> list[tuple[str, str]]:
    for reference, job in held:
        flow.stage_job(transaction, job, {**job, **update})
        transaction.update(reference, update)
    if held and hold.exists:
        left = max(0, int((hold.to_dict() or {}).get('held_count') or 0) - len(held))
        transaction.update(hold.reference, {'held_count': left, 'active': left > 0})
    return [('jobs', reference.id) for reference, _ in held]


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
                conversation_ids=job_privacy_conversation_ids(job),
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
                conversation_ids=job_privacy_conversation_ids(job),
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
