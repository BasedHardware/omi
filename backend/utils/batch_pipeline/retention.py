"""Batch artifact erasure and completion-only retention; no import-time IO.

Object cleanup is due 24h after successful projection. Metadata receipts expire
45d later, matching the existing content-ledger replay window. Pending outboxes
and dead letters have no TTL: accepted audio must not silently expire.
"""

from collections import Counter as Tally
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
import hashlib
import logging
import os
import time
from typing import Any
from urllib.parse import urlsplit

from google.api_core.exceptions import FailedPrecondition, NotFound
from google.cloud import firestore

from config.batch_language_recovery import language_guarded, words_repair_eligible, REPAIR_EPOCH, REPAIR_PROVIDER
from config.firestore_read_levers import lever_enabled
from config.policy import RecoveryPolicy
from config.record_wal_storage import canonical_archive_buckets
from database import rpc_deadline
from database import batch_pipeline_privacy_queries as queries
from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed, privacy_owner_key
from database.batch_privacy_attempt import current_attempt
from database import privacy_check_metrics
from database.batch_pipeline_shadow_hook import mirror_refresh
from database.guarded_scan import GuardedScan
from database.batch_pipeline_staging import (
    RESULT_RESERVATION_OUTCOMES,
    RESULT_RESERVATION_READS,
    ResultReservationUnavailable,
    artifact_id as staging_artifact_id,
    check_result_generation,
    check_result_reservation,
    cleanup_artifact_uri,
    result_uri_generation,
)

from utils.batch_pipeline.upload_policy import UPLOAD_PENDING_SECONDS
from utils.batch_pipeline.voice_centroids import deadline as voice_deadline, FINALIZED_TTL
from utils.audio_cleanup_custody import cleanup_hold_reason
from utils.batch_pipeline.record_wal_erasure import purge_record_wal_owner

ARTIFACT_RETENTION = timedelta(hours=24)
RECEIPT_RETENTION = timedelta(days=45)
HOLD_RECHECK = timedelta(hours=1)
logger = logging.getLogger(__name__)
BATCH_OBJECT_BUCKET_ENV = ('BUCKET_BATCH_PIPELINE', 'BUCKET_TEMPORAL_SYNC_LOCAL')


def batch_object_address(uid: str, uri: str, allowed_buckets: set[str]) -> tuple[str, str, int | None]:
    parsed = urlsplit(uri)
    bucket_name, path = parsed.netloc, parsed.path.lstrip('/')
    wal_original = bucket_name in canonical_archive_buckets() and path.startswith(f'record-wal/{uid}/')
    if (
        parsed.scheme != 'gs'
        or (bucket_name not in allowed_buckets and not wal_original)
        or parsed.query
        or not (
            wal_original
            or path.startswith(
                (
                    f'batch-pipeline/batch_pipeline_prod/owners/{privacy_owner_key(uid)}/',
                    f'batch-pipeline/batch_pipeline_dev/owners/{privacy_owner_key(uid)}/',
                    f'syncing/{uid}/',
                )
            )
        )
        or any(part in {'.', '..'} for part in path.split('/'))
    ):
        raise ValueError('batch object reference outside configured owner storage')
    generation = int(parsed.fragment) if parsed.fragment else None
    return bucket_name, path, generation


