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
from database import (
    conversation_tombstones,
    recording_cuts,
    legal_holds,
    listen_audio_writers as writers,
    merge_bridge_retry as bridge_retry,
    merge_cleanup,
    raw_live_routes,
)
from database.conversation_merge_policy import TARGET_JOB, UploadPending, source_has_merge_receipt, unsafe_speech
from database.go_conversation_purge import GO_SESSION_BINDING, follow_merge
from utils.conversations import terminal_settled

COLLECTION = 'conversation_finalization_jobs'
KIND = 'conversation_merge'
LEASE = timedelta(minutes=10)
# On a rolled-back job: copies may still lie under its merged ID (utils/conversations/merge_leftovers.py).
LEFTOVERS = 'leftovers_owed'
LEFTOVERS_SETTLED = 'leftovers_settled_at'
# The phase of a rollback that only a person can end. Its sources stay claimed, and it is counted once a day.
HELD = 'held'
CARD_DELETED = 'card_deleted_by_owner'
REMIND_AFTER = timedelta(days=1)
# A stopped worker can still finish a copy: its task ends after 25 minutes, and one storage call later.
LEFTOVERS_AFTER = timedelta(minutes=30)
logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def client_for(client: Any) -> Any:
    return client if client is not None else get_firestore_client()


def _source(client: Any, uid: str, cid: str) -> Any:
    return client.collection('users').document(uid).collection('conversations').document(cid)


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
        jobs = client.collection(COLLECTION).where(
            filter=firestore.FieldFilter('conversation_ids', 'array_contains', conversation_id)
        )
        merged = any(
            job.get('kind') == KIND
            and job.get('uid') == uid
            and (job.get('status') == 'completed' or job.get('phase') == 'source_cleanup')
            for job in (snapshot.to_dict() or {} for snapshot in jobs.limit(10).stream(timeout=10))
        )
    owner = client.collection('users').document(uid)
    tombstone = owner.collection('deleted_conversations').document(conversation_id)
    return merged and not tombstone.get(timeout=10).exists


MERGE_COPIES = 'sync_bridge_copy_versions'
_COPY_FIELDS = [
    'deleted',
    'sync_merged_into',
    'sync_content_revision',
    'sync_bridge_cleaned_revision',
    'sync_bridge_audio_target',
    GO_SESSION_BINDING,
    'merge_job_id',
    'transcript_corrections_moved_to',
    'smart_merge.role',
    *bridge_retry.FIELDS,
]


def bridge_copy_versions(
    conversations, transaction, sources, retained, *, handoff=None, missing=None
) -> dict[str, dict[str, datetime]] | None:
    """Pin each copy and, at transfer, collect only the redirects this source owns."""
    copies: dict[str, dict[str, datetime]] = {}
    for cid, source in sources.items():
        if cid in retained:
            # WAL publication validates and moves this entire lineage instead of erasing it.
            continue
        try:
            donors = conversation_tombstones.source_list(source.get('sync_merged_from'))
        except conversation_tombstones.ConversationDeleteTargetChanged:
            return None
        lineage = {}
        for donor_id in dict.fromkeys(donors):
            snapshot = conversations.document(donor_id).get(transaction=transaction, field_paths=_COPY_FIELDS)
            donor = snapshot.to_dict() or {}
            revision = donor.get('sync_content_revision')
            # A manual merge copied this Go recording itself. delete_document keeps
            # a redirect with the transfer markers but no automatic bridge receipt.
            manual = (
                donor.get(GO_SESSION_BINDING)
                and donor.get('merge_job_id')
                and donor['merge_job_id'] == source.get(TARGET_JOB)
                and donor.get('transcript_corrections_moved_to') == cid
                and donor.get('sync_merged_into') == cid
                and not donor.get('smart_merge')
                and 'sync_bridge_cleaned_revision' not in donor
                and 'sync_bridge_audio_target' not in donor
            )
            copied = (
                type(donor.get('sync_bridge_cleaned_revision')) is int
                and donor['sync_bridge_cleaned_revision'] == revision
                and donor.get('sync_bridge_audio_target') == cid
            )
            pending = missing is not None and not (manual or copied) and bridge_retry.candidate(source, donor, cid)
            if pending and missing is not None:
                if donor_id in missing or (
                    handoff is None
                    and conversations.parent.collection('deleted_conversations')
                    .document(donor_id)
                    .get(transaction=transaction)
                    .exists
                ):
                    return None
                missing[donor_id] = (cid, donor.get('private_cloud_sync_enabled'))
            if (
                not donor.get('deleted')
                or type(revision) is not int
                or revision <= 0
                or not bridge_retry.uploads_drained(donor)
                or not (manual or copied or pending)
                or snapshot.update_time is None
            ):
                return None
            lineage[donor_id] = donor
            # A late append can clear and restore the same target at the same content revision.
            copies.setdefault(cid, {})[donor_id] = snapshot.update_time
        for donor_id, donor in lineage.items():
            try:
                end, _ = follow_merge(donor_id, donor, lambda key: lineage.get(key, {}), stop=cid)
            except conversation_tombstones.MergeDepthExceeded:
                return None
            if end != cid:
                return None
            if handoff is not None:
                if (
                    conversations.parent.collection('deleted_conversations')
                    .document(donor_id)
                    .get(transaction=transaction)
                    .exists
                ):
                    return None
                handoff[donor_id] = donor
    return copies


