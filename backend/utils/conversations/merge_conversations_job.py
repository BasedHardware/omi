"""Lifecycle-owned durable merge coordinator; reconciliation survives mode-off."""

import asyncio
from datetime import datetime, timedelta, timezone
import logging
from typing import Any

from prometheus_client import Counter

from database import conversation_finalization_jobs
from database import conversation_merge_jobs as store, conversation_merge_policy, kept_originals, legal_holds
from database import conversation_tombstones, merge_bridge_retry, merge_cleanup, merged_sources, raw_live_routes
from database.listen_audio_writers import REVISIONS
from models.finalization_owner import python_owns_finalization
from utils.conversations import merge_steps
from utils.executors import db_executor, lifecycle_executor, run_blocking, start_background_task
from utils.observability.fallback import record_fallback
from utils.other import storage
from config.audio_outbox import HOLD_SECONDS
from config.record_wal_storage import raw_live_regional_bucket

logger = logging.getLogger(__name__)

# This only limits queue retries. A late storage thread can outlive the wait budget.
# Exhaustion releases the merge claim without copying or deleting the originals.
LAST_WRITE_SECONDS = 60
AUDIO_WAIT = timedelta(seconds=HOLD_SECONDS + LAST_WRITE_SECONDS)
AUDIO_WAIT_STEP = timedelta(seconds=30)


# ``held``: the sources stay claimed until a person decides. ``target_kept``: they are back, and a merged row was left.
NEEDS_PERSON = Counter('omi_conversation_merge_needs_person_total', 'Stopped merges only a person can end', ['outcome'])
# Start both series at zero so the first event counts as an increase.
_PERSON_COUNTERS = {
    'held': NEEDS_PERSON.labels(outcome='held'),
    'target_kept': NEEDS_PERSON.labels(outcome='target_kept'),
}


class MergeLeaseLost(RuntimeError):
    pass


def admit(uid: str, conversation_ids: list[str], reprocess: bool, *, firestore_client: Any = None) -> dict | None:
    return store.admit(
        uid, conversation_ids, reprocess, firestore_client=firestore_client, resolve_bridge=_resolve_bridge
    )


def _resolve_bridge(client, uid, retry):
    # The lifecycle module owns this coordinator and imports the merge implementation lazily.
    from utils.conversations.merge_conversations import copy_sync_bridge_audio

    actions = retry.actions
    empty = {key for key, action in actions.items() if not action['copy']}
    if empty and not storage.bridge_audio_absent(uid, empty):
        return False
    for donor_id, action in actions.items():
        if action['copy']:
            if not store.replay_allowed(client, uid, retry, donor_id):
                return False
            copy_sync_bridge_audio(uid, donor_id, action['survivor'])
    return True


def get_status(uid: str, job_id: str) -> dict | None:
    job = conversation_finalization_jobs.get_finalization_job(job_id)
    if not job or job.get('kind') != store.KIND or job.get('uid') != uid:
        return None
    # Firestore TTL deletion can lag the retention deadline.
    expires_at = job.get('expires_at')
    if expires_at is not None and expires_at <= datetime.now(timezone.utc):
        return None

    # Go records rollbacks as completed. Python records rollbacks and holds as dead_letter.
    if job.get('phase') in ('rolled_back', store.HELD):
        state = outcome = job['phase']
    elif job['status'] == 'completed':
        state, outcome = 'completed', 'success'
    elif job['status'] in ('dead_letter', merge_cleanup.OWED):
        state, outcome = 'dead_letter', 'failed'
    else:
        state = 'queued' if job['status'] == 'queued' else 'running'
        outcome = 'unknown'
    return {
        'job_id': job_id,
        'state': state,
        'terminal': outcome != 'unknown',
        'outcome': outcome,
        'failure_code': job.get('failure_code'),
        'source_conversation_ids': job['conversation_ids'],
        'merged_conversation_id': job['merge_target_id'],
        'updated_at': job.get('updated_at'),
        'settled_at': job.get('settled_at'),
    }


