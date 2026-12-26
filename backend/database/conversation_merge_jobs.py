"""Atomic merge admission and renewable leases in the finalization outbox.

Lifecycle owns every caller. Source rows carry an exact job binding; an expired
worker cannot restore a source admitted by a newer job. Recovery before source
retraction cleans the provisional target before releasing the source claims.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
from typing import Any
from uuid import uuid4

from database.conversation_finalization_schema import FINALIZATION_HISTORY_TTL
from utils.observability.queue_flow_transaction import stage_queue_rows, track_queue_transaction
from google.cloud import firestore

from models.finalization_owner import python_owns_finalization
from database.quiet_check_retirement import stop_quiet_checks_for_job
from database.account_deletion_policy import account_deletion_marker_blocks_access
from database._client import get_firestore_client
from config import listen_merge_drain
from config.record_wal_duplicate import MERGE_PLAN_FIELD
from database.record_wal_merge import plan_retention, RetainedMergeDeferred
from database import listen_audio_writers as writers
from database.conversation_merge_policy import UploadPending, source_has_merge_receipt
from utils.conversations import terminal_settled

COLLECTION = 'conversation_finalization_jobs'
KIND = 'conversation_merge'
LEASE = timedelta(minutes=10)
logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def client_for(client: Any) -> Any:
    return client if client is not None else get_firestore_client()


def _source(client: Any, uid: str, cid: str) -> Any:
    return client.collection('users').document(uid).collection('conversations').document(cid)


def _merges(client: Any, uid: str, conversation_id: str) -> list[dict[str, Any]]:
    """The merges of this source that passed the point of no return."""
    jobs = client.collection(COLLECTION).where(
        filter=firestore.FieldFilter('conversation_ids', 'array_contains', conversation_id)
    )
    return [
        job
        for job in (snapshot.to_dict() or {} for snapshot in jobs.limit(10).stream(timeout=10))
        if job.get('kind') == KIND
        and job.get('uid') == uid
        and (job.get('status') == 'completed' or job.get('phase') == 'source_cleanup')
    ]


def merge_target(uid: str, conversation_id: str, *, firestore_client: Any = None) -> str | None:
    """The conversation that holds this source's speech once its merge cannot be undone any more, or None."""
    client = client_for(firestore_client)
    source = _source(client, uid, conversation_id).get(field_paths=['merge_job_id'], timeout=10)
    if not source.exists or (source.to_dict() or {}).get('merge_job_id'):
        if merges := _merges(client, uid, conversation_id):
            return merges[0].get('merge_target_id')
    # A conversation joined to the source earlier is on no merge's list. Its marker names the target.
    marker = client.collection('users').document(uid).collection('deleted_conversations').document(conversation_id)
    return (marker.get(field_paths=['sync_merged_into'], timeout=10).to_dict() or {}).get('sync_merged_into')


def merged_away(uid: str, conversation_id: str, *, firestore_client: Any = None) -> bool:
    """Whether a merge, and not its owner, has deleted this source and its audio.

    A merge writes no tombstone for a source, so nothing else refuses audio that arrives afterwards.
    Only a job that reached source cleanup deletes sources. One that was rolled back proves nothing.
    A sync bridge keeps its source row and its audio, and has no ``merge_job_id``.
    """
    client = client_for(firestore_client)
    source = _source(client, uid, conversation_id).get(field_paths=['deleted', 'merge_job_id'], timeout=10)
    if source.exists:
        row = source.to_dict() or {}
        merged = bool(row.get('deleted') and row.get('merge_job_id'))
    else:
        merged = bool(_merges(client, uid, conversation_id))
    owner = client.collection('users').document(uid)
    tombstone = owner.collection('deleted_conversations').document(conversation_id)
    return merged and not tombstone.get(timeout=10).exists