def replay_allowed(client, uid, retry, donor_id):
    """A previous donor's inventory or copy can take time. Recheck before each replay."""
    owner = client.collection('users').document(uid)
    conversations = owner.collection('conversations')
    action = retry.actions[donor_id]
    cid = action['survivor']

    @firestore.transactional
    def check(tx):
        donor = conversations.document(donor_id).get(transaction=tx, field_paths=_COPY_FIELDS)
        source = conversations.document(cid).get(transaction=tx).to_dict() or {}
        if (
            not donor.exists
            or donor.update_time != retry.versions[cid][donor_id]
            or source.get('status') != 'completed'
            or source.get('deleted')
            or source.get('is_locked')
            or source.get('merge_job_id')
            or donor_id not in (source.get('sync_merged_from') or [])
            or not bridge_retry.drained(source)
            or any(
                owner.collection('deleted_conversations').document(key).get(transaction=tx).exists
                for key in (cid, donor_id)
            )
        ):
            return False
        missing = {donor_id: (cid, donor.to_dict().get('private_cloud_sync_enabled'))}
        return bridge_retry.plan(owner, tx, client, missing, {cid: source}, verified=False) == {donor_id: action}

    return check(client.transaction())


def recordings_intact(owner, transaction, rows, expected_claims=None):
    """Bind the backing documents and their markers to the same commit as admission or transfer."""
    recordings = {}
    for cid, row in rows.items():
        ids = row.get('v3_recording_ids') or []
        if not isinstance(ids, list) or bool(ids) != bool(row.get('v3_derived')):
            return False
        for rid in ids:
            if not isinstance(rid, str) or not rid or '/' in rid or rid in rows:
                return False
            if rid not in recordings:
                ref = owner.collection('conversations').document(rid)
                recording = ref.get(transaction=transaction).to_dict() or {}
                if (
                    recording.get('recording') is not True
                    or recording.get('id', rid) != rid
                    or recording.get('owner_uid', owner.id) != owner.id
                    or any(
                        recording.get(k)
                        for k in (
                            'deleted',
                            'is_locked',
                            'v3_pending',
                            'v3_audio_erased',
                            'v3_audio_purge_pending',
                            'v3_claims_transferred_to',
                        )
                    )
                    or recording_cuts.shows_deletion(recording)
                    or owner.collection('deleted_conversations').document(rid).get(transaction=transaction).exists
                ):
                    return False
                if expected_claims is not None and recording.get('claims') != expected_claims.get(rid):
                    return False
                recordings[rid] = recording
            if not any(
                isinstance(c, dict) and c.get('conversation_id') == cid for c in recordings[rid].get('claims') or []
            ):
                return False
    return expected_claims is None or recordings.keys() == expected_claims.keys()


