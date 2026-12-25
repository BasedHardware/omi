"""Batch artifact erasure and completion-only retention; no import-time IO.

Object cleanup is due 24h after successful projection (45d for a native-record
audio manifest); cleanup then deletes the object and its receipt together
(SCA-8001). Jobs, results and intakes expire 45d after completion, matching the
content-ledger replay window. Pending outboxes and dead letters have no TTL:
accepted audio must not silently expire.
"""

from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, wait
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import functools
import hashlib
import logging
import math
import os
import threading
import time
from typing import Any
from urllib.parse import urlsplit

from google.api_core.exceptions import FailedPrecondition, NotFound
from google.cloud import firestore
from prometheus_client import Counter

from config.batch_language_recovery import language_guarded, words_repair_eligible, REPAIR_EPOCH, REPAIR_PROVIDER
from config.firestore_read_levers import lever_enabled
from config.policy import RecoveryPolicy
from config.record_wal_storage import canonical_archive_buckets, private_archive_bucket
from database import rpc_deadline
from database import batch_pipeline_privacy_queries as queries
from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed, privacy_owner_key
from database.batch_privacy_attempt import current_attempt
from database import privacy_check_metrics
from database.batch_pipeline_leader import LeaseGuard, LeaseLost
from database.batch_pipeline_shadow_hook import mirror_refresh
from database import guarded_scan
from database.guarded_scan import MAX_ERROR_LINES_PER_PASS, GuardedScan, ScanPass, legacy
from database.batch_pipeline_staging import (
    observe_reservation,
    RESULT_RESERVATION_OUTCOMES,
    RESULT_RESERVATION_READS,
    ResultReservationUnavailable,
    artifact_id as staging_artifact_id,
    check_result_generation,
    check_result_reservation,
    cleanup_artifact_uri,
    result_uri_generation,
)

from utils.batch_pipeline import cleanup_pace
from utils.batch_pipeline.upload_policy import UPLOAD_PENDING_SECONDS
from utils.batch_pipeline.voice_centroids import deadline as voice_deadline, FINALIZED_TTL
from utils.audio_cleanup_custody import cleanup_hold_reason
from utils.batch_pipeline.record_wal_erasure import purge_record_wal_owner
from utils.executors import storage_executor
from utils.observability.reasons import BatchCleanupObjectOutcome, BatchCleanupRowOutcome, ReasonFamily, reason_label

ARTIFACT_RETENTION = timedelta(hours=24)
RECEIPT_RETENTION = timedelta(days=45)
HOLD_RECHECK = timedelta(hours=1)
logger = logging.getLogger(__name__)
BATCH_OBJECT_BUCKET_ENV = ('BUCKET_BATCH_PIPELINE', 'BUCKET_TEMPORAL_SYNC_LOCAL')