def admit(uid: str, conversation_ids: list[str], reprocess: bool, *, firestore_client: Any = None) -> dict | None:
    if not 2 <= len(conversation_ids) <= 100 or len(set(conversation_ids)) != len(conversation_ids):
        raise ValueError('merge requires 2 to 100 distinct sources')
    client = client_for(firestore_client)
    enforce_audio = listen_merge_drain.verified(client)
    job_id = 'merge-' + str(uuid4())
    job_ref = client.collection(COLLECTION).document(job_id)
    refs = [_source(client, uid, cid) for cid in conversation_ids]

    @track_queue_transaction(firestore.transactional)
    def commit(transaction: Any) -> dict | None:
        deleting = client.collection('account_deletions').document(uid).get(transaction=transaction)
        rows = [ref.get(transaction=transaction).to_dict() or {} for ref in refs]
        if account_deletion_marker_blocks_access(
            marker_exists=deleting.exists, raw_status=(deleting.to_dict() or {}).get('wipe_status')
        ) or any(
            not python_owns_finalization(row)
            or row.get('status') != 'completed'
            or row.get('deleted')
            or row.get('is_locked')
            or row.get('merge_job_id')
            or source_has_merge_receipt(row)
            for row in rows
        ):
            return None
        tombstones = [
            ref.parent.parent.collection('deleted_conversations').document(ref.id).get(transaction=transaction)
            for ref in refs
        ]
        if any(doc.exists for doc in tombstones):
            return None
        # Until a merge has removed all its sources, it still hands their original uploads to its target.
        targets = [((row.get('external_data') or {}).get('merge_metadata') or {}) for row in rows]
        for cid in {cid for merge in targets for cid in merge.get('source_conversation_ids') or []}:
            source = _source(client, uid, cid).get(transaction=transaction).to_dict() or {}
            if source.get('status') == 'merging' and source.get('merge_job_id') and not source.get('deleted'):
                return None
        retained = plan_retention(dict(zip(conversation_ids, rows)))
        now = _now()
        job: dict[str, Any] = dict(
            kind=KIND,
            uid=uid,
            conversation_ids=conversation_ids,
            reprocess=reprocess,
            merge_target_id=str(uuid4()),
            status='queued',
            phase='preparing',
            lease_epoch=0,
            dispatch_generation=1,
            attempt_count=0,
            created_at=now,
            updated_at=now,
            reconcile_after_at=now + LEASE,
        )
        # The claim and all writer revisions belong to the same read set.
        # Already attached writers may settle, but no reconnect can join a claimed source.
        if enforce_audio:
            job[writers.REVISIONS] = {ref.id: row.get(writers.REVISION, 0) for ref, row in zip(refs, rows)}
        if retained:
            job[MERGE_PLAN_FIELD] = retained
        stage_queue_rows(transaction, 'conversation_finalization', 'in')
        transaction.create(job_ref, job)
        for ref in refs:
            transaction.update(ref, {'status': 'merging', 'merge_job_id': job_id})
        return job | {'job_id': job_id}

    try:
        job = commit(client.transaction())
    except RetainedMergeDeferred:
        logger.info('event=conversation_merge outcome=deferred reason=wal_retained_lineage')
        return None
    if job is not None:
        stop_quiet_checks_for_job(job['job_id'], firestore_client=client)
    return job


def claim(job_id: str, *, generation: int | None = None, firestore_client: Any = None) -> dict | None:
    client = client_for(firestore_client)
    ref = client.collection(COLLECTION).document(job_id)

    @firestore.transactional
    def commit(transaction: Any) -> dict | None:
        row = ref.get(transaction=transaction).to_dict() or {}
        if isinstance(row.get('uid'), str):
            deleting = client.collection('account_deletions').document(row['uid']).get(transaction=transaction)
            if account_deletion_marker_blocks_access(
                marker_exists=deleting.exists, raw_status=(deleting.to_dict() or {}).get('wipe_status')
            ):
                return row | {'account_pending_deletion': True}
        if (
            row.get('kind') != KIND
            or row.get('status') != 'queued'
            or (generation is not None and row.get('dispatch_generation') != generation)
        ):
            return None
        now = _now()
        patch = dict(
            status='leased',
            lease_epoch=int(row.get('lease_epoch') or 0) + 1,
            attempt_count=int(row.get('attempt_count') or 0) + 1,
            lease_expires_at=now + LEASE,
            reconcile_after_at=now + LEASE,
            updated_at=now,
        )
        transaction.update(ref, patch)
        return row | patch | {'job_id': job_id}

    return commit(client.transaction())


def owned(job: dict, epoch: int, now: datetime) -> bool:
    return (
        job.get('kind') == KIND
        and job.get('status') == 'leased'
        and job.get('lease_epoch') == epoch
        and job.get('phase') != 'recovering'
        and isinstance(job.get('lease_expires_at'), datetime)
        and job['lease_expires_at'] > now
    )