def admit(
    uid: str, conversation_ids: list[str], reprocess: bool, *, firestore_client: Any = None, resolve_bridge=None
) -> dict | None:
    if not 2 <= len(conversation_ids) <= 100 or len(set(conversation_ids)) != len(conversation_ids):
        raise ValueError('merge requires 2 to 100 distinct sources')
    client = client_for(firestore_client)
    enforce_audio = listen_merge_drain.verified(client)
    job_id = 'merge-' + str(uuid4())
    job_ref = client.collection(COLLECTION).document(job_id)
    refs = [_source(client, uid, cid) for cid in conversation_ids]

    @track_queue_transaction(firestore.transactional)
    def commit(transaction: Any, checked=None) -> dict | bridge_retry.Retry | None:
        deleting = client.collection('account_deletions').document(uid).get(transaction=transaction)
        rows = [ref.get(transaction=transaction).to_dict() or {} for ref in refs]
        if account_deletion_marker_blocks_access(
            marker_exists=deleting.exists, raw_status=(deleting.to_dict() or {}).get('wipe_status')
        ) or any(
            not python_owns_finalization(row)
            or row.get('id', cid) != cid
            or row.get('owner_uid', uid) != uid
            or row.get('status') != 'completed'
            or row.get('deleted')
            or row.get('is_locked')
            or row.get('merge_job_id')
            or not bridge_retry.uploads_drained(row)
            or unsafe_speech(row)
            or source_has_merge_receipt(row)
            for cid, row in zip(conversation_ids, rows)
        ):
            return None
        tombstones = [
            ref.parent.parent.collection('deleted_conversations').document(ref.id).get(transaction=transaction)
            for ref in refs
        ]
        if any(doc.exists for doc in tombstones):
            return None
        inputs = dict(zip(conversation_ids, rows))
        if not recordings_intact(refs[0].parent.parent, transaction, inputs):
            return None
        retained = plan_retention(inputs)
        missing = {} if resolve_bridge is not None else None
        bridge_copies = bridge_copy_versions(refs[0].parent, transaction, inputs, retained, missing=missing)
        if bridge_copies is None:
            return None
        actions = {}
        if missing:
            actions = bridge_retry.plan(
                refs[0].parent.parent, transaction, client, missing, inputs, verified=enforce_audio
            )
            if not actions:
                return None
            if checked is None:
                return bridge_retry.Retry(bridge_copies, actions)
        if checked is not None and not checked.matches(bridge_copies, actions, inputs):
            return None
        # Publishing a copy changes its update_time. Claim in a fresh transaction
        # to pin the committed versions, including any concurrent invalidation.
        if any(action['copy'] for action in actions.values()):
            for donor_id, action in actions.items():
                if action['copy']:
                    transaction.update(
                        refs[0].parent.document(donor_id), {'sync_bridge_audio_target': action['survivor']}
                    )
            return checked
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
        job[bridge_retry.UPLOAD_PINS] = {cid: row.get(bridge_retry.UPLOAD_REVISION, 0) for cid, row in inputs.items()}
        if retained:
            job[MERGE_PLAN_FIELD] = retained
        if actions:
            job[bridge_retry.EMPTY] = actions
        if bridge_copies:
            job[MERGE_COPIES] = bridge_copies
        stage_queue_rows(transaction, 'conversation_finalization', 'in')
        transaction.create(job_ref, job)
        for ref in refs:
            transaction.update(ref, {'status': 'merging', 'merge_job_id': job_id})
        return job | {'job_id': job_id}

    try:
        job = commit(client.transaction())
        if isinstance(job, bridge_retry.Retry):
            try:
                if resolve_bridge is None or not resolve_bridge(client, uid, job):
                    return None
            except Exception as error:
                logger.warning('event=conversation_merge outcome=bridge_deferred cause=%s', type(error).__name__)
                return None
            publication = client.transaction()
            job = commit(publication, job)
            if isinstance(job, bridge_retry.Retry):
                published = job.after_copy(publication.write_results)
                if published is None:
                    return None
                job = commit(client.transaction(), published)
                if isinstance(job, bridge_retry.Retry):
                    return None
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
                    or unsafe_speech(data)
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
        if unsafe_speech(source, transferred_to=self.target):
            raise conversation_tombstones.CleanupRefused("refused_claims")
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
        if row.get('phase') == 'source_cleanup' and row.get('attempt_count', 0) >= 5:
            state, result = merge_cleanup.destination(client, transaction, row['uid'], row['merge_target_id'])
            if state != 'live' or result != row['merge_target_id']:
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