def delete_batch_object(
    uid: str, uri: str, *, timeout: float | None = None, storage_client: Any = None, resolve_generation: bool = False
) -> None:
    """Delete only a configured, owner-scoped object; foreign refs fail closed.

    Inside ``rpc_deadline`` (a gate-held unit) the delete is one attempt with
    no SDK retry, bounded by the time left; ``storage_client`` lets such a
    caller reuse a client whose session is bound to that deadline.
    """
    allowed_buckets = {value for name in BATCH_OBJECT_BUCKET_ENV if (value := os.getenv(name, '').strip())}
    bucket_name, path, generation = batch_object_address(uid, uri, allowed_buckets)
    if storage_client is None:
        from utils.other.local_storage import create_storage_client

        storage_client = create_storage_client()
    blob = storage_client.bucket(bucket_name).blob(path, generation=generation)
    left = rpc_deadline.remaining()
    try:
        if resolve_generation and generation is None:
            if timeout is None or left is not None:
                raise ValueError('generation resolution requires a standalone bounded RPC')
            blob.reload(timeout=timeout, retry=None)
            generation = blob.generation
            if not generation:
                raise RuntimeError('object metadata has no generation')
            blob = storage_client.bucket(bucket_name).blob(path, generation=generation)
        if left is not None:
            if left <= 0:
                raise rpc_deadline.RpcDeadlineExceeded('object delete not sent: unit deadline passed')
            # The generation-match default retry runs for 120 s; a gate holder gets one bounded attempt.
            blob.delete(if_generation_match=generation, timeout=min(timeout or left, left), retry=None)
        elif timeout is None:
            blob.delete(if_generation_match=generation)
        else:
            # A caller that bounds the call wants one attempt, not the 120 s generation retry.
            blob.delete(if_generation_match=generation, timeout=timeout, retry=None)
    except NotFound:
        pass