def checkpoint(job_id: str, epoch: int, phase: str | None = None) -> None:
    if not store.renew(job_id, epoch, phase=phase):
        raise MergeLeaseLost('merge lease is no longer current')


def enforces_audio(job: dict) -> bool:
    """Keep the mode selected at admission through retries and sealed cleanup."""
    return REVISIONS in job


def regional_pack_paths(uid: str, cid: str, *, before_copy: bool) -> set[str]:
    """Keep checking pending reservations across regional routing rollback."""
    routes = raw_live_routes.committed_and_pending_routes(uid, cid, limit=10001, timeout=10)
    if len(routes) > 10000:
        raise RuntimeError('source audio inventory exceeds merge budget')
    if (routes and not raw_live_regional_bucket()) or any(not row.get('receipt') for row in routes):
        if before_copy:
            raise conversation_merge_policy.UploadPending('regional audio upload pending')
        raise RuntimeError('source audio changed during merge')
    return {row['path'] for row in routes}


def _report_wait(job: dict, outcome: str) -> None:
    """One line for each merge that waited for audio, when it ends."""
    if started := job.get('audio_wait_started_at'):
        seconds = (datetime.now(timezone.utc) - started).total_seconds()
        logger.warning('event=conversation_merge_audio_wait outcome=%s seconds=%.0f', outcome, seconds)


def _wait_for_audio(job: dict) -> str:
    """Run this merge again shortly, or stop it. Its sources and their audio are kept either way."""
    from utils.cloud_tasks import enqueue_listen_finalization_job

    waiting = store.wait_for_audio(job['job_id'], job['lease_epoch'], delay=AUDIO_WAIT_STEP, limit=AUDIO_WAIT)
    if waiting is None:
        _report_wait(job, 'stopped')
        return 'recovery_pending'
    try:
        enqueue_listen_finalization_job(
            job['job_id'], waiting['dispatch_generation'], schedule_at=int(waiting['run_at'].timestamp())
        )
    except Exception as error:
        merge_steps.report(error, 'recovery_pending')
        _report_wait(waiting, 'not_queued')
        return 'recovery_pending'
    return 'waiting_for_audio'


async def run(job_id: str, generation: int | None = None) -> str:
    job = await run_blocking(db_executor, store.claim, job_id, generation=generation)
    if job is None:
        return 'fenced'
    if job.get('account_pending_deletion'):
        return 'account_pending_deletion'
    epoch = job['lease_epoch']
    stop = asyncio.Event()

    async def renew() -> None:
        while True:
            try:
                await asyncio.wait_for(stop.wait(), timeout=30)
                return
            except asyncio.TimeoutError:
                if not await run_blocking(db_executor, store.renew, job_id, epoch):
                    return

    heartbeat = start_background_task(renew(), name='merge_job_lease')
    try:
        from utils.conversations.merge_conversations import perform_merge_async

        if job.get('phase') == 'source_cleanup':
            try:
                completed = await run_blocking(lifecycle_executor(job['uid']), resume_source_cleanup, job)
            except Exception as error:
                if job['attempt_count'] < 5:
                    raise
                reason = 'error'
                if isinstance(error, conversation_tombstones.CleanupRefused):
                    reason = error.reason
                elif isinstance(error, conversation_tombstones.SourcesUndecided):
                    reason = 'refused_merge'
                return await run_blocking(db_executor, reconcile, job_id, owner_epoch=epoch, reason=reason)
        else:
            completed = await run_blocking(
                lifecycle_executor(job['uid']),
                perform_merge_async,
                job['uid'],
                job['conversation_ids'],
                reprocess=job['reprocess'],
                merge_job_id=job_id,
                merge_lease_epoch=epoch,
                merge_target_id=job['merge_target_id'],
                enforce_audio=enforces_audio(job),
                **({'empty_donors': set(job[merge_bridge_retry.EMPTY])} if job.get(merge_bridge_retry.EMPTY) else {}),
            )
        _report_wait(job, 'finished' if completed else 'merge_failed')
        if completed:
            if not await run_blocking(db_executor, store.finish, job_id, epoch):
                if job['attempt_count'] >= 5:
                    return await run_blocking(db_executor, reconcile, job_id, owner_epoch=epoch)
                return 'fenced'
            if job.get('notify_after_commit'):
                await run_blocking(db_executor, _notify, job, job['merge_target_id'])
            return 'completed'
        return 'recovery_pending'
    except conversation_merge_policy.UploadPending:
        return await run_blocking(db_executor, _wait_for_audio, job)
    finally:
        stop.set()
        await heartbeat