def begin_recovery(
    job_id: str, *, owner_epoch: int | None = None, firestore_client: Any = None, reason='error'
) -> dict | None:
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
        if row.get('kind') != KIND:
            return None
        due = row.get('reconcile_after_at')
        expired = isinstance(due, datetime) and due <= now
        if row.get('status') == merge_cleanup.OWED and expired and owner_epoch is None:
            if row.get('phase') == 'source_cleanup' and not row.get(merge_cleanup.DELETED):
                return merge_cleanup.reserve(client, transaction, ref, row, now, row['cleanup_reason'])
            return None
        if row.get('status') not in {'queued', 'leased'}:
            return None
        if not (expired if owner_epoch is None else owned(row, owner_epoch, now)):
            return None
        if row.get('phase') == 'source_cleanup':
            if int(row.get('attempt_count') or 0) >= 5:
                # Only claim() consumes an attempt. Never infer a fifth delivery from a queued row.
                if row.get('status') == 'leased':
                    return merge_cleanup.reserve(client, transaction, ref, row, now, reason)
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


def claimed_elsewhere(client: Any, uid: str, target: str, *, transaction=None) -> bool:
    """Whether a listen connection named this ID, or its owner deleted it. A failed read raises."""
    deleted = client.collection('users').document(uid).collection('deleted_conversations').document(target)
    return listen_session(client, uid, target, transaction=transaction) or deleted.get(transaction=transaction).exists


def listen_session(client: Any, uid: str, target: str, *, transaction=None) -> bool:
    session = client.collection('users').document(uid).collection('recording_sessions').document(target)
    return session.get(transaction=transaction).exists


@dataclass(frozen=True)
class TargetClaim:
    """Lets a rollback delete the merged row only while it is the one its own job created."""

    job_id: str

    def mark(self, client: Any, job: dict) -> bool:
        """Reserve the ID through retraction without recording a delete by the owner."""
        uid, cid = job['uid'], job['merge_target_id']
        target = _source(client, uid, cid)

        @firestore.transactional
        def commit(tx: Any) -> bool:
            current = client.collection(COLLECTION).document(self.job_id).get(transaction=tx).to_dict() or {}
            if (
                current.get('phase') != 'recovering'
                or current.get('lease_epoch') != job['lease_epoch']
                or current['lease_expires_at'] <= _now()
            ):
                return False
            row = target.get(transaction=tx).to_dict() or {}
            if row.get(TARGET_JOB) != self.job_id or not python_owns_finalization(row):
                return False
            if row.get('status') not in {'processing', 'completed'}:
                return False
            if row.get('sync_content_revision') or row.get('sync_batch_session_id'):
                return False
            if row.get('merge_rollback') and row.get('deleted'):
                # Listen can bind a session after seeing the mark, but must roll over to a fresh row.
                marker = client.collection('users').document(uid).collection('deleted_conversations').document(cid)
                return not marker.get(transaction=tx).exists
            if row.get('deleted') or claimed_elsewhere(client, uid, cid, transaction=tx):
                return False
            legal_holds.assert_legal_hold_inactive_transaction(tx, client, uid=uid)
            tx.update(target, {'deleted': True, 'merge_rollback': True})
            return True

        return commit(client.transaction())

    def check(self, client, tx, uid, cid, row):
        if row.get(TARGET_JOB) != self.job_id or not (row.get('merge_rollback') and row.get('deleted')):
            raise RuntimeError('merged row is not proven to belong to this job')


def owner_deleted_card(job_id: str, epoch: int, *, firestore_client: Any = None) -> bool:
    """Record that the owner deleted this job's merged card, before its sources go. A retry may not find the proof."""
    client = client_for(firestore_client)
    ref = client.collection(COLLECTION).document(job_id)

    @firestore.transactional
    def commit(transaction: Any) -> bool:
        row = ref.get(transaction=transaction).to_dict() or {}
        if row.get('phase') != 'recovering' or row.get('lease_epoch') != epoch:
            return False
        transaction.update(ref, {CARD_DELETED: True})
        return True

    return commit(client.transaction())