def _register_batch_artifact(
    store: Any,
    uid: str,
    segment_id: str,
    uri: str,
    kind: str,
    expected_generation: int,
    *,
    item: Any = None,
    record_origin: bool | None = None,
    record_lane_owner: str | None = None,
    result_reservation_id: str | None = None,
) -> str:
    """Register BEFORE object upload; rejected late upload must delete its object.

    Caller repeats the privacy guard after storage IO. The pre-upload reference
    remains retryable during any storage/metadata crash, even if the job is gone.
    """
    if kind not in {'audio', 'result', 'results', 'voice_evidence'}:

        raise ValueError('unknown artifact kind')
    artifact_id = hashlib.sha256(f'{segment_id}\0{uri}'.encode()).hexdigest()
    client, namespace = store.client, store.namespace
    reference = client.collection(f'{namespace}_artifacts').document(artifact_id)

    @firestore.transactional
    def register(transaction):
        table = 'shadow_jobs' if getattr(item, 'shadow', False) else 'jobs'
        job = (
            client.collection(f'{namespace}_{table}').document(segment_id).get(transaction=transaction).to_dict() or {}
        )
        shadow = getattr(item, 'shadow', False)
        if shadow and (kind != 'audio' or job.get('shadow') is not True or job.get('state') != 'staging'):
            raise BatchPrivacyBlocked('shadow_artifact_state')
        if shadow and job.get('owner_key') != privacy_owner_key(uid):
            raise BatchPrivacyBlocked('shadow_artifact_owner')
        binding = job.get('projection_binding') or {}
        # Older admitted jobs carry the same origin in their immutable binding.
        origin = job.get('record_origin')
        if origin is None:
            origin = binding.get('record_origin', False) if binding else record_origin
        if record_origin is True or binding.get('record_origin') or binding.get('native_record'):
            origin = True
        lane = job.get('record_lane_owner') or record_lane_owner
        if lane is None and origin is True:
            if binding.get('native_record') is True and not binding.get('partial_record'):
                lane = 'batch_live_v1'
            elif (binding and not binding.get('native_record')) or (not job and record_origin is True):
                lane = 'batch_sync_v1'
        voice_write = kind == 'voice_evidence'
        projected_ids = []
        voice_due = None
        if voice_write:
            result = (
                client.collection(f'{namespace}_results').document(segment_id).get(transaction=transaction).to_dict()
                or {}
            )
            receipts = list((result.get('projection_parts') or {}).values()) or [result.get('projection') or {}]
            projected_ids = [
                r['conversation_id']
                for r in receipts
                if r.get('conversation_id') and (r.get('speaker_scope') or '').startswith('final:batch:')
            ]
            if (
                not projected_ids
                or binding.get('private_cloud_sync_enabled') is not False
                or item is None
                or datetime.now(timezone.utc).timestamp() + UPLOAD_PENDING_SECONDS >= voice_deadline(item.capture_at)
            ):
                raise PermissionError('voice evidence requires current sync-off batch projection')
            voice_due = datetime.fromtimestamp(voice_deadline(item.capture_at), timezone.utc)
            if result.get('expires_at'):
                voice_due = min(voice_due, result['expires_at'] - RECEIPT_RETENTION + timedelta(seconds=FINALIZED_TTL))
            if datetime.now(timezone.utc) + timedelta(seconds=UPLOAD_PENDING_SECONDS) >= voice_due:
                raise PermissionError('voice evidence upload cannot finish within retention window')
        conversation_ids = (
            [
                value
                for value in (
                    job.get('conversation_id'),
                    job.get('capture_source_conversation_id'),
                    getattr(item, 'capture_source_conversation_id', None),
                    binding.get('target_conversation_id'),
                    getattr(item, 'conversation_id', None),
                )
                if value
            ]
            + projected_ids
            + list(getattr(item, 'source_conversation_ids', ()) or job.get('source_conversation_ids') or [])
        )
        assert_batch_write_allowed(
            client, transaction, uid, conversation_ids=conversation_ids, expected_generation=expected_generation
        )
        recovery = job.get('recovery') or {}
        recovery_write = (
            job.get('state') == 'quarantined'
            and job.get('recovery_state') == 'running'
            and recovery.get('privacy_generation') == expected_generation
            and bool(recovery.get('token'))
            and uri.endswith(f"/{recovery['token']}.enc")
        )
        disposition = job.get('silence_disposition') or {}
        from config.batch_pipeline import empty_asr_disposition_enabled

        disposition_write = (
            empty_asr_disposition_enabled()
            and job.get('state') in {'quarantined', 'quarantine_parked'}
            and job.get('recovery_state') in {'held', 'failed_held', 'parked'}
            and disposition.get('state') == 'prepared'
            and disposition.get('privacy_generation') == expected_generation
            and bool(disposition.get('token'))
            and uri.endswith(f"/{disposition['token']}.enc")
        )
        policy = RecoveryPolicy.from_dict((job.get('policy_parts') or {}).get('recovery', {}))
        terminal = job.get('terminal_disposition') or {}
        terminal_write = (
            policy.terminal_empty_disposition
            and job.get('state') == 'quarantined'
            and job.get('recovery_state') in {'held', 'failed_held'}
            and terminal.get('state') == 'prepared'
            and terminal.get('privacy_generation') == expected_generation
            and bool(terminal.get('token'))
            and uri.endswith(f"/{terminal['token']}.enc")
        )
        # C8: the provider stage persists its one paid result under the intent minted by the
        # provider_pending -> provider_running CAS (utils/batch_pipeline/provider_stt.py).
        intent = job.get('provider_intent') or {}
        provider_write = (
            job.get('state') == 'provider_running'
            and intent.get('privacy_generation') == expected_generation
            and bool(intent.get('token'))
            and uri.endswith(f"/{intent['token']}.enc")
        )
        redrive = job.get('speech_redrive') or {}
        redrive_write = (
            (
                (policy.speech_empty_multilingual and redrive.get('paid_epoch') == 2)
                or (
                    policy.recovery_enabled
                    and redrive.get('paid_epoch') == REPAIR_EPOCH
                    and redrive.get('provider') == REPAIR_PROVIDER
                    and words_repair_eligible(job)
                )
                or (
                    policy.recovery_enabled
                    and language_guarded(job)
                    and recovery.get('provider') == 'modulate'
                    and redrive.get('paid_epoch') == 3
                    and redrive.get('provider') == 'soniox'
                )
            )
            and job.get('state') == 'quarantined'
            and job.get('recovery_state') in {'held', 'failed_held'}
            and redrive.get('state') == 'running'
            and redrive.get('privacy_generation') == expected_generation
            and bool(redrive.get('token'))
            and uri.endswith(f"/{redrive['token']}.enc")
        )
        source_alias_write = False
        if not job and getattr(item, 'source_alias_of', None):
            from database.batch_pipeline_source_reuse import current
            from database.batch_pipeline_store import FirestoreTransaction

            candidate = current(
                FirestoreTransaction(client, namespace, transaction), item, time.time(), expected=item.source_alias_of
            )
            source_alias_write = candidate is not None
        if (
            kind != 'audio'
            and job.get('state') != 'leased'
            and not recovery_write
            and not provider_write
            and not disposition_write
            and not redrive_write
            and not terminal_write
            and not voice_write
            and not source_alias_write
        ):
            raise BatchPrivacyBlocked('result_lease_lost')
        if job and not shadow and job.get('owner_id') != uid:
            raise ValueError('artifact owner mismatch')
        if not job and (item is None or item.owner_id != uid or kind != 'audio' and not source_alias_write):
            raise ValueError('result requires an existing owner job')
        existing = reference.get(transaction=transaction)
        if not existing.exists:
            transaction.create(
                reference,
                {
                    'owner_key': privacy_owner_key(uid),
                    'owner_id': uid,
                    'segment_id': segment_id,
                    'conversation_ids': conversation_ids,
                    'uri': uri,
                    'kind': kind,
                    'capture_at': getattr(item, 'capture_at', None) or job.get('capture_at'),
                    'duration_seconds': getattr(item, 'duration_seconds', None) or job.get('duration_seconds'),
                    'privacy_generation': expected_generation,
                    'record_origin': origin,
                    **({'record_lane_owner': lane} if lane is not None else {}),
                    'write_pending_until': datetime.now(timezone.utc) + timedelta(seconds=UPLOAD_PENDING_SECONDS),
                    **({'result_reservation_id': result_reservation_id} if result_reservation_id else {}),
                    **({'cleanup_after': voice_due} if voice_write else {}),
                    **(
                        {'shadow': True, 'cleanup_after': datetime.now(timezone.utc) + timedelta(hours=1)}
                        if shadow
                        else {}
                    ),
                },
            )
        else:
            old = existing.to_dict() or {}
            if result_reservation_id:
                # Recover a deterministic existing upload under its original reservation.
                # A new upload must never inherit the old reservation's authority.
                raise ResultReservationUnavailable('result already reserved')
            provenance = {}
            if origin is not None and old.get('record_origin') is None:
                provenance['record_origin'] = origin
            if origin is True and old.get('record_origin') is False:
                provenance['record_origin'] = True
            if lane is not None and old.get('record_lane_owner') is None:
                provenance['record_lane_owner'] = lane
            if provenance:
                transaction.update(reference, provenance)

    register(client.transaction())
    mirror_refresh(namespace, [('artifacts', artifact_id)])  # A2 shadow: no-op unless shadow mode
    return artifact_id