def reconcile(job_id: str, *, owner_epoch: int | None = None, firestore_client: Any = None, reason='error') -> str:
    """Recover an expired job, or one whose current worker passes its own ``owner_epoch`` to give up early."""
    job = store.begin_recovery(job_id, owner_epoch=owner_epoch, firestore_client=firestore_client, reason=reason)
    if job is None:
        return 'fenced'
    if job.get('account_pending_deletion'):
        return 'account_pending_deletion'
    if job['recovery'] == merge_cleanup.OWED:
        merge_cleanup.OUTCOMES.labels(job['cleanup_result']).inc()
        if job['first_review']:
            merge_cleanup.OUTCOMES.labels(job['cleanup_reason']).inc()
            if job['cleanup_result'] == 'live':
                _notify(job, job['result_id'])
        return merge_cleanup.OWED
    if job['recovery'] == 'resume_cleanup':
        from utils.cloud_tasks import enqueue_listen_finalization_job

        enqueue_listen_finalization_job(job_id, job['dispatch_generation'])
        return 'cleanup_requeued'
    if job['recovery'] == 'manual':
        record_fallback(
            component='other',
            from_mode='conversation_merge',
            to_mode='manual_recovery',
            reason='other',
            outcome='degraded',
        )
        return 'manual_recovery'
    # Never release sources before provisional target retraction succeeds.
    from utils.conversations.merge_conversations import cleanup_failed_merge_target

    client = store.client_for(firestore_client)
    target = (
        client.collection('users').document(job['uid']).collection('conversations').document(job['merge_target_id'])
    )
    snapshot = target.get()
    row = snapshot.to_dict() or {}
    deleted = _deleted_card(client, job, row if snapshot.exists else None)
    if deleted is None:
        return _hold(job, firestore_client)
    if not deleted and snapshot.exists and python_owns_finalization(row):
        # A listen connection can record under any ID its client names, also this one.
        claim = store.TargetClaim(job_id)
        if not claim.mark(client, job):
            # The originals come back. The row and its sound stay for a person to look at.
            closed = store.finish_recovery(
                job_id, job['lease_epoch'], failure_code='merge_target_unproven', firestore_client=firestore_client
            )
            if closed:
                _needs_a_person('target_kept')
            return 'target_kept' if closed else 'fenced'
        # Keep the memory retraction's gate through the last delete. An owner's erasure or another
        # recovery must not remove the marked row and free its ID while these calls are still running.
        with legal_holds.destructive_operation_gate(job['uid'], firestore_client=client):
            claim.check(client, None, job['uid'], target.id, target.get().to_dict() or {})
            if not cleanup_failed_merge_target(job['uid'], target.id, job['conversation_ids'], claim=claim):
                return 'cleanup_pending'
    if deleted:
        if not store.owner_deleted_card(job_id, job['lease_epoch'], firestore_client=firestore_client):
            return 'fenced'
        _delete_sources(job)
    return (
        'rolled_back'
        if store.finish_recovery(job_id, job['lease_epoch'], firestore_client=firestore_client)
        else 'fenced'
    )