def _awaiting_erasure(job: dict, job_id: str, target: dict) -> bool:
    """The owner deleted this job's card, but its asynchronous erasure hasn't removed the row yet."""
    return job.get(CARD_DELETED) is True and target.get('deleted') is True and target.get(TARGET_JOB) == job_id


def finish_recovery(
    job_id: str,
    epoch: int,
    *,
    failure_code: str = 'merge_lease_expired',
    hold: bool = False,
    firestore_client: Any = None,
) -> bool:
    """End a rollback. ``hold`` leaves its sources claimed for a person, because their speech may be deleted.

    False without the lease, or if the merged ID was deleted and the job doesn't say yet what that means for its
    sources. They then stay claimed, and the next sweep decides with that mark.
    """

    client = client_for(firestore_client)
    ref = client.collection(COLLECTION).document(job_id)

    @track_queue_transaction(firestore.transactional)
    def commit(transaction: Any) -> bool:
        row = ref.get(transaction=transaction).to_dict() or {}
        if row.get('kind') != KIND or row.get('phase') != 'recovering' or row.get('lease_epoch') != epoch:
            return False
        refs = [_source(client, row['uid'], cid) for cid in row['conversation_ids']]
        sources = [source.get(transaction=transaction).to_dict() or {} for source in refs]
        target = row['merge_target_id']
        if not hold and not isinstance(row.get(CARD_DELETED), bool):
            # Read here, because the owner can delete the card after the caller has looked.
            if conversation_tombstones.deletion_of(client, row['uid'], target, transaction=transaction):
                return False
        snapshot = _source(client, row['uid'], target).get(transaction=transaction)
        unused = (not snapshot.exists or _awaiting_erasure(row, job_id, snapshot.to_dict() or {})) and not any(
            data.get('transcript_corrections_moved_to') == target for data in sources
        )
        now = _now()
        for source, data in zip(refs, sources):
            if hold or data.get('merge_job_id') != job_id:
                continue
            # Another writer may have settled or taken over the source. Only our claim is ours to remove.
            if data.get('status') != 'merging' or not python_owns_finalization(data):
                transaction.update(source, {'merge_job_id': firestore.DELETE_FIELD})
            else:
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
        # While copies are owed or sources held the row doesn't expire: nothing else remembers them.
        if hold:
            after = {'reconcile_after_at': now + REMIND_AFTER}
        elif unused:
            after = {LEFTOVERS: True, 'reconcile_after_at': now + LEFTOVERS_AFTER}
        else:
            after = {'expires_at': now + FINALIZATION_HISTORY_TTL, 'reconcile_after_at': firestore.DELETE_FIELD}
        phase = HELD if hold else 'rolled_back'
        transaction.update(
            ref, dict(status='dead_letter', phase=phase, failure_code=failure_code, updated_at=now, **after)
        )
        return True

    finished = commit(client.transaction())
    if finished:
        stop_quiet_checks_for_job(job_id, firestore_client=client)
    return finished


def claim_reminder(job_id: str, *, firestore_client: Any = None) -> bool:
    client = client_for(firestore_client)
    ref = client.collection(COLLECTION).document(job_id)

    @firestore.transactional
    def commit(transaction: Any) -> bool:
        row = ref.get(transaction=transaction).to_dict() or {}
        now, due = _now(), row.get('reconcile_after_at')
        if row.get('phase') != HELD or not isinstance(due, datetime) or due > now:
            return False
        transaction.update(ref, {'reconcile_after_at': now + REMIND_AFTER})
        return True

    return commit(client.transaction())


def claim_leftovers(job_id: str, *, firestore_client: Any = None) -> dict | None:
    """Take one due cleanup for a lease. A worker that dies leaves it due again."""
    client = client_for(firestore_client)
    ref = client.collection(COLLECTION).document(job_id)

    @firestore.transactional
    def commit(transaction: Any) -> dict | None:
        row = ref.get(transaction=transaction).to_dict() or {}
        now, due = _now(), row.get('reconcile_after_at')
        if row.get('kind') != KIND or not row.get(LEFTOVERS) or not isinstance(due, datetime) or due > now:
            return None
        deleting = client.collection('account_deletions').document(row['uid']).get(transaction=transaction)
        blocked = account_deletion_marker_blocks_access(
            marker_exists=deleting.exists, raw_status=(deleting.to_dict() or {}).get('wipe_status')
        )
        patch = dict(reconcile_after_at=now + LEASE, updated_at=now)
        transaction.update(ref, patch)
        return row | patch | {'job_id': job_id, 'account_pending_deletion': blocked}

    return commit(client.transaction())