def bind_result_generation(store, item, uri: str, reservation_id: str) -> None:
    generation = result_uri_generation(uri)
    client = store.client
    key = staging_artifact_id(item.segment_id, uri)
    reference = client.collection(f'{store.namespace}_artifacts').document(key)

    @firestore.transactional
    def bind(transaction):
        RESULT_RESERVATION_READS.labels('bind').inc()
        receipt = reference.get(transaction=transaction, timeout=5, retry=None).to_dict() or {}
        check_result_reservation(receipt, item.segment_id, uri, item.owner_id, item.privacy_generation)
        if receipt.get('result_reservation_id') != reservation_id:
            raise ResultReservationUnavailable('result reservation replaced')
        if receipt.get('result_object_generation') is not None:
            check_result_generation(receipt, uri)
            return 'replay'
        transaction.update(reference, {'result_object_generation': generation})
        return 'bound'

    try:
        outcome = bind(client.transaction(max_attempts=1))
    except ResultReservationUnavailable:
        RESULT_RESERVATION_OUTCOMES.labels('bind', 'refused').inc()
        raise
    except Exception:
        RESULT_RESERVATION_OUTCOMES.labels('bind', 'error').inc()
        raise
    RESULT_RESERVATION_OUTCOMES.labels('bind', outcome).inc()