def _deleted_card(client: Any, job: dict, row: dict | None) -> bool | None:
    """Whether the owner deleted this job's merged card. None if the deleted recording with its ID may be another one.

    The mark takes the job's ID from the row it hides, so the proof outlives the row. A mark from an older version
    has no job ID, and nothing else in it names the job.
    """
    owner, target, name = job['uid'], job['merge_target_id'], conversation_merge_policy.TARGET_JOB
    if isinstance(job.get(store.CARD_DELETED), bool):  # Proven by an earlier try, or decided by a person.
        return job[store.CARD_DELETED]
    mark = conversation_tombstones.deletion_of(client, owner, target)
    if mark is None:
        return False
    proven = mark.get(name) == job['job_id'] and (row is None or row.get(name) == job['job_id'])
    return True if proven and not store.listen_session(client, owner, target) else None


def _hold(job: dict, firestore_client: Any) -> str:
    """Neither delete the originals nor bring back speech the owner may have deleted."""
    held = store.finish_recovery(
        job['job_id'],
        job['lease_epoch'],
        failure_code='merge_deletion_unproven',
        hold=True,
        firestore_client=firestore_client,
    )
    if held:
        _needs_a_person('held')
    return 'manual_recovery' if held else 'fenced'


def remind(job_id: str, *, firestore_client: Any = None) -> str:
    """Count a held merge again each day, so that its alert goes on until a person has ended it."""
    if store.claim_reminder(job_id, firestore_client=firestore_client):
        _needs_a_person('held')
    return 'manual_recovery'


def _needs_a_person(outcome: str) -> None:
    _PERSON_COUNTERS[outcome].inc()
    record_fallback(
        component='other', from_mode='conversation_merge', to_mode='manual_recovery', reason='other', outcome='degraded'
    )
    logger.warning('event=conversation_merge outcome=%s reason=not_proven_ours', outcome)


def clean_leftovers(job_id: str, *, firestore_client: Any = None) -> str:
    from utils.conversations import merge_leftovers

    return merge_leftovers.clean(job_id, firestore_client=firestore_client)


def _owner_deleted(owner: str, target: str) -> bool:
    """The owner deleted this merged card. Another merge can remove it too, but its mark names the card that took it in."""
    return conversation_tombstones.is_deleted(owner, target) and not conversation_tombstones.marked_by_merge(
        owner, target
    )


def _delete_sources(job: dict, *, sealed: bool = False) -> None:
    """The owner deleted the merged card. Its sources hold the same speech and go with it."""
    from database import conversations

    owner, target = job['uid'], job['merge_target_id']
    for cid in job['conversation_ids']:
        if sealed:
            checkpoint(job['job_id'], job['lease_epoch'])
        # Raw: the erasure of a source that an earlier try deleted can already have taken its transcript.
        source = conversations.get_conversation_raw_snapshot(owner, cid)
        if source is None:
            continue
        bound = source.get('merge_job_id') == job['job_id']
        if sealed and not (bound and source.get('transcript_corrections_moved_to') == target):
            raise MergeLeaseLost('merge source binding changed; retain it')
        redirected = source.get('deleted') and source.get('sync_merged_into') == target and 'status' not in source
        if bound and not redirected:
            _accept_owner_delete(owner, cid, target)


def _accept_owner_delete(owner: str, cid: str, target: str) -> None:
    """The delete a user's request makes, also under a legal hold: hidden now, erased by the runner.

    It covers what the delete of the merged card covers. Where that is not known, only the conversation goes.
    """
    scope = conversation_tombstones.owner_scope(owner, target)
    if scope is None:
        logger.warning('event=conversation_merge outcome=source_delete_scope_unknown')
    _accept_as_far(owner, cid, target, scope)
    # A repeated delete can have widened the card's record meanwhile, and looked at this source too early.
    if (now := conversation_tombstones.owner_scope(owner, target)) not in (scope, None):
        _accept_as_far(owner, cid, target, now)