def owe_leftovers(job_id: str, since: datetime, until: datetime, *, firestore_client: Any = None) -> bool:
    """Owe the cleanup of a merge that was rolled back from ``since`` and before ``until``, when rollbacks didn't owe it yet."""
    client = client_for(firestore_client)
    ref = client.collection(COLLECTION).document(job_id)

    @firestore.transactional
    def commit(transaction: Any) -> bool:
        row = ref.get(transaction=transaction).to_dict() or {}
        if not unowed(row) or not since <= row['updated_at'] < until:
            return False
        due = row['updated_at'] + LEFTOVERS_AFTER
        transaction.update(ref, {LEFTOVERS: True, 'reconcile_after_at': due, 'expires_at': firestore.DELETE_FIELD})
        return True

    return commit(client.transaction())


def unowed(row: dict) -> bool:
    """A rolled-back merge that no cleanup has looked at or will. One whose merged row was kept isn't one."""
    return (
        row.get('kind') == KIND
        and row.get('phase') == 'rolled_back'
        and row.get('failure_code') != 'merge_target_unproven'
        and not row.get(LEFTOVERS)
        and not row.get(LEFTOVERS_SETTLED)
    )


def leftovers_named_by(job: dict, *, firestore_client: Any = None) -> str | None:
    """What names the merged ID now: ``row`` for a recording, ``other`` for anything else. A failed read raises.

    A mark protects nothing once this job has recorded that its owner deleted this job's own card. That can't be
    undone, and it has erased this sound already. The mark stays for good, so a copy that landed after the erasure
    would otherwise be kept for good too. Any other mark may be another recording's.
    """

    client = client_for(firestore_client)
    uid, target = job['uid'], job['merge_target_id']
    snapshot = _source(client, uid, target).get()
    if snapshot.exists:
        # Every row protects the files. Only a pending erasure needs another check after the row goes.
        return 'other' if _awaiting_erasure(job, job['job_id'], snapshot.to_dict() or {}) else 'row'
    ours = job.get(CARD_DELETED) is True and conversation_tombstones.deletion_of(client, uid, target)
    claimed = listen_session if ours else claimed_elsewhere
    if (
        claimed(client, uid, target)
        or any(
            (_source(client, uid, cid).get().to_dict() or {}).get('transcript_corrections_moved_to') == target
            for cid in job['conversation_ids']
        )
        or raw_live_routes.committed_and_pending_routes(uid, target, limit=1, timeout=10)
    ):
        return 'other'
    return None


def settle_leftovers(
    job: dict, *, retry_in: timedelta | None = None, failed: bool = False, firestore_client: Any = None
) -> bool:
    """End a claimed cleanup, or owe it again after ``retry_in``. Only then may the job row expire."""
    client = client_for(firestore_client)
    ref = client.collection(COLLECTION).document(job['job_id'])

    @firestore.transactional
    def commit(transaction: Any) -> bool:
        row = ref.get(transaction=transaction).to_dict() or {}
        if not row.get(LEFTOVERS) or row.get('reconcile_after_at') != job['reconcile_after_at']:
            return False
        now = _now()
        patch: dict[str, Any]
        if retry_in is None:
            patch = {
                LEFTOVERS: firestore.DELETE_FIELD,
                LEFTOVERS_SETTLED: now,
                'reconcile_after_at': firestore.DELETE_FIELD,
                'expires_at': now + FINALIZATION_HISTORY_TTL,
            }
        else:
            patch = {'reconcile_after_at': now + retry_in}
            if failed:
                patch['leftovers_failures'] = int(row.get('leftovers_failures') or 0) + 1
        transaction.update(ref, patch | {'updated_at': now})
        return True

    return commit(client.transaction())