def _expire_completed_segment(store: Any, uid: str, segment_id: str, now: float) -> bool:
    """Arm cleanup only after C has durably checkpointed successful projection."""
    client, namespace = store.client, store.namespace
    completed_at = datetime.fromtimestamp(now, timezone.utc)
    touched: list[tuple[str, str]] = []  # the last (committed) attempt's writes, for the A2 shadow refresh

    @firestore.transactional
    def expire(transaction):
        touched.clear()
        job_ref = client.collection(f'{namespace}_jobs').document(segment_id)
        result_ref = client.collection(f'{namespace}_results').document(segment_id)
        job = job_ref.get(transaction=transaction).to_dict() or {}
        if job.get('shadow'):
            return False
        result = result_ref.get(transaction=transaction).to_dict() or {}
        artifacts = queries.segment_artifacts(client, namespace, segment_id, transaction)
        intake_id = (job.get('projection_binding') or {}).get('job_id')
        intake_ref = client.collection(f'{namespace}_intakes').document(intake_id) if intake_id else None
        intake = intake_ref.get(transaction=transaction) if intake_ref is not None else None
        if not result or result.get('projection_state') not in {'ready', 'projected', 'completed'}:
            return False
        if job.get('owner_id') != uid or result.get('owner_key') != privacy_owner_key(uid):
            raise ValueError('completion owner mismatch')
        if result.get('expires_at'):
            return True
        expires = completed_at + RECEIPT_RETENTION
        transaction.update(job_ref, {'expires_at': expires})
        transaction.update(result_ref, {'expires_at': expires})
        touched.extend([('jobs', segment_id), ('results', segment_id)])
        if intake_ref is not None and intake is not None and intake.exists:
            transaction.update(intake_ref, {'expires_at': expires})
            touched.append(('intakes', str(intake_id)))
        touched.extend(('artifacts', artifact.id) for artifact in artifacts)
        for artifact in artifacts:
            metadata = artifact.to_dict() or {}
            if metadata.get('kind') == 'voice_evidence':
                if metadata.get('uri'):
                    due = min(metadata['cleanup_after'], completed_at + timedelta(seconds=FINALIZED_TTL))
                    transaction.update(artifact.reference, {'cleanup_after': due})
                continue
            # The native audio artifact is a small reference manifest. Keep its
            # proof through the receipt window so a first late WAL can prove
            # coverage without reprocessing retained audio. GPU results keep
            # their existing 24h retention; privacy erasure remains immediate.
            retention = (
                RECEIPT_RETENTION
                if (job.get('projection_binding') or {}).get('native_record') and metadata.get('kind') == 'audio'
                else ARTIFACT_RETENTION
            )
            transaction.update(artifact.reference, {'cleanup_after': completed_at + retention})
        return True

    expired = run_retention_transaction(client, expire)
    if touched:
        mirror_refresh(namespace, list(touched))  # A2 shadow: no-op unless shadow mode; never raises
    return expired