def renew(job_id: str, epoch: int, *, phase: str | None = None, firestore_client: Any = None) -> bool:
    client = client_for(firestore_client)
    ref = client.collection(COLLECTION).document(job_id)

    @firestore.transactional
    def commit(transaction: Any) -> bool:
        row = ref.get(transaction=transaction).to_dict() or {}
        now = _now()
        if not owned(row, epoch, now):
            return False
        if phase is not None:
            refs = [_source(client, row['uid'], cid) for cid in row['conversation_ids']]
            sources = [source.get(transaction=transaction).to_dict() or {} for source in refs]
            deleting = client.collection('account_deletions').document(row['uid']).get(transaction=transaction)
            tombstones = [
                source.parent.parent.collection('deleted_conversations')
                .document(source.id)
                .get(transaction=transaction)
                for source in refs
            ]
            if (
                account_deletion_marker_blocks_access(
                    marker_exists=deleting.exists, raw_status=(deleting.to_dict() or {}).get('wipe_status')
                )
                or any(doc.exists for doc in tombstones)
                or any(
                    not python_owns_finalization(data)
                    or data.get('merge_job_id') != job_id
                    or data.get('status') != 'merging'
                    or data.get('deleted')
                    or data.get('is_locked')
                    for data in sources
                )
            ):
                return False
            if any(not writers.unchanged(row, ref.id, data) for ref, data in zip(refs, sources)):
                if phase == 'target_started':
                    raise UploadPending('Listen audio writer has not settled')
                return False  # A provisional target already exists. Roll it back.
        patch: dict[str, Any] = dict(lease_expires_at=now + LEASE, reconcile_after_at=now + LEASE, updated_at=now)
        if phase is not None:
            if phase not in {'preparing', 'target_started', 'source_retraction'}:
                raise ValueError('unknown merge phase')
            patch['phase'] = phase
        transaction.update(ref, patch)
        return True

    return commit(client.transaction())


@dataclass(frozen=True)
class CleanupClaim:
    """Carried through both audio removal and the final source document delete."""

    job_id: str
    epoch: int
    target: str

    def check(self, client, tx, uid, cid, source):
        job = client.collection(COLLECTION).document(self.job_id).get(transaction=tx).to_dict() or {}
        if (
            not owned(job, self.epoch, _now())
            or job.get('phase') != 'source_cleanup'
            or job.get('uid') != uid
            or job.get('merge_target_id') != self.target
            or source.get('status') != 'merging'
            or source.get('merge_job_id') != self.job_id
            or source.get('transcript_corrections_moved_to') != self.target
            or not writers.unchanged(job, cid, source)
        ):
            raise RuntimeError('merge source audio claim changed')


def wait_for_audio(job_id: str, epoch: int, *, delay: timedelta, limit: timedelta, firestore_client: Any = None):
    """Queue the same merge again after ``delay``, for at most ``limit`` in total. None once that is used up.

    Sources stay claimed without a running worker. A new generation fences the old delivery. Recovery stays due
    one lease after the next run, so a lost wake rolls back like any other queued merge.
    """
    client = client_for(firestore_client)
    ref = client.collection(COLLECTION).document(job_id)

    @firestore.transactional
    def commit(transaction: Any) -> dict | None:
        row = ref.get(transaction=transaction).to_dict() or {}
        now = _now()
        started = row.get('audio_wait_started_at') or now
        if not owned(row, epoch, now) or row.get('phase') not in ('preparing', 'target_started'):
            return None
        if now + delay > started + limit:
            # Only pre-copy checks raise UploadPending. There is no target to retract.
            tx_epoch = epoch + 1
            transaction.update(ref, dict(phase='recovering', lease_epoch=tx_epoch, reconcile_after_at=now))
            return {'release_epoch': tx_epoch}
        patch = dict(
            status='queued',
            phase='preparing',
            dispatch_generation=int(row.get('dispatch_generation') or 1) + 1,
            # A wait is not a failed attempt; cleanup has its own bounded budget.
            attempt_count=max(0, int(row.get('attempt_count') or 0) - 1),
            audio_wait_started_at=started,
            updated_at=now,
            reconcile_after_at=now + delay + LEASE,
        )
        transaction.update(ref, patch)
        return row | patch | {'job_id': job_id, 'run_at': now + delay}

    result = commit(client.transaction())
    if result and 'release_epoch' in result:
        finish_recovery(job_id, result['release_epoch'], firestore_client=client)
        return None
    return result


def finish(job_id: str, epoch: int, *, firestore_client: Any = None) -> bool:
    client = client_for(firestore_client)
    ref = client.collection(COLLECTION).document(job_id)

    @track_queue_transaction(firestore.transactional)
    def commit(transaction: Any) -> bool:
        row = ref.get(transaction=transaction).to_dict() or {}
        if not owned(row, epoch, _now()):
            return False
        now = _now()
        stage_queue_rows(transaction, 'conversation_finalization', 'done', accepted_at=row.get('created_at'))
        transaction.update(
            ref,
            dict(
                status='completed',
                expires_at=now + FINALIZATION_HISTORY_TTL,
                updated_at=now,
                reconcile_after_at=firestore.DELETE_FIELD,
            ),
        )
        return True

    return commit(client.transaction())