def batch_object_address(uid: str, uri: str, allowed_buckets: set[str]) -> tuple[str, str, int | None]:
    parsed = urlsplit(uri)
    bucket_name, path = parsed.netloc, parsed.path.lstrip('/')
    wal_original = bucket_name in canonical_archive_buckets() and path.startswith(f'record-wal/{uid}/')
    phone_original = (
        bool(parsed.fragment)
        and bucket_name == private_archive_bucket()
        and path.startswith((f'raw-mobile-batch/{uid}/', f'raw-sync/{uid}/'))
    )
    if (
        parsed.scheme != 'gs'
        or (bucket_name not in allowed_buckets and not wal_original and not phone_original)
        or parsed.query
        or not (
            wal_original
            or phone_original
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
) -> bool:
    """Delete only a configured, owner-scoped object; foreign refs fail closed. False: it was already gone.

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
        return False
    return True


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
    intake_silence: bool = False,
    protection_out: dict | None = None,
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
        from database.pendant_journal_intake import artifact_owner

        journal = artifact_owner(store, transaction, item)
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
        if protection_out is not None:
            protection_out.clear()
        assert_batch_write_allowed(
            client,
            transaction,
            uid,
            conversation_ids=conversation_ids,
            expected_generation=expected_generation,
            snapshots=protection_out,
        )
        if protection_out is not None and 'user' not in protection_out:
            protection_out['user'] = (
                client.collection('users').document(uid).get(transaction=transaction).to_dict() or {}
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
        # This create-only reservation is attached only by the intake transaction.
        # A concurrent winner leaves this unused reservation to the staging reaper.
        silence_reservation = intake_silence and kind == 'results' and item is not None and not shadow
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
            and not silence_reservation
        ):
            raise BatchPrivacyBlocked('result_lease_lost')
        if job and not shadow and job.get('owner_id') != uid:
            raise ValueError('artifact owner mismatch')
        if not job and (
            item is None or item.owner_id != uid or kind != 'audio' and not (source_alias_write or silence_reservation)
        ):
            raise ValueError('result requires an existing owner job')
        existing = reference.get(transaction=transaction)
        if journal is not None and kind == 'audio':
            transaction.set(
                journal.collection('batch_inputs').document(artifact_id),
                {'uri': uri, 'generation': item.journal_generation},
            )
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
                    **({'intake_silence_result': True} if silence_reservation else {}),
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

        return not existing.exists

    if register(client.transaction()):
        observe_reservation(kind)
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
        job_patch, result_patch = {}, {}
        ready = stage_completion_expiry(
            store, transaction, uid, segment_id, completed_at, job, result, job_patch, result_patch, touched
        )
        if job_patch:
            transaction.update(job_ref, job_patch)
            transaction.update(result_ref, result_patch)
        return ready

    expired = run_retention_transaction(client, expire)
    if touched:
        mirror_refresh(namespace, list(touched))  # A2 shadow: no-op unless shadow mode; never raises
    return expired


def stage_completion_expiry(
    store, transaction, uid, segment_id, completed_at, job, result, job_patch, result_patch, touched
):
    """Stage artifact and intake expiry, merging TTLs into the caller's job and result writes."""
    client, namespace = store.client, store.namespace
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
    job_patch['expires_at'] = result_patch['expires_at'] = expires
    touched.extend([('jobs', segment_id), ('results', segment_id)])
    if intake_ref is not None and intake is not None and intake.exists:
        transaction.update(intake_ref, {'expires_at': expires})
        touched.append(('intakes', str(intake_id)))
    touched.extend(('artifacts', artifact.id) for artifact in artifacts)
    for artifact in artifacts:
        metadata = artifact.to_dict() or {}
        if metadata.get('intake_silence_audio'):
            # Intake already set its deadline, including if cleanup has run.
            continue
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


# SCA-8001. Cleanup deletes each finished receipt together with its object (object first, then the row),
# at the pace rule batch_cleanup_pace sets (utils/batch_pipeline/cleanup_pace.py). One pass:
# - may hand at most pace x (seconds since this process's last pass, at most CLEANUP_MAX_WINDOW_SECONDS) rows;
# - starts no object delete after CLEANUP_TICK_SECONDS, nor once the strict lease has less than
#   CLEANUP_LEASE_MARGIN_SECONDS left, so with the in-flight bounds (one object delete attempt of
#   CLEANUP_OBJECT_TIMEOUT_SECONDS, row deletes of CLEANUP_COMMIT_TIMEOUT_SECONDS) it ends within about 40 s and
#   its deletes end before the lease can lapse;
# - runs object deletes CLEANUP_CONCURRENCY at a time on storage_executor and deletes rows in batches;
# - reads pages of up to 500 rows from a moving lower bound, never from the head: Firestore keeps the index
#   entries of deleted rows for the database's version retention (7 days with point-in-time recovery), and a
#   scan from the head would step over every row cleanup deleted in that time.
# The bound is process-local while the pass runs and is checkpointed in the ``control`` row
# ``artifact_cleanup`` (with the ids of rows that stayed due and must be read again), so a new leader or a
# restarted process resumes where cleanup stopped instead of at the head. Serving runs it only under the strict
# ``artifact_cleanup`` lease (utils/batch_pipeline/leader.py), so the pace is the fleet's: a new holder takes
# the lease only after it lapses, and the old holder's deletes end before that. The checkpoint write checks
# the lease's holder and token in its own transaction, so a pass that lost the lease publishes nothing, and a
# process that leads again with a new token reloads the checkpoint before it reads a row.
CLEANUP_SCAN = GuardedScan('artifact_cleanup', page_size=queries.DUE_ARTIFACTS_PAGE_MAX, max_pages=1)
CLEANUP_PAGE_ROWS = queries.DUE_ARTIFACTS_PAGE_MAX
# OMI_GUARDED_SCAN_LEGACY=artifact_cleanup: one page of 100 rows a pass, the pre-SCA-8001 rate.
CLEANUP_LEGACY_PAGE_ROWS = 100
CLEANUP_TICK_SECONDS = 20.0
CLEANUP_OBJECT_TIMEOUT_SECONDS = 10.0
# One row batch commit, and each per-row fallback delete, waits at most this long.
CLEANUP_COMMIT_TIMEOUT_SECONDS = 5.0
# The strict lease, and the part of it a pass leaves unused: an object delete in flight, the row commit and
# one fallback row delete. A new holder's first pass counts at most this long (CLEANUP_FIRST_WINDOW_SECONDS),
# so the handover gap pays for it and two holders together never exceed the pace.
CLEANUP_LEASE_TTL_SECONDS = 60.0
CLEANUP_LEASE_MARGIN_SECONDS = CLEANUP_OBJECT_TIMEOUT_SECONDS + 2 * CLEANUP_COMMIT_TIMEOUT_SECONDS
CLEANUP_CONCURRENCY = 48
# A process's first pass counts one nominal serving tick; later passes the time since the last one, at most one
# tick: a slow pass, or a late tick, never enlarges the next pass, so cleanup cannot crowd out the rest of
# Serving._maintain. The pace is a ceiling; a slow pass lowers the rate it reaches.
CLEANUP_FIRST_WINDOW_SECONDS = 20.0
CLEANUP_MAX_WINDOW_SECONDS = CLEANUP_TICK_SECONDS
# After a pass reaches the end of the due rows, the next one starts this far before the last row it read, to
# meet a row whose due time was written just behind the scan (clock skew, a transaction that committed late).
CLEANUP_REWIND = timedelta(minutes=2)
CLEANUP_RETRY_MAX = 1000
CLEANUP_ROW_BATCH = 500
CLEANUP_CHECKPOINT = 'artifact_cleanup'
# A late privacy sweep (database/batch_privacy_late_sweeps.py) erases a receipt's Postgres copy only when it finds
# the receipt, so cleanup keeps the pre-SCA-8001 45-day receipt (the object goes; the row stays, with no uri or
# cleanup_after, until its TTL) unless an owner read proves that no sweep can still need it. A sweep matches a
# receipt only if its policy commit falls inside the receipt's reservation window (write_pending_until, carried as
# late_erasure_pending_until; an account wipe purges the Postgres copy without a receipt). Every sweep row is
# written by that commit or, as a receipt retry, beside a live row of the same owner; redrive only updates rows, and
# a row goes only when its sweep is done. So a read of the queue's owner ids that started after the window closed
# saw every sweep that can still need the receipt, and a miss in that read lets the receipt go (_receipt_needed).
# Owner ids are read at most every CLEANUP_LATE_OWNERS_SECONDS; CLEANUP_LATE_OWNERS_SKEW covers the clock difference
# between this process and Firestore. A miss in a read that started before the window closed decides nothing: the
# row, object included, waits CLEANUP_LATE_OWNERS_WAIT past the window's end, by when the read in use started after
# it. A queue larger than CLEANUP_LATE_OWNERS_CAP, or one that cannot be read, keeps every receipt for that pass.
CLEANUP_LATE_OWNERS_SECONDS = 600.0
CLEANUP_LATE_OWNERS_CAP = 5000
CLEANUP_LATE_OWNERS_SKEW = timedelta(seconds=60)
CLEANUP_LATE_OWNERS_WAIT = 2 * CLEANUP_LATE_OWNERS_SKEW + timedelta(seconds=CLEANUP_LATE_OWNERS_SECONDS)
# An account under an active legal hold (database/legal_holds.py) keeps every object and receipt: cleanup re-dates its
# rows CLEANUP_LEGAL_HOLD_RECHECK on, marked ``cleanup_hold=legal_hold`` and counted ``held``, and sends GCS no delete
# for them. Before this, only the GCS temporary hold that ``hold place`` sets protected them: GCS answered Forbidden
# (counted as a failed delete), and objects staged after a placement had no hold at all. The holds (15 documents on
# 2026-12-15) are read again after every page of rows is read and before any of its deletes start, so a hold placed
# before that read stops every later delete of its owner; one placed while a page's deletes run reaches the next page.
# A read that fails, or finds more than CLEANUP_LEGAL_HOLDS_CAP documents, deletes nothing and ends the pass.
CLEANUP_LEGAL_HOLDS_CAP = 2000
CLEANUP_LEGAL_HOLD_RECHECK = timedelta(days=1)

CLEANUP_ROWS = Counter(
    'omi_batch_pipeline_cleanup_rows_total',
    'Due artifact receipts handled by cleanup, by outcome',
    ['outcome'],
)
CLEANUP_OBJECTS = Counter(
    'omi_batch_pipeline_cleanup_objects_total',
    'Object deletes attempted by artifact cleanup, by outcome',
    ['outcome'],
)
# Firestore document reads by cleanup, for the batch_cleanup_pace release readback (SCA-8001). The lease row reads
# are omi_batch_leader_lease_total{role="artifact_cleanup",outcome="transaction_attempt"}.
CLEANUP_READS = Counter(
    'omi_batch_pipeline_cleanup_reads_total',
    'Firestore document reads by artifact cleanup, by source',
    ['source'],
)
for _source in ('rows', 'jobs', 'late_sweeps', 'checkpoint', 'legal_holds'):
    CLEANUP_READS.labels(source=_source)
ROW_OUTCOMES = tuple(item.value for item in BatchCleanupRowOutcome if item is not BatchCleanupRowOutcome.UNKNOWN)
OBJECT_OUTCOMES = tuple(
    item.value for item in BatchCleanupObjectOutcome if item is not BatchCleanupObjectOutcome.UNKNOWN
)
for _outcome in ROW_OUTCOMES:
    CLEANUP_ROWS.labels(outcome=reason_label(ReasonFamily.BATCH_CLEANUP, _outcome, BatchCleanupRowOutcome))
for _outcome in OBJECT_OUTCOMES:
    CLEANUP_OBJECTS.labels(outcome=reason_label(ReasonFamily.BATCH_CLEANUP, _outcome, BatchCleanupObjectOutcome))


@dataclass(frozen=True)
class _Prepared:
    """One due receipt up to its row delete. ``delete``: its object is gone and the row may go; ``kept``: its
    object is gone and the row became a 45-day receipt for a pending late privacy sweep; ``held``,
    ``parked``, ``deferred``: the row was re-dated or flagged out of the scan; ``stuck``: still due as read;
    ``late``: its object delete would have started after the pass's start deadline, so it was not handed;
    ``waiting``: re-dated, object untouched, until an owner read can decide whether a late sweep needs it."""

    outcome: str
    object: str | None = None
    touched: bool = False
    error: str | None = None


class _CleanupState:
    """Where this process's scan stands; one pass at a time."""

    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        self.loaded = False
        self.after: tuple[Any, str] | None = None  # (cleanup_after, id) of the last row handed
        self.floor: datetime | None = None  # where the next page starts when ``after`` is None
        self.retry: list[str] = []
        self.saved: tuple[Any, tuple[str, ...]] | None = None
        self.last_started: float | None = None
        self.token: str | None = None  # The lease term this state was loaded under.
        self.late_owners: frozenset[str] | None = None  # None: unknown, keep every receipt
        self.late_read_at: float | None = None
        self.late_as_of: datetime | None = None  # The owner read started after this instant.

    def new_term(self, token: str | None) -> None:
        """Forget the scan (keep the pace clock): the next pass reloads the durable checkpoint."""
        last_started = self.last_started
        self.reset()
        self.last_started, self.token = last_started, token


CLEANUP = _CleanupState()
# Tests that run cleanup against several stores start each one from its own checkpoint (none: the head).
guarded_scan.on_reset_all(CLEANUP.reset)
_storage: list[Any] = []
_storage_lock = threading.Lock()


def _cleanup_storage_client() -> Any:
    with _storage_lock:
        if not _storage:
            from utils.other.local_storage import create_storage_client

            _storage.append(create_storage_client())
        return _storage[0]


def _delete_cleanup_object(uid: str, uri: str) -> bool:
    """One bounded attempt on the process's shared storage client; False when the object was already gone."""
    return delete_batch_object(
        uid, uri, timeout=CLEANUP_OBJECT_TIMEOUT_SECONDS, storage_client=_cleanup_storage_client()
    )


def _defer_failed_cleanup(artifact: Any, now: datetime, error: Exception) -> bool:
    """Move a receipt whose cleanup failed an hour on; True unless it is still due as it was read."""
    try:
        artifact.reference.update(
            {'cleanup_after': now + HOLD_RECHECK, 'cleanup_retry_error': type(error).__name__, 'cleanup_retry_at': now},
            option=firestore.LastUpdateOption(artifact.update_time),
        )
    except NotFound:
        return True
    except Exception:  # A lost race or a failed write leaves the row due: the pass reads it again by id.
        return False
    return True


def _late_owners(
    store: Any, state: _CleanupState, clock: Callable[[], float], tally, now: datetime
) -> frozenset[str] | None:
    """Owners with a queued or dead-lettered late privacy sweep; None keeps every receipt."""
    mono = clock()
    if state.late_read_at is not None and mono - state.late_read_at < CLEANUP_LATE_OWNERS_SECONDS:
        return state.late_owners
    state.late_read_at = mono
    state.late_as_of = now - CLEANUP_LATE_OWNERS_SKEW  # ``now`` was taken before the pass, so before this read
    try:
        uids = queries.late_sweep_owners(store.client, CLEANUP_LATE_OWNERS_CAP + 1)
    except Exception as error:
        state.late_owners = None
        tally['late_owners_error'] += 1
        logger.warning(
            'event=batch_cleanup action=late_owners outcome=keep_all exception_type=%s', type(error).__name__
        )
        return None
    CLEANUP_READS.labels(source='late_sweeps').inc(max(1, len(uids)))
    if len(uids) > CLEANUP_LATE_OWNERS_CAP:
        state.late_owners = None
        logger.warning('event=batch_cleanup action=late_owners outcome=keep_all reason=over_cap')
        return None
    state.late_owners = frozenset(uid for uid in uids if isinstance(uid, str) and uid)
    tally['late_owners_read'] = len(uids)
    return state.late_owners


def _read_legal_holds(limit: int) -> list[dict]:
    """The default when a caller passes no reader: it raises, so that caller's pass deletes nothing. Serving passes
    the real one (serving._read_legal_holds); importing database.legal_holds here would put about 1,000 modules into
    the batch worker's closure, which imports this module but never cleans."""
    raise LookupError('no legal-hold reader')


def _legal_held_owners(tally, read: Callable[[int], list[dict]]) -> frozenset[str] | None:
    """Owners under an active legal hold, read now; None (unreadable, or over the cap) stops the pass."""
    try:
        holds = read(CLEANUP_LEGAL_HOLDS_CAP + 1)
    except Exception as error:
        tally['legal_holds_error'] += 1
        logger.warning(
            'event=batch_cleanup action=legal_holds outcome=delete_none exception_type=%s', type(error).__name__
        )
        return None
    CLEANUP_READS.labels(source='legal_holds').inc(max(1, len(holds)))
    if len(holds) > CLEANUP_LEGAL_HOLDS_CAP:
        logger.warning('event=batch_cleanup action=legal_holds outcome=delete_none reason=over_cap')
        return None
    held = frozenset(
        hold['uid'] for hold in holds if hold.get('active') is True and isinstance(hold.get('uid'), str) and hold['uid']
    )
    tally['legal_holds'] = len(held)
    return held


def _hold_for_legal_hold(artifact: Any, now: datetime) -> _Prepared:
    """Keep a legally held account's row and object: re-date the row, and keep the receipt from its TTL."""
    try:
        artifact.reference.update(
            {
                'cleanup_hold': 'legal_hold',
                'cleanup_after': now + CLEANUP_LEGAL_HOLD_RECHECK,
                'expires_at': firestore.DELETE_FIELD,
            },
            option=firestore.LastUpdateOption(artifact.update_time),
            timeout=CLEANUP_COMMIT_TIMEOUT_SECONDS,
        )
    except NotFound:
        return _Prepared('held')  # Already purged: nothing is recreated.
    except FailedPrecondition:
        return _Prepared('stuck')  # A newer write changed the row since the read: read it again.
    return _Prepared('held', touched=True)


def _receipt_needed(owners: frozenset[str] | None, as_of: datetime | None, data: dict) -> bool | None:
    """Whether a late privacy sweep may still need this receipt (see CLEANUP_LATE_OWNERS_SECONDS). True keeps it,
    False lets it go: only when an owner read that started after its reservation window closed did not find its
    owner. None: the read missed the owner but started before the window closed, so the row waits for a later read."""
    if owners is None or as_of is None or data.get('owner_id') in owners:
        return True
    # The window's end exactly as a late sweep reads it (batch_privacy_late_sweeps._matches).
    pending = data.get('write_pending_until') or data.get('late_erasure_pending_until')
    if not pending:
        return False  # No window: no late sweep can match this receipt.
    if not (isinstance(pending, datetime) and pending.utcoffset() is not None):
        return True
    return False if pending < as_of else None


def _wait_for_owner_read(artifact: Any, data: dict, now: datetime) -> _Prepared:
    """Re-date a row whose owner read cannot decide yet, object untouched, to when the read in use started after its
    reservation window closed."""
    end = data.get('write_pending_until') or data.get('late_erasure_pending_until')
    start = max(now, end) if isinstance(end, datetime) else now  # _receipt_needed waits only on a timestamp
    try:
        artifact.reference.update(
            {'cleanup_after': start + CLEANUP_LATE_OWNERS_WAIT},
            option=firestore.LastUpdateOption(artifact.update_time),
            timeout=CLEANUP_COMMIT_TIMEOUT_SECONDS,
        )
    except NotFound:
        return _Prepared('waiting')  # Purged meanwhile: nothing is recreated.
    except FailedPrecondition:
        return _Prepared('stuck')  # A newer write changed the row since the read: read it again.
    return _Prepared('waiting', touched=True)


def _checkpoint_value(state: _CleanupState) -> tuple[float | None, tuple[str, ...]]:
    floor = state.after[0] if state.after is not None else state.floor
    return (floor.timestamp() if isinstance(floor, datetime) else None), tuple(state.retry)


def _load_checkpoint(store: Any, state: _CleanupState) -> None:
    run = getattr(store, 'run', None)
    if run is not None:  # Stores without transactions (test doubles) keep the scan in memory only.
        saved = run(lambda tx: tx.get('control', CLEANUP_CHECKPOINT)) or {}
        CLEANUP_READS.labels(source='checkpoint').inc()
        floor = saved.get('floor')
        state.floor = None
        if isinstance(floor, (int, float)) and not isinstance(floor, bool) and math.isfinite(floor):
            state.floor = datetime.fromtimestamp(floor, timezone.utc)
        retry = saved.get('retry')
        state.retry = (
            [key for key in retry if isinstance(key, str) and key][:CLEANUP_RETRY_MAX]
            if isinstance(retry, list)
            else []
        )
    state.saved = _checkpoint_value(state)
    state.loaded = True


def _save_checkpoint(store: Any, state: _CleanupState, now: datetime, guard: LeaseGuard | None) -> None:
    """Write the bound and retry list; under ``guard`` only while its lease term still holds (else LeaseLost)."""
    value = _checkpoint_value(state)
    run = getattr(store, 'run', None)
    if run is None or value == state.saved:
        return
    floor, retry = value

    def write(tx):
        if guard is not None:
            CLEANUP_READS.labels(source='checkpoint').inc()  # the lease row
            guard.check(tx)  # Same transaction: a stale pass's bound and retry list are never published.
        tx.put('control', CLEANUP_CHECKPOINT, {'floor': floor, 'retry': list(retry), 'updated_at': now.timestamp()})

    run(write)
    state.saved = value


def cleanup_completed_artifacts(
    store: Any,
    now: datetime,
    *,
    delete_uri: Callable[[str, str], bool | None] | None = None,
    limit: int | None = None,
    pace: float | None = None,
    clock: Callable[[], float] = time.monotonic,
    lease: Any = None,
    read_legal_holds: Callable[[int], list[dict]] | None = None,
) -> int:
    """Delete due objects, then their receipts, at the rule's pace. Returns receipts deleted.

    ``read_legal_holds(limit)`` returns ``legal_holds`` documents with their ``uid``; without it nothing is deleted.

    ``pace`` (rows per second) replaces the rule for a caller that sets its own; ``limit`` caps a page.
    ``lease`` is the strict ``artifact_cleanup`` LeaderLease the caller just acquired: the pass runs under its
    token, starts no object delete once it has less than CLEANUP_LEASE_MARGIN_SECONDS left, checks it before
    every page, and writes the checkpoint only while that token still holds."""
    if not CLEANUP.lock.acquire(blocking=False):
        return 0  # Another maintenance path of this process is already cleaning.
    try:
        return _cleanup_pass(
            store,
            now,
            _delete_cleanup_object if delete_uri is None else delete_uri,
            limit,
            pace,
            clock,
            lease,
            _read_legal_holds if read_legal_holds is None else read_legal_holds,
        )
    finally:
        CLEANUP.lock.release()


def _cleanup_pass(store, now, delete_uri, limit, pace, clock, lease, read_legal_holds) -> int:
    state = CLEANUP
    guard = None
    if lease is not None:
        try:
            guard = lease.guard()
        except LeaseLost:
            return 0  # Not this process's term: nothing is read, deleted or written.
        if state.token != guard.token:
            # A new term: another holder may have moved the checkpoint since this process last led.
            state.new_term(guard.token)
    started = clock()
    rate = cleanup_pace.rows_per_second(now) if pace is None else max(0.0, float(pace))
    window = (
        CLEANUP_FIRST_WINDOW_SECONDS
        if state.last_started is None
        else min(max(started - state.last_started, 0.0), CLEANUP_MAX_WINDOW_SECONDS)
    )
    state.last_started = started
    result = ScanPass(CLEANUP_SCAN.loop)
    tally = result.extra
    tally['pace'] = round(rate)  # the log line's value; the budget below uses the exact rate
    if rate <= 0:
        result.mode = 'paused'  # Rule batch_cleanup_pace at 0: nothing is read or deleted.
        CLEANUP_SCAN.export(result)
        return 0
    page = CLEANUP_PAGE_ROWS
    budget = max(1, int(rate * window))
    is_legacy = legacy(CLEANUP_SCAN.loop)
    if is_legacy:
        # The pre-SCA-8001 shape: one 100-row page from the head, no bound, no retry list, no checkpoint
        # write. A head read steps over every index entry deleted in the retention window, so this is a kill
        # switch, not a pace.
        result.mode = 'legacy'
        page = CLEANUP_LEGACY_PAGE_ROWS
        budget = min(budget, page)
    if limit is not None:
        page = max(1, min(page, limit))
    tally['budget'] = budget
    # Start deadline: no object delete starts after it, and every delete this pass makes ends within
    # CLEANUP_LEASE_MARGIN_SECONDS of it, before the lease can lapse.
    span = CLEANUP_TICK_SECONDS
    if lease is not None:
        span = min(span, lease.seconds_left() - CLEANUP_LEASE_MARGIN_SECONDS)
        if span <= 0:
            result.mode = 'lease_ending'  # Too little lease left to finish a delete: wait for the renewal.
            CLEANUP_SCAN.export(result)
            return 0
    deadline = started + span
    late = _late_owners(store, state, clock, tally, now)
    keep = functools.partial(_receipt_needed, late, state.late_as_of)
    touched: list[tuple[str, str]] = []
    stopped = (lambda: False) if lease is None else (lambda: not lease.is_current_holder())

    def holds(rows) -> frozenset[str] | None:
        # After the rows are read and before any of their deletes start (CLEANUP_LEGAL_HOLDS_CAP).
        legal = _legal_held_owners(tally, read_legal_holds) if rows else frozenset()
        if legal is None:
            result.mode = 'legal_holds_unknown'
        return legal

    try:
        if is_legacy:
            if not stopped():
                rows = queries.due_artifacts(store.client, store.namespace, now, min(page, budget))
                result.pages, result.read = 1, len(rows)
                CLEANUP_READS.labels(source='rows').inc(max(1, len(rows)))
                if (legal := holds(rows)) is None:
                    return 0
                _clean_rows(store, rows, now, delete_uri, result, touched, state, deadline, clock, keep, legal)
                result.complete = len(rows) < min(page, budget)
            return tally['deleted']
        if not state.loaded:
            _load_checkpoint(store, state)
        if state.retry and not stopped():
            keys, state.retry = state.retry[:budget], state.retry[budget:]
            snapshots = queries.artifacts_by_id(store.client, store.namespace, keys)
            result.read += len(keys)
            CLEANUP_READS.labels(source='rows').inc(len(keys))
            due = [
                snapshot
                for snapshot in snapshots
                if snapshot.exists
                and isinstance((snapshot.to_dict() or {}).get('cleanup_after'), datetime)
                and (snapshot.to_dict() or {})['cleanup_after'] <= now
            ]
            if (legal := holds(due)) is None:
                state.retry[:0] = keys  # Read again next pass, once the holds can be read.
                return 0
            handed, started_rows = _clean_rows(
                store, due, now, delete_uri, result, touched, state, deadline, clock, keep, legal
            )
            # Not reached this pass: first next time, as long as the list has room; a row that does not fit is
            # read again by the scan, whose bound moves back to it.
            unreached = [snapshot for snapshot in due[handed:] if snapshot.id not in state.retry]
            room = max(0, CLEANUP_RETRY_MAX - len(state.retry))
            state.retry[:0] = [snapshot.id for snapshot in unreached[:room]]
            if unreached[room:]:
                _rewind_before(state, unreached[room:])
                tally['overflow'] += len(unreached[room:])
                CLEANUP_ROWS.labels(outcome='overflow').inc(len(unreached[room:]))
            budget = max(0, budget - started_rows)
        while budget > 0 and clock() < deadline and not stopped():
            size = min(page, budget)
            rows = queries.due_artifacts(
                store.client, store.namespace, now, size, state.after, state.floor if state.after is None else None
            )
            result.pages += 1
            result.read += len(rows)
            CLEANUP_READS.labels(source='rows').inc(max(1, len(rows)))  # an empty page is billed one read
            if (legal := holds(rows)) is None:
                break  # Nothing handed: the bound stays before this page.
            handed, started_rows = _clean_rows(
                store, rows, now, delete_uri, result, touched, state, deadline, clock, keep, legal
            )
            budget -= started_rows  # every row whose cleanup started, also those past a late or overflow row
            if handed:
                last = rows[handed - 1]
                state.after = ((last.to_dict() or {}).get('cleanup_after'), last.id)
            if handed < len(rows):
                # The tick's time ran out, or the retry list overflowed: the next pass starts after the
                # last row handed, so it reads the rest of this page again.
                break
            if len(rows) < size:
                result.complete = True
                if state.after is not None and isinstance(state.after[0], datetime):
                    rewound = state.after[0] - CLEANUP_REWIND
                    state.floor = rewound if state.floor is None else max(state.floor, rewound)
                    state.after = None
                break
    finally:
        if touched:  # A2 shadow: re-copy (or delete) what this pass touched; no-op unless shadow mode
            mirror_refresh(store.namespace, touched)
        try:
            if state.loaded and not is_legacy:
                _save_checkpoint(store, state, now, guard)
        except LeaseLost:
            # Another holder may already lead: publish nothing, and reload its checkpoint if this process
            # leads again.
            tally['lease_lost'] += 1
            state.new_term(None)
            logger.warning('event=batch_cleanup action=checkpoint outcome=lease_lost')
        except Exception as error:  # The in-memory scan goes on; the next pass writes it again.
            tally['checkpoint_error'] += 1
            logger.warning(
                'event=batch_cleanup action=checkpoint outcome=retry exception_type=%s', type(error).__name__
            )
        tally['seconds'] = round(clock() - started, 3)
        CLEANUP_SCAN.export(result)
    return tally['deleted']


def _clean_rows(
    store, rows, now, delete_uri, result, touched, state, deadline, clock, keep, legal=frozenset()
) -> tuple[int, int]:
    """Clean ``rows`` in order until the pass's start deadline. Returns ``(resume, started)``: the length of
    the prefix of ``rows`` the scan may move past (every row handed, or up to the first row that was late or that
    the full retry list could not take), and how many rows' cleanup started (what the pace is charged)."""
    futures = []
    pending: set = set()
    for artifact in rows:
        if clock() >= deadline:
            break
        if len(pending) >= CLEANUP_CONCURRENCY:
            _done, pending = wait(pending, return_when=FIRST_COMPLETED)
        future = storage_executor.submit(
            _prepare_cleanup, store, artifact, now, delete_uri, deadline, clock, keep, legal
        )
        futures.append(future)
        pending.add(future)
    handed = rows[: len(futures)]
    prepared = [future.result() for future in futures]  # _prepare_cleanup never raises
    removable = [artifact for artifact, row in zip(handed, prepared) if row.outcome == 'delete']
    # Every row delete ends by the margin after the start deadline (the objects' own bound, then the commit).
    finish_by = deadline + CLEANUP_OBJECT_TIMEOUT_SECONDS + CLEANUP_COMMIT_TIMEOUT_SECONDS
    failed_rows = _delete_rows(store.client, removable, finish_by, clock)
    tally = result.extra
    resume = len(handed)  # The prefix the caller may move its bound past.
    for index, (artifact, row) in enumerate(zip(handed, prepared)):
        if row.outcome == 'late':
            # Its worker reached it after the start deadline (a busy executor): not handed, read again.
            resume = min(resume, index)
            tally['late'] += 1
            CLEANUP_ROWS.labels(outcome='late').inc()
            continue
        result.scanned += 1
        if row.object is not None:
            tally[f'objects_{row.object}'] += 1
            CLEANUP_OBJECTS.labels(
                outcome=reason_label(ReasonFamily.BATCH_CLEANUP, row.object, BatchCleanupObjectOutcome)
            ).inc()
        error = row.error
        if row.outcome == 'delete' and artifact.id in failed_rows:
            error, outcome = failed_rows[artifact.id], 'stuck'
        else:
            outcome = row.outcome
        if outcome == 'delete':
            outcome = 'deleted'
            touched.append(('artifacts', artifact.id))
        elif row.touched:
            touched.append(('artifacts', artifact.id))
        if outcome == 'stuck':
            # Still due behind the moving bound: read it again by id on the next pass.
            if artifact.id in state.retry:
                outcome = 'retry'
            elif len(state.retry) < CLEANUP_RETRY_MAX:
                state.retry.append(artifact.id)
                outcome = 'retry'
            else:
                # The retry list is full: keep the bound before this row, so the scan reads it again.
                outcome = 'overflow'
                resume = min(resume, index)
        tally[outcome] += 1
        CLEANUP_ROWS.labels(outcome=reason_label(ReasonFamily.BATCH_CLEANUP, outcome, BatchCleanupRowOutcome)).inc()
        if error is not None:
            result.error += 1
            result.errors[error] += 1
            if result.error <= MAX_ERROR_LINES_PER_PASS:
                logger.warning('event=scan_loop_row loop=%s outcome=error exception_type=%s', CLEANUP_SCAN.loop, error)
        elif outcome in ('deleted', 'kept', 'held', 'parked', 'waiting'):
            result.progressed += 1
        else:
            result.stayed += 1
    if tally['overflow']:
        logger.warning('event=batch_cleanup outcome=overflow count=%d', tally['overflow'])
    return resume, len(handed) - sum(1 for row in prepared if row.outcome == 'late')


def _rewind_before(state: _CleanupState, rows: list) -> None:
    """Move the scan's bound back so its next page reads ``rows`` again (they did not fit the retry list)."""
    dues = [due for row in rows if isinstance(due := (row.to_dict() or {}).get('cleanup_after'), datetime)]
    if not dues:
        return
    position = state.after[0] if state.after is not None and isinstance(state.after[0], datetime) else state.floor
    earliest = min(dues)
    if position is None or earliest > position:
        return  # The scan starts at the head, or has not reached them yet: its next pages read them.
    state.after = None
    state.floor = earliest if state.floor is None else min(state.floor, earliest)


def _delete_rows(client: Any, artifacts: list, finish_by: float, clock: Callable[[], float]) -> dict[str, str]:
    """Delete receipts whose objects are gone, in batches; returns ``{id: exception type}`` of rows left.

    No precondition: a receipt whose object is gone has no other use, whatever changed on it since the read
    (a privacy request asks for the same delete), and a batch fails as a whole on one stale precondition.
    No delete starts at or after ``finish_by``; rows left then are read again by id on the next pass."""
    failed: dict[str, str] = {}
    for start in range(0, len(artifacts), CLEANUP_ROW_BATCH):
        chunk = artifacts[start : start + CLEANUP_ROW_BATCH]
        if clock() < finish_by:
            try:
                batch = client.batch()
                for artifact in chunk:
                    batch.delete(artifact.reference)
                batch.commit(timeout=CLEANUP_COMMIT_TIMEOUT_SECONDS)
                continue
            except Exception:
                pass
        for artifact in chunk:  # One bad batch must not leave its neighbours due.
            if clock() >= finish_by:
                failed[artifact.id] = 'TimeBudget'
                continue
            try:
                artifact.reference.delete(timeout=CLEANUP_COMMIT_TIMEOUT_SECONDS)
            except Exception as error:
                failed[artifact.id] = type(error).__name__
    return failed


def _prepare_cleanup(
    store: Any,
    artifact: Any,
    now: datetime,
    delete_uri: Callable[[str, str], Any],
    start_by: float | None = None,
    clock: Callable[[], float] = time.monotonic,
    keep: Callable[[dict], bool | None] = lambda _data: False,
    legal: frozenset[str] = frozenset(),
) -> _Prepared:
    if start_by is not None and clock() >= start_by:
        return _Prepared('late')
    try:
        return _prepare_one(store, artifact, now, delete_uri, start_by, clock, keep, legal)
    except Exception as error:
        # Keep the obligation but move it out of the scan for an hour (the hold recheck).
        return _Prepared(
            'deferred' if _defer_failed_cleanup(artifact, now, error) else 'stuck', error=type(error).__name__
        )


def _prepare_one(
    store: Any,
    artifact: Any,
    now: datetime,
    delete_uri: Callable[[str, str], Any],
    start_by: float | None = None,
    clock: Callable[[], float] = time.monotonic,
    keep: Callable[[dict], bool | None] = lambda _data: False,
    legal: frozenset[str] = frozenset(),
) -> _Prepared:
    """Everything for one due receipt before its row delete; the row goes only once its object is gone.
    ``keep(data)`` (_receipt_needed): True, a late privacy sweep may still need the receipt, so it stays as a 45-day
    receipt; None, the row and its object wait for a later owner read. ``legal``: owners under an active legal hold,
    whose rows and objects stay (CLEANUP_LEGAL_HOLDS_CAP)."""
    data = artifact.to_dict() or {}
    erasure_requested = data.get('erasure_requested') is True
    uri = data.get('uri')
    uid = data.get('owner_id')
    if isinstance(uid, str) and uid in legal:
        return _hold_for_legal_hold(artifact, now)
    if not isinstance(uri, str) or not uri.strip():
        if erasure_requested and isinstance(uid, str) and uid and data.get('owner_key') == privacy_owner_key(uid):
            # Explicit privacy intent erases metadata too. No URI is
            # fabricated and no object outside that intent is touched. A
            # pending late sweep still needs the receipt (see below).
            needed = False if data.get('shadow') else keep(data)
            if needed is None:
                return _wait_for_owner_read(artifact, data, now)
            if needed:
                return _keep_receipt(artifact, now, None)
            return _Prepared('delete')
        # A malformed receipt is not delete authority. Park and flag it so it cannot starve every
        # subsequent due page.
        if _flag_invalid_cleanup_receipt(artifact, now, 'missing_uri'):
            return _Prepared('parked', touched=True)
        return _Prepared('stuck')
    if not isinstance(uid, str) or not uid or data.get('owner_key') != privacy_owner_key(uid):
        if _flag_invalid_cleanup_receipt(artifact, now, 'owner_mismatch'):
            return _Prepared('parked', touched=True)
        return _Prepared('stuck')
    if not erasure_requested and data.get('kind') != 'voice_evidence':
        capture_at, duration = data.get('capture_at'), data.get('duration_seconds')
        if capture_at is None or duration is None:
            CLEANUP_READS.labels(source='jobs').inc()
            job = (
                store.client.collection(f'{store.namespace}_jobs')
                .document(data.get('segment_id') or artifact.id)
                .get()
                .to_dict()
                or {}
            )
            if job and job.get('owner_id') != uid:
                if _flag_invalid_cleanup_receipt(artifact, now, 'capture_owner_mismatch'):
                    return _Prepared('parked', touched=True)
                return _Prepared('stuck')
            capture_at = job.get('capture_at') if capture_at is None else capture_at
            duration = job.get('duration_seconds') if duration is None else duration
        reason = cleanup_hold_reason(capture_at, duration)
        if reason:
            logger.info('event=batch_cleanup outcome=held reason=%s', reason)
            try:
                artifact.reference.update(
                    {
                        'cleanup_hold': reason,
                        'cleanup_after': now + HOLD_RECHECK,
                        'expires_at': firestore.DELETE_FIELD,
                    },
                    option=firestore.LastUpdateOption(artifact.update_time),
                )
            except NotFound:
                return _Prepared('held')  # Already purged: nothing to hold, and nothing is recreated.
            except FailedPrecondition:
                # A newer write (a privacy request) changed the row since the read: read it again.
                return _Prepared('stuck')
            return _Prepared('held', touched=True)
    needed = False if data.get('shadow') else keep(data)
    if needed is None:
        return _wait_for_owner_read(artifact, data, now)
    if start_by is not None and clock() >= start_by:
        return _Prepared('late')  # Nothing written yet: the next pass reads this row again.
    try:
        existed = delete_uri(uid, uri if erasure_requested else cleanup_artifact_uri(data))
    except Exception as error:
        # Keep the obligation but move it out of the scan for an hour (the hold recheck). A foreign
        # reference (ValueError) is deferred too, not parked: a missing bucket setting raises the same
        # error for every row, and parking would drop every deletion obligation at once.
        moved = _defer_failed_cleanup(artifact, now, error)
        return _Prepared('deferred' if moved else 'stuck', object='failed', error=type(error).__name__)
    # A retried row whose object an earlier pass already deleted lands here too (the delete finds nothing).
    gone = 'gone' if existed is False else 'deleted'
    # Also for an erasure-requested receipt (an owner purge keeps a pending upload's receipt): the late sweep
    # erases the owner's Postgres copy only when it finds the receipt, and deletes the receipt when it does.
    if needed:
        return _keep_receipt(artifact, now, gone)
    return _Prepared('delete', object=gone)


def _keep_receipt(artifact: Any, now: datetime, gone: str | None) -> _Prepared:
    """The pre-SCA-8001 receipt, what a late privacy sweep matches: no uri or cleanup fields, a 45-day TTL."""
    try:
        artifact.reference.update(
            {
                'uri': firestore.DELETE_FIELD,
                'cleanup_after': firestore.DELETE_FIELD,
                'cleanup_hold': firestore.DELETE_FIELD,
                'expires_at': now + RECEIPT_RETENTION,
            },
            timeout=CLEANUP_COMMIT_TIMEOUT_SECONDS,
        )
    except NotFound:
        return _Prepared('kept', object=gone)  # Purged meanwhile: nothing is recreated.
    except Exception as error:
        return _Prepared('stuck', object=gone, error=type(error).__name__)
    return _Prepared('kept', object=gone, touched=True)


def batch_artifact_authorize(
    store: Any, item: Any, *, snapshots: dict | None = None, read_budget=None, allow_token_mint=True
):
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
        from database.pendant_journal_intake import artifact_owner

        artifact_owner(store, transaction, item)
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
            allow_token_mint=allow_token_mint,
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
    intake_silence: bool = False,
) -> Any:
    """B's register_artifact(item, uri, kind, context) callback (before upload)."""
    protection = {} if context is None else None
    register_batch_artifact(
        store,
        item.owner_id,
        item.segment_id,
        uri,
        kind,
        item.privacy_generation if context is None else context.generation,
        **({'protection_out': protection} if protection is not None else {}),
        item=item,
        record_origin=record_origin,
        record_lane_owner=record_lane_owner,
        result_reservation_id=result_reservation_id,
        intake_silence=intake_silence,
    )
    if protection is not None:
        from utils.batch_pipeline.artifacts import ProtectionContext

        return ProtectionContext(protection['user'].get('data_protection_level', 'enhanced'), item.privacy_generation)