def run_retention_transaction(client: Any, operation: Callable[[Any], Any]) -> Any:
    """Run a retention transaction with the projection path's bounded retries.

    A bare ``operation(client.transaction())`` is retried by the SDK only for a
    commit ``Aborted``, reusing one transaction id: a read-time ``Aborted``, an
    expired transaction (``InvalidArgument`` on commit) and the SDK's
    exhausted-commit ``ValueError`` all escaped and failed the completion's
    retention phase. Aborted and expired transactions write nothing, and the
    body rereads every document, so a fresh transaction replays it safely.
    """
    from database._client import run_transactional
    from database.firestore_transaction_retry import run_with_transaction_contention_retry

    return run_with_transaction_contention_retry(
        # One SDK commit attempt per transaction: the outer helper is the only
        # commit-contention budget (5 bodies, not 5 x 5).
        lambda: client.transaction(max_attempts=1),
        lambda transaction: run_transactional(client, operation, initial_transaction=transaction),
        operation_name='batch_retention',
    )


def _flag_invalid_cleanup_receipt(artifact: Any, now: datetime, reason: str) -> bool:
    """Park inconsistent metadata without overwriting a newer privacy request."""
    updated = False
    try:
        artifact.reference.update(
            {
                'cleanup_error': reason,
                'cleanup_flagged_at': now,
                'cleanup_after': firestore.DELETE_FIELD,
                'expires_at': firestore.DELETE_FIELD,
            },
            option=firestore.LastUpdateOption(artifact.update_time),
        )
        updated = True
    except (NotFound, FailedPrecondition):
        pass
    logger.warning('event=batch_cleanup outcome=retained reason=%s', reason)
    return updated


# A pass reads past due rows it could not clean (a failed delete, a lost race) and resumes after
# them on the next pass. 100 progressed rows end a pass, as the single page did before SCA-7909.
CLEANUP_SCAN = GuardedScan('artifact_cleanup', page_size=100, max_pages=3, deadline_seconds=60)


def cleanup_completed_artifacts(
    store: Any,
    now: datetime,
    *,
    delete_uri: Callable[[str, str], None] = delete_batch_object,
    limit: int = 100,
) -> int:
    """Erase objects first; only then permit TTL to remove their last reference. Returns rows cleaned."""
    touched: list[tuple[str, str]] = []
    tally: Tally = Tally()
    try:
        CLEANUP_SCAN.run(
            lambda after, size: queries.due_artifacts(store.client, store.namespace, now, min(size, limit), after),
            lambda artifact: _cleanup_one(store, artifact, now, delete_uri, touched, tally),
            key=lambda artifact: ((artifact.to_dict() or {}).get('cleanup_after'), artifact.id),
            extra=tally,
        )
    finally:
        if touched:  # A2 shadow: re-copy (or delete) what this pass touched; no-op unless shadow mode
            mirror_refresh(store.namespace, touched)
    return tally['deleted']