def _accept_as_far(owner: str, cid: str, target: str, scope: Any) -> None:
    from database import conversation_tombstones
    from database.legal_holds import LegalHoldActive

    covers: dict[str, Any] = {
        'owes': scope or conversation_tombstones.DeleteScope.CONVERSATION,
        'follows': () if scope else (target,),  # Its record is all that the source's record can say then.
    }
    try:
        conversation_tombstones.accept_deletion(owner, cid, **covers)
    except LegalHoldActive:
        conversation_tombstones.accept_deletion(owner, cid, legal_hold_deferred=True, **covers)


def resume_source_cleanup(job: dict) -> bool:
    """Replay only sealed source cleanup: no transcription or paid notes call.

    If the owner deleted the merged card meanwhile, its sources go with it.
    """
    from database import conversations, conversations_v3
    from utils.conversations import merge_conversations
    from utils.notification_dispatch import dispatch_merge_completed

    owner, target = job['uid'], job['merge_target_id']
    checkpoint(job['job_id'], job['lease_epoch'])
    if _owner_deleted(owner, target):
        if job.get('attempt_count', 0) >= 5:
            raise MergeLeaseLost('owner deleted the result; retain the sources for review')
        _delete_sources(job, sealed=True)
        return True
    survivor = conversations.get_conversation(owner, target)
    if (
        not survivor
        or survivor.get('deleted')
        or survivor.get('status') == 'merging'
        or survivor.get('sync_merged_into')
    ):
        raise MergeLeaseLost('merge survivor unavailable; retain remaining sources')
    # Inspect the entire set before moving any claims or removing even the first source.
    rows = [
        {**(conversations.get_conversation_raw_snapshot(owner, cid) or {}), 'id': cid}
        for cid in job['conversation_ids']
    ]
    if any(conversation_merge_policy.unsafe_speech(row, transferred_to=target) for row in rows):
        raise conversation_tombstones.CleanupRefused('refused_claims')
    cards = [row for row in rows if row.get('v3_derived') and row.get('merge_job_id') == job['job_id']]
    if cards:
        # The lost worker may have stopped before this. A repeat changes nothing.
        conversations_v3.transfer_claims(owner, cards, survivor, resumed=True)
    for cid in job['conversation_ids']:
        checkpoint(job['job_id'], job['lease_epoch'])
        source = conversations.get_conversation_raw_snapshot(owner, cid)
        if source is None:
            # Its owner can have deleted it before the cleanup came here. That delete can still wait for a link.
            kept_originals.leave(
                storage.get_private_cloud_sync_bucket(),
                owner,
                cid,
                target,
                donors=merged_sources.erased_with(owner, cid),
            )
            continue
        if conversation_merge_policy.unsafe_speech(source, transferred_to=target):
            raise conversation_tombstones.CleanupRefused('refused_claims')
        if source.get('merge_job_id') != job['job_id'] or source.get('transcript_corrections_moved_to') != target:
            raise MergeLeaseLost('merge source binding changed; retain it')
        if source.get('deleted') and source.get('sync_merged_into') == target and 'status' not in source:
            # The prior delivery already replaced this Go-bound source with its redirect.
            continue
        claim = store.CleanupClaim(job['job_id'], job['lease_epoch'], target)
        merge_conversations.delete_merged_source(
            owner, cid, target, **{('merge_claim' if enforces_audio(job) else 'cleanup'): claim}
        )
    if job.get('attempt_count', 0) >= 5:
        job['notify_after_commit'] = True
    else:
        dispatch_merge_completed(owner, target, job['conversation_ids'])
    return True


def _notify(job, result):
    from utils.notification_dispatch import dispatch_merge_completed

    try:
        dispatch_merge_completed(job['uid'], result, job['conversation_ids'])
    except Exception:
        logger.warning('event=merge_source_review outcome=notice_failed')