def purge_batch_storage_owner(
    uid: str, namespace: str, *, wal_originals: bool = False, go_staging: bool = False
) -> None:
    """Sweep deterministic owner prefixes; privacy callers include WAL orphans.

    ``go_staging`` adds workerd's audio staging. Only an account wipe passes it: erasing the owner's Go
    queue drops the rows that name those objects.
    """
    if wal_originals:
        purge_record_wal_owner(uid)
    _sweep_owner_prefix(uid, namespace, 'owners')
    if go_staging:
        purge_go_staging_owner(uid, namespace)


def purge_go_staging_owner(uid: str, namespace: str, *, storage_client: Any = None) -> None:
    """Sweep only workerd's audio staging; artifacts under ``owners/`` stay with their receipts."""
    _sweep_owner_prefix(uid, namespace, 'session-staging/owners', storage_client)


def _sweep_owner_prefix(uid: str, namespace: str, root: str, storage_client: Any = None) -> None:
    bucket_name = os.getenv('BUCKET_BATCH_PIPELINE', '').strip()
    if not bucket_name:
        return  # No artifact store can be constructed without an explicit bucket.
    from utils.other.local_storage import create_storage_client

    client: Any = storage_client if storage_client is not None else create_storage_client()
    bucket = client.bucket(bucket_name)
    prefix = f'batch-pipeline/{namespace}/{root}/{privacy_owner_key(uid)}/'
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
    intake_silence: bool = False,
    protection_out: dict | None = None,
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
            intake_silence=intake_silence,
            **({'protection_out': protection_out} if protection_out is not None else {}),
        )


def expire_completed_segment(store: Any, uid: str, segment_id: str, now: float) -> bool:
    """Scoped entry point (lever bpp_attempt_scope, key = uid); see _expire_completed_segment."""
    from database.batch_privacy_attempt import scoped_privacy_attempt

    with scoped_privacy_attempt(uid):
        return _expire_completed_segment(store, uid, segment_id, now)