def _cleanup_one(
    store: Any,
    artifact: Any,
    now: datetime,
    delete_uri: Callable[[str, str], None],
    touched: list[tuple[str, str]],
    tally: Tally,
) -> bool:
    """One due receipt; True when it left the cleanup scan (cleaned, re-dated or parked)."""
    data = artifact.to_dict() or {}
    erasure_requested = data.get('erasure_requested') is True
    uri = data.get('uri')
    uid = data.get('owner_id')
    if not isinstance(uri, str) or not uri.strip():
        if erasure_requested and isinstance(uid, str) and uid and data.get('owner_key') == privacy_owner_key(uid):
            # Explicit privacy intent erases metadata too. No URI is
            # fabricated and no object outside that intent is touched.
            artifact.reference.delete()
            touched.append(('artifacts', artifact.id))
            tally['deleted'] += 1
            return True
        invalid_reason = 'missing_uri'
    elif not isinstance(uid, str) or not uid or data.get('owner_key') != privacy_owner_key(uid):
        invalid_reason = 'owner_mismatch'
    else:
        invalid_reason = None
    if invalid_reason:
        # A malformed/previously cleaned receipt is not delete authority.
        # Park and flag it so it cannot starve every subsequent due page.
        if _flag_invalid_cleanup_receipt(artifact, now, invalid_reason):
            touched.append(('artifacts', artifact.id))
            tally['parked'] += 1
            return True
        return False
    if not erasure_requested and data.get('kind') != 'voice_evidence':
        capture_at, duration = data.get('capture_at'), data.get('duration_seconds')
        if capture_at is None or duration is None:
            job = (
                store.client.collection(f'{store.namespace}_jobs')
                .document(data.get('segment_id') or artifact.id)
                .get()
                .to_dict()
                or {}
            )
            if job and job.get('owner_id') != uid:
                if _flag_invalid_cleanup_receipt(artifact, now, 'capture_owner_mismatch'):
                    touched.append(('artifacts', artifact.id))
                    tally['parked'] += 1
                    return True
                return False
            capture_at = job.get('capture_at') if capture_at is None else capture_at
            duration = job.get('duration_seconds') if duration is None else duration
        reason = cleanup_hold_reason(capture_at, duration)
        if reason:
            try:
                artifact.reference.update(
                    {
                        'cleanup_hold': reason,
                        'cleanup_after': now + HOLD_RECHECK,
                        'expires_at': firestore.DELETE_FIELD,
                    },
                    option=firestore.LastUpdateOption(artifact.update_time),
                )
                touched.append(('artifacts', artifact.id))
            except (NotFound, FailedPrecondition):
                pass
            logger.info('event=batch_cleanup outcome=held reason=%s', reason)
            tally['held'] += 1
            return True
    # A failed delete raises to the guarded scan: the receipt stays due, unchanged, and the pass reads on.
    delete_uri(data['owner_id'], uri if erasure_requested else cleanup_artifact_uri(data))
    touched.append(('artifacts', artifact.id))
    # Deletion races must never recreate a purged metadata document.
    try:
        if erasure_requested or data.get('shadow'):
            artifact.reference.delete()
            tally['deleted'] += 1
            return True
        artifact.reference.update(
            {
                'uri': firestore.DELETE_FIELD,
                'cleanup_after': firestore.DELETE_FIELD,
                'cleanup_hold': firestore.DELETE_FIELD,
                'expires_at': now + RECEIPT_RETENTION,
            }
        )
    except NotFound:
        pass
    tally['deleted'] += 1
    return True


def batch_artifact_authorize(store: Any, item: Any, *, snapshots: dict | None = None, read_budget=None):
    """Authorize artifact IO with partial exports on owner-memo hits.

    The walk fills ``loaded`` whenever it walks live (identical reads and order
    to the lever-off path). When the owner memo (bpp_owner_memo) serves the
    check, already-certified IDs are not exported; unseen IDs are still checked
    live and their conversation rows may be exported. The protection rows this
    callback needs — the user row and, for ``snapshots`` callers, the target
    conversation row — are read explicitly below when the decision did not
    export them.
    """
    from utils.batch_pipeline.artifacts import ProtectionContext

    def authorize(transaction):
        loaded: dict[str, Any] = {}
        # The ordinary artifact callback returns only ProtectionContext, whose
        # protection level is read live below. Every other caller passes
        # ``loaded``: a live walk fills it, and an owner hit may leave it empty
        # for certified IDs or partially fill it for unseen IDs.
        decision_only = (
            snapshots is None
            and current_attempt() is not None
            and (
                lever_enabled('bpp_generation_memo', item.owner_id)
                or lever_enabled('privacy_checks_shadow', item.owner_id)
            )
        )
        generation = assert_batch_write_allowed(
            store.client,
            transaction,
            item.owner_id,
            conversation_ids=tuple(
                value
                for value in (
                    item.conversation_id,
                    getattr(item, 'capture_source_conversation_id', None),
                    *(getattr(item, 'source_conversation_ids', ()) or ()),
                )
                if value
            ),
            expected_generation=item.privacy_generation,
            snapshots=None if decision_only else loaded,
            read_budget=read_budget,
        )
        if 'user' not in loaded:
            # A certified memo decision served the walk: read the protection
            # rows this callback needs. A live walk already loaded them.
            loaded['user'] = (
                privacy_check_metrics.read_snapshot(
                    'batch',
                    store.client.collection('users').document(item.owner_id),
                    uid=item.owner_id,
                    transaction=transaction,
                    read_budget=read_budget,
                ).to_dict()
                or {}
            )
            target = item.conversation_id
            if snapshots is not None and target and target not in loaded.get('conversations', {}):
                loaded.setdefault('conversations', {})[target] = (
                    privacy_check_metrics.read_snapshot(
                        'batch',
                        store.client.collection('users')
                        .document(item.owner_id)
                        .collection('conversations')
                        .document(target),
                        uid=item.owner_id,
                        transaction=transaction,
                        read_budget=read_budget,
                    ).to_dict()
                    or {}
                )
        if snapshots is not None:
            snapshots.clear()
            snapshots.update(loaded)
        return ProtectionContext(loaded['user'].get('data_protection_level', 'enhanced'), generation)

    if read_budget is not None:
        from database.batch_pipeline_reads import read_snapshot

        return read_snapshot(store, lambda tx: authorize(tx.transaction), read_budget)
    return firestore.transactional(authorize)(store.client.transaction())