def begin_recovery(job_id: str, *, owner_epoch: int | None = None, firestore_client: Any = None) -> dict | None:
    client = client_for(firestore_client)
    ref = client.collection(COLLECTION).document(job_id)

    @track_queue_transaction(firestore.transactional)
    def commit(transaction: Any) -> dict | None:
        row = ref.get(transaction=transaction).to_dict() or {}
        if isinstance(row.get('uid'), str):
            deleting = client.collection('account_deletions').document(row['uid']).get(transaction=transaction)
            if account_deletion_marker_blocks_access(
                marker_exists=deleting.exists, raw_status=(deleting.to_dict() or {}).get('wipe_status')
            ):
                return row | {'account_pending_deletion': True}
        now = _now()
        if row.get('kind') != KIND or row.get('status') not in {'queued', 'leased'}:
            return None
        due = row.get('reconcile_after_at')
        expired = isinstance(due, datetime) and due <= now
        if not (expired if owner_epoch is None else owned(row, owner_epoch, now)):
            return None
        if row.get('phase') == 'source_cleanup':
            if int(row.get('attempt_count') or 0) >= 5:
                transaction.update(
                    ref,
                    dict(
                        status='dead_letter',
                        expires_at=now + FINALIZATION_HISTORY_TTL,
                        failure_code='merge_cleanup_exhausted',
                        updated_at=now,
                        reconcile_after_at=firestore.DELETE_FIELD,
                    ),
                )
                stage_queue_rows(
                    transaction,
                    'conversation_finalization',
                    'done',
                    accepted_at=row.get('created_at'),
                    disposition='dead_letter',
                )
                stage_queue_rows(transaction, 'finalization_dead_letters', 'parked')
                return row | {'recovery': 'manual', 'job_id': job_id}
            patch = dict(
                status='queued',
                lease_epoch=int(row.get('lease_epoch') or 0) + 1,
                dispatch_generation=int(row.get('dispatch_generation') or 1) + 1,
                updated_at=now,
                reconcile_after_at=now + LEASE,
            )
            transaction.update(ref, patch)
            return row | patch | {'recovery': 'resume_cleanup', 'job_id': job_id}
        epoch = int(row.get('lease_epoch') or 0) + 1
        patch = dict(
            status='leased',
            phase='recovering',
            lease_epoch=epoch,
            reconcile_after_at=now + LEASE,
            lease_expires_at=now + LEASE,
            updated_at=now,
        )
        transaction.update(ref, patch)
        return row | patch | {'job_id': job_id, 'recovery': 'rollback'}

    return commit(client.transaction())


def finish_recovery(job_id: str, epoch: int, *, firestore_client: Any = None) -> bool:
    client = client_for(firestore_client)
    ref = client.collection(COLLECTION).document(job_id)

    @track_queue_transaction(firestore.transactional)
    def commit(transaction: Any) -> bool:
        row = ref.get(transaction=transaction).to_dict() or {}
        if row.get('kind') != KIND or row.get('phase') != 'recovering' or row.get('lease_epoch') != epoch:
            return False
        refs = [_source(client, row['uid'], cid) for cid in row['conversation_ids']]
        sources = [source.get(transaction=transaction).to_dict() or {} for source in refs]
        for source, data in zip(refs, sources):
            if (
                python_owns_finalization(data)
                and data.get('status') == 'merging'
                and data.get('merge_job_id') == job_id
            ):
                from utils.conversations.terminal_relevance import stamp_terminal_decision

                terminal = {**data, 'status': 'completed'}
                stamp_terminal_decision(terminal, path='lifecycle_terminal')
                transaction.update(
                    source,
                    {
                        'status': 'completed',
                        'merge_job_id': firestore.DELETE_FIELD,
                        'relevance_decision': terminal['relevance_decision'],
                        **terminal_settled.settle(data, now=_now(), enabled=terminal_settled.serving(row['uid'])),
                    },
                )
        stage_queue_rows(
            transaction,
            'conversation_finalization',
            'done',
            accepted_at=row.get('created_at'),
            disposition='dead_letter',
        )
        stage_queue_rows(transaction, 'finalization_dead_letters', 'parked')
        transaction.update(
            ref,
            dict(
                status='dead_letter',
                expires_at=_now() + FINALIZATION_HISTORY_TTL,
                phase='rolled_back',
                failure_code='merge_lease_expired',
                updated_at=_now(),
                reconcile_after_at=firestore.DELETE_FIELD,
            ),
        )
        return True

    finished = commit(client.transaction())
    if finished:
        stop_quiet_checks_for_job(job_id, firestore_client=client)
    return finished