def batch_artifact_register(
    store: Any,
    item: Any,
    uri: str,
    kind: str,
    context: Any,
    *,
    record_origin: bool | None = None,
    record_lane_owner: str | None = None,
    result_reservation_id: str | None = None,
) -> None:
    """B's register_artifact(item, uri, kind, context) callback (before upload)."""
    register_batch_artifact(
        store,
        item.owner_id,
        item.segment_id,
        uri,
        kind,
        context.generation,
        item=item,
        record_origin=record_origin,
        record_lane_owner=record_lane_owner,
        result_reservation_id=result_reservation_id,
    )


def purge_batch_storage_owner(uid: str, namespace: str, *, wal_originals: bool = False) -> None:
    """Sweep deterministic owner prefixes; privacy callers include WAL orphans."""
    if wal_originals:
        purge_record_wal_owner(uid)
    bucket_name = os.getenv('BUCKET_BATCH_PIPELINE', '').strip()
    if not bucket_name:
        return  # No artifact store can be constructed without an explicit bucket.
    from utils.other.local_storage import create_storage_client

    client: Any = create_storage_client()
    bucket = client.bucket(bucket_name)
    prefix = f'batch-pipeline/{namespace}/owners/{privacy_owner_key(uid)}/'
    for blob in bucket.list_blobs(prefix=prefix, versions=True):
        try:
            blob.delete(if_generation_match=int(blob.generation))
        except NotFound:
            pass
    if list(bucket.list_blobs(prefix=prefix, versions=True, max_results=1)):
        raise RuntimeError('batch owner storage purge did not converge')


def register_batch_artifact(
    store: Any,
    uid: str,
    segment_id: str,
    uri: str,
    kind: str,
    expected_generation: int,
    *,
    item: Any = None,
    record_origin: bool | None = None,
    record_lane_owner: str | None = None,
    result_reservation_id: str | None = None,
) -> str:
    """Scoped entry point (lever bpp_attempt_scope, key = uid); see _register_batch_artifact."""
    from database.batch_privacy_attempt import scoped_privacy_attempt

    with scoped_privacy_attempt(uid):
        return _register_batch_artifact(
            store,
            uid,
            segment_id,
            uri,
            kind,
            expected_generation,
            item=item,
            record_origin=record_origin,
            record_lane_owner=record_lane_owner,
            result_reservation_id=result_reservation_id,
        )


def expire_completed_segment(store: Any, uid: str, segment_id: str, now: float) -> bool:
    """Scoped entry point (lever bpp_attempt_scope, key = uid); see _expire_completed_segment."""
    from database.batch_privacy_attempt import scoped_privacy_attempt

    with scoped_privacy_attempt(uid):
        return _expire_completed_segment(store, uid, segment_id, now)
