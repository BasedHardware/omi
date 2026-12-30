"""Cold WAL admission fence for a registered live record, including rollback.

No frame/segment/pusher path calls this. A named WAL reuses the record result
only after its PCM is proven covered by that record's pinned raw references,
or, in ``RECORD_WAL_PACKET_DIFF_MODE=enforce``, after every packet is found by
hash in the live custody manifests (``record_wal_packet_diff``).
An unproven tail stays client-owned. A park cut wholly after a sealed record is separate audio.
"""

from dataclasses import fields
from datetime import datetime, timedelta, timezone
from enum import Enum, StrEnum
from email.utils import format_datetime
from pathlib import Path
from typing import Any
import io
import hashlib
import json
import logging
import os
import shutil
import tempfile
from time import time
import wave

from fastapi.responses import JSONResponse
from prometheus_client import Counter

from config.batch_pipeline import (
    known_unsupported_batch_language,
    record_capture_eligible,
)
from config.go_batch import record_wal_route_enabled
from config.policy import resolve_batch_policy
from config.record_gap_fill import gap_fill_enabled
from config.refactor_modes import default_on
from config.batch_pipeline_retry_partial import selected as retry_partial_selected
from config.batch_pipeline_record_wal_handoff import settle_enabled as record_wal_settle_enabled
from config.recorded_time_tolerances import CLOCK_SKEW_SECONDS
from config.record_wal_duplicate import MERGE_TARGET_FIELD, RECEIPT_FIELD, has_retained_custody
from config.record_wal_packet_diff import packet_diff_mode, selected_s1_owner
from config.batch_pipeline_coverage_wait import (
    coverage_recovery_canary,
    coverage_recovery_park_at,
    coverage_wait_memo_enabled,
    coverage_wait_retry_after_seconds,
    record_wait_memo_first_enabled,
)
from config.batch_pipeline_language import admission_language_exclusion_enabled, batch_admission_language
from database import record_wal_duplicate as duplicate_ledger
from database import archive_links, recording_sessions
from database._client import is_retryable_firestore_transaction_error
from database.conversations import claim_record_lane_owner
from database.batch_engine_pin import EXTERNAL_PIN, read_pin, requires_python_byok
from database.batch_pipeline_privacy import BatchPrivacyBlocked, privacy_owner_key, read_batch_owner_snapshot
from database.batch_pipeline_store import FirestoreStore
from database.record_wal_capacity import CapacityExceeded
from database.sync_ledger import LEDGER_RETENTION_DAYS
from database.record_custody_append import resolve_target
from database.sync_record_wait_cache import (
    RECORD_WAIT_CACHE_SECONDS,
    cached_record_wait,
    remember_record_wait,
    cached_coverage_wait,
    remember_coverage_wait,
    remember_recovery_waits,
)
from utils.batch_pipeline import record_wal_device_shadow
from utils.batch_pipeline.contracts import WorkItem
from utils.batch_pipeline.intake import durable_status, start_response
from utils.batch_pipeline.artifact_policy import artifacts_for
from utils.batch_pipeline.intake_outcome import IntakeRouteEvidence
from utils.batch_pipeline.live import OWNER, record_identity
from config import mobile_late_upload
from utils.batch_pipeline.missing_job_retry import pending_job_route, unadmitted_wait
from utils.batch_pipeline.retention import RECEIPT_RETENTION
from utils.batch_pipeline.language_metrics import record_admission_exclusion
from utils.batch_pipeline.capture_decode import decode_units
from utils.capture.batch_coverage import covered_response
from utils.batch_pipeline import go_record_wal, go_session, go_session_intake, late_rollover
from utils.batch_pipeline import record_gap_fill, record_wal_handoff, record_wal_metrics, record_wal_sample
from utils.batch_pipeline import record_wal_duplicate, record_wal_settle, record_wal_settle_shadow
from utils.batch_pipeline import record_wal_packet_diff, record_wal_rollover, refused_speech
from utils.executors import db_executor, storage_executor, run_blocking, sync_executor
from utils.metrics import OMI_PIPELINE_RECORD_WAIT_ANSWERS_TOTAL, OMI_PIPELINE_RECORD_WAIT_MEMO_HITS_TOTAL
from utils.observability.reasons import ReasonFamily, reason_label
from utils.sync import capture_receipt_telemetry, designed_refusal, upload_response_attribution
from utils.sync.admission_responses import sync_disabled_headers
from utils.sync.files import get_timestamp_from_path
from utils.sync.stage import current_stage
from utils.sync.capture_manifest import RECOVERY_HEADER, verify_coverage_recovery_handle
from utils.sync.record_token_lease import handoff_committed, receipt_replayed
from utils.sync.legacy_dark import LegacySyncMode


class RecordUploadRoute(Enum):
    LEGACY = 'legacy_owned'
    BATCH = 'batch_owned'


logger = logging.getLogger(__name__)


class RecordUploadWait(StrEnum):
    TARGET_UNRESOLVED = 'target_unresolved'
    RESERVATION_PENDING = 'reservation_pending'
    OWNER_CLAIM_RACED = 'owner_claim_raced'
    OWNER_CONTEXT_MISMATCH = 'owner_context_mismatch'
    RECEIPT_STATUS_MISSING = 'receipt_status_missing'
    CONTENT_RECEIPT_CONFLICT = 'content_receipt_conflict'
    RECORD_JOBS_MISSING = 'record_jobs_missing'
    AUDIO_COVERAGE_UNPROVEN = 'audio_coverage_unproven'
    ALIAS_CONFLICT = 'alias_conflict'
    ARTIFACT_LOOKUP_FAILED = 'artifact_lookup_failed'
    COVERAGE_CHECK_FAILED = 'coverage_check_failed'
    ALIAS_WRITE_FAILED = 'alias_write_failed'
    RECEIPT_STATUS_READ_FAILED = 'receipt_status_read_failed'


class ReplayMismatch(StrEnum):
    """Why a Go-pinned Record WAL replay answered ``owner_context_mismatch`` (closed vocabulary)."""

    CALLER_OWNER = 'caller_owner'
    CALLER_TARGET = 'caller_target'
    CALLER_BYOK = 'caller_byok'
    PIN_NOT_EXTERNAL = 'pin_not_external'
    PIN_CHANGED = 'pin_changed'
    USER_BYOK = 'user_byok'
    LANE_OWNER = 'lane_owner'
    DELETED = 'deleted'
    MERGED = 'merged'
    SOURCE = 'source'
    DEVICE = 'device'
    ATTESTATION_STALE = 'attestation_stale'
    BIND_RACED = 'bind_raced'
    PROOF_RACED = 'proof_raced'
    RECOVERY_INVALID = 'recovery_invalid'
    PRIVACY_BLOCKED = 'privacy_blocked'


REPLAY_MISMATCHES = Counter(
    'omi_record_wal_handoff_go_mismatch_total',
    'Go-pinned Record WAL replay owner-context mismatches by cause',
    ['cause'],
)
for _cause in ReplayMismatch:
    REPLAY_MISMATCHES.labels(_cause.value)


class _Mismatch(Exception):
    """Raised by the replay snapshot read; answered once at the replay boundary."""

    def __init__(self, cause: ReplayMismatch):
        super().__init__(cause.value)
        self.cause = cause


class _WaitResponse(JSONResponse):
    wait_reason: RecordUploadWait
    retry_conversation: str | None = None
    retry_coverage: tuple[str, str, int] | None = None
    coverage_wait: bool = False
    coverage_checked: bool = False
    coverage_wait_conversation: str | None = None
    handoff_held: bool = False
    awaiting_recovery: bool = False
    waiting_for_jobs: bool = False
    archive_record_open: bool = False


# A failed read or write is not an intentional wait, even though it shares the same
# 503 code and body. Those reasons stay unmarked so the rollout guard counts them.
_WAIT_FAILURES = frozenset(
    {
        RecordUploadWait.ARTIFACT_LOOKUP_FAILED,
        RecordUploadWait.COVERAGE_CHECK_FAILED,
        RecordUploadWait.ALIAS_WRITE_FAILED,
        RecordUploadWait.RECEIPT_STATUS_READ_FAILED,
    }
)


def _pending(
    reason: RecordUploadWait,
    record: str | None = None,
    *,
    path: str = '-',
    memo: str = '-',
    waiting_for_jobs: bool = False,
):
    # These are custody waits, not evidence of Cloud Run refusing a request.
    # Keep the branch vocabulary static and omit identities/audio/error text.
    # ``record`` is a 16-hex prefix of the record content hash (the intake key
    # bp_<content>), so repeated waits can be grouped per recording without ids.
    # ``path`` names the bounded answer branch and ``memo`` whether a memo
    # answered it, so a memo-hit share is readable without any identifier.
    # Legacy Flutter only parses integer headers and applies them to the
    # whole account. An HTTP-date paces capable clients without stalling
    # unrelated recordings on those builds. Keep the scoped body as well.
    OMI_PIPELINE_RECORD_WAIT_ANSWERS_TOTAL.labels(
        reason=reason_label(ReasonFamily.SYNC_DISPATCH, reason, RecordUploadWait)
    ).inc()
    if memo == 'hit' and path in {'conversation', 'coverage'}:
        OMI_PIPELINE_RECORD_WAIT_MEMO_HITS_TOTAL.labels(memo=path).inc()
    logger.info(
        'event=sync_record_upload outcome=pending reason=%s record=%s path=%s memo=%s',
        reason.value,
        (record or '-')[:16],
        path,
        memo,
    )
    retry_seconds = 3600 if waiting_for_jobs else RECORD_WAIT_CACHE_SECONDS
    response = _WaitResponse(
        status_code=503,
        headers={
            'Retry-After': format_datetime(datetime.now(timezone.utc) + timedelta(seconds=retry_seconds), usegmt=True)
        },
        content={
            'code': 'record_capture_pending',
            'detail': 'Retain local audio until the registered record is complete',
            'retry_after_seconds': (
                coverage_wait_retry_after_seconds() if path == 'coverage' and memo == 'hit' else retry_seconds
            ),
        },
    )
    if reason not in _WAIT_FAILURES:
        # Designed custody wait: mark the request's own final 503 for the rollout guard,
        # using the trace bound by the handler. The failure reasons stay unmarked and count.
        designed_refusal.mark_designed_refusal(f'record_wait_{reason.value}')
    # Route-scoped attribution for SCA-7276: carry the answer vocabulary on the
    # response itself. A wrapper that replaces this 503 drops it and the event
    # reports ``unknown`` instead of a reason that no longer describes the answer.
    capture_receipt_telemetry.mark(response, reason=reason.value, branch=path, memo=memo)
    if waiting_for_jobs:
        response.waiting_for_jobs = True
        response.headers['X-Omi-Record-Retry'] = 'missing-jobs-v1'
    response.wait_reason = reason
    response.coverage_wait = reason is RecordUploadWait.AUDIO_COVERAGE_UNPROVEN
    response.coverage_checked = response.coverage_wait and path == 'coverage'
    return response


def _mismatch(cause: ReplayMismatch):
    # ``path`` carries the cause into the sync_record_upload log line and the
    # capture-receipt 503 event's ``branch``; the counter keeps it unsampled.
    REPLAY_MISMATCHES.labels(cause.value).inc()
    return _pending(RecordUploadWait.OWNER_CONTEXT_MISMATCH, path=cause.value)


def _privacy_blocked(error=None):
    if error is not None and error.passing:
        return _mismatch(ReplayMismatch.PRIVACY_BLOCKED)
    return JSONResponse(
        status_code=409,
        headers=sync_disabled_headers(error),
        content={
            'code': 'record_capture_privacy_blocked',
            'detail': 'Capture is unavailable for server processing',
        },
    )


def _replay_context_mismatch(row, owner, user, pin, source, device) -> ReplayMismatch | None:
    """First failed replay predicate, aligned with the Python record path's context check.

    Like that path, the client's recording session is not compared with
    ``external_data.recording_session_id``: most live rows never set it, and a
    reconnect continuation can rotate it. The target is the request's explicit
    conversation, and every proof after this binds ``(uid, cid)`` and the WAL bytes
    (a duplicate receipt replay still checks the session itself).

    Custom STT and a private-cloud-sync opt-out (unset included) on a batch_live_v1
    row never reach here: the privacy walk refuses them first (``recording_policy_denies``)
    and the replay answers the same terminal 409 as the Python path.
    """
    retained_merge = bool(row.get(MERGE_TARGET_FIELD))
    checks = (
        (owner.get(EXTERNAL_PIN) is not True, ReplayMismatch.PIN_NOT_EXTERNAL),
        (read_pin(owner) != pin, ReplayMismatch.PIN_CHANGED),
        (requires_python_byok(user), ReplayMismatch.USER_BYOK),
        (row.get('record_lane_owner') != OWNER, ReplayMismatch.LANE_OWNER),
        (row.get('deleted') and not retained_merge, ReplayMismatch.DELETED),
        (row.get('sync_merged_into') and not retained_merge, ReplayMismatch.MERGED),
        (row.get('source') != source, ReplayMismatch.SOURCE),
        # Both unset is the same device, as on the Python path.
        (row.get('client_device_id') != device, ReplayMismatch.DEVICE),
    )
    return next((cause for failed, cause in checks if failed), None)


# A missing job can appear before the next file arrives. Reusing that wait
# across files would reject new audio before archival and coverage checks.
_MEMOIZED_WAITS = frozenset({RecordUploadWait.RESERVATION_PENDING})


async def _handoff_failure_branch(error: Exception) -> str:
    """Name why the exact-original handoff failed, in a closed vocabulary.

    ``record_wal_handoff.handoff`` raises for four distinct conditions, and only
    the last one is a failed write. Counting capacity, privacy and malformed-WAL
    refusals as write failures would corrupt the branch mix SCA-7276 uses to
    choose a custody mitigation, so each gets its own bounded branch.
    """
    if isinstance(error, CapacityExceeded):
        return 'capacity'
    if isinstance(error, BatchPrivacyBlocked):
        return 'privacy'
    # Firestore wraps exhausted Aborted retries in ValueError.
    if isinstance(error, ValueError) and not await run_blocking(
        db_executor, is_retryable_firestore_transaction_error, error
    ):
        return 'wal_invalid'
    return 'exact_original_write'


async def conversation_pending(reason: RecordUploadWait, uid: str, conversation_id: str | None):
    cacheable = reason in _MEMOIZED_WAITS
    response = _pending(
        reason, _record_key(uid, conversation_id), path='conversation', memo='miss' if cacheable else 'off'
    )
    if isinstance(conversation_id, str) and conversation_id:
        if cacheable:
            await run_blocking(db_executor, remember_record_wait, uid, conversation_id, reason.value)
        # Keep the signed retry protocol for a verified multipart upload.
        if cacheable or reason == RecordUploadWait.RECORD_JOBS_MISSING:
            response.retry_conversation = conversation_id
    return response


def _record_key(uid: str, conversation_id: str | None) -> str | None:
    return record_identity(uid, conversation_id)[0] if isinstance(conversation_id, str) and conversation_id else None


async def has_conversation_wait_hint(uid, conversation_id) -> bool:
    """Cheap invitation only. backend-sync checks handoff and receipts before refusing."""
    cached = await run_blocking(db_executor, cached_record_wait, uid, conversation_id)
    return cached in _MEMOIZED_WAITS


async def memoized_record_wait(uid, conversation_id) -> JSONResponse | None:
    """Repeat a recent conversation-level custody wait before any upload work."""
    if not isinstance(conversation_id, str) or not conversation_id:
        return None
    if record_wal_handoff.handoff_enabled():
        return None
    cached = await run_blocking(db_executor, cached_record_wait, uid, conversation_id)
    if cached not in _MEMOIZED_WAITS:
        return None
    try:
        if await run_blocking(db_executor, record_wal_handoff.receipts.has_receipts, uid, conversation_id):
            return None
    except Exception:
        return None  # Unknown receipt state must reach durable discovery, never a stale refusal.
    return _pending(RecordUploadWait(cached), _record_key(uid, conversation_id), path='conversation', memo='hit')


def _pcm(wav):
    with wave.open(io.BytesIO(wav), 'rb') as stream:
        return stream.readframes(stream.getnframes())


def _upload_identity(paths):
    """Count and total bytes on disk; the byte hash itself is ``content_id``.

    ``compute_sync_content_id`` already HMACs the basename and the SHA-256 of
    every uploaded file, so a memo keyed on it can never move to different
    bytes. Carrying the count and the sizes beside it makes that property
    legible at the key, and keeps it true for any adapter that supplies its own
    content id. Both are free: the files are already on temp disk.
    """
    total = 0
    for path in paths:
        try:
            total += os.path.getsize(path)
        except OSError:
            # A file removed under us makes this identity useless for a memo:
            # the caller treats a missing size as "no identity" and checks in full.
            return None
    return (len(paths), total)


def _coverage_wait_key(uid, conversation_id, content_id, jobs, upload_identity):
    # content_id already hashes each uploaded basename (capture timestamp and
    # codec) plus its bytes, without decoding. record_identity is stable for the
    # conversation, NOT a revision: hash the current jobs too, so added units or
    # changed artifact references/timing invalidate immediately. The audio_uri
    # pins an immutable GCS generation. Its retained manifest, if any, also
    # pins source generations and authenticates the decoded PCM by digest. A
    # replacement at the same object name needs a new URI in the job. Existing reads
    # supply all inputs; no extra Firestore lookup or local file read is needed.
    # ``upload_identity`` keeps the key sensitive to the upload as well: a second,
    # different WAL for the same record must never inherit this one's miss.
    payload = json.dumps([uid, conversation_id, content_id, upload_identity, jobs], sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


def _covered(paths, jobs, artifacts):
    return _covered_units(decode_units(paths), jobs, artifacts, _unproven)


def _covered_units(units, jobs, artifacts, unproven):
    # Input bundles and raw captures can have different chunk boundaries. Match
    # their actual sample intervals and bytes, never just timestamps or text.
    record = [
        WorkItem(**{field.name: job[field.name] for field in fields(WorkItem) if field.name in job})
        for job in sorted(jobs, key=lambda job: (job['capture_at'], job['segment_id']))
    ]
    # A long recording can have 128 units. Keep one source unit at a time and
    # fetch only intersections, rather than retaining many hours of decoded PCM.
    for unit in units:
        pcm = _pcm(unit.wav)
        consumed = 0
        for item in record:
            cursor = unit.capture_at + consumed / 32000
            if (
                item.capture_at + item.duration_seconds <= cursor
                or item.capture_at >= unit.capture_at + unit.duration_seconds
            ):
                continue
            offset = round((cursor - item.capture_at) * 16000) * 2
            if offset < 0:
                # The WAL has audio before (or between) the record's units.
                return unproven('wal_audio_outside_record')
            source = _pcm(artifacts.fetch_audio(item))
            length = min(len(source) - offset, len(pcm) - consumed)
            if length <= 0:
                return unproven('record_unit_exhausted')
            if memoryview(source)[offset : offset + length] != memoryview(pcm)[consumed : consumed + length]:
                return unproven('audio_bytes_differ')
            consumed += length
            del source
            if consumed == len(pcm):
                break
        if consumed != len(pcm):
            # The record ends (or has no unit) before this WAL unit does.
            return unproven('wal_audio_past_record')
    return True


def _unproven(cause: str) -> bool:
    # Static vocabulary only: says which way the WAL and record disagree.
    logger.info('event=sync_record_coverage outcome=unproven cause=%s', cause)
    return False


async def _legacy_mode(legacy_mode, uid):
    """The caller's mode, else one off-loop read (a cold process gets its bounded first wait)."""
    # Imported per call: router harnesses stub ``utils`` wholesale.
    from utils.sync import legacy_dark

    return legacy_mode if legacy_mode is not None else await run_blocking(db_executor, legacy_dark.current_mode, uid)


async def _legacy_final_pass_route(uid, conversation_id, store, legacy_mode) -> RecordUploadRoute:
    """``legacy_final_pass_v1`` keeps today's route in ``on``; after that, re-home or hold.

    In ``draining``/``dark`` legacy can no longer serve this conversation, so a
    successful re-home routes the upload to batch intake. A held re-home (a live
    legacy job for the uid, a lost CAS) keeps the LEGACY route: the router's fence
    answers the shipped in-progress ACK and the client retries.
    """
    from utils.sync import final_pass_rehome

    if not conversation_id:
        return RecordUploadRoute.LEGACY
    mode = await _legacy_mode(legacy_mode, uid)
    outcome = await run_blocking(
        db_executor, final_pass_rehome.upload_rehome, mode, uid, conversation_id, firestore_client=store.client
    )
    return RecordUploadRoute.BATCH if final_pass_rehome.rehomes_to_batch(outcome) else RecordUploadRoute.LEGACY


async def _legacy_takes_new_owner(policy, legacy_mode, uid, language=None) -> bool:
    """An ownerless conversation goes to legacy only at ``on``: for a narrowed uid,
    or (batch eligibility, lead 41e13b) a conversation language known to be
    unsupported by batch Parakeet.

    Outside ``on`` legacy may take no new owner (M3 re-review): batch owns it even
    for a narrowed uid, as intake widens such an upload anyway. The mode is read
    only when the policy would otherwise pick legacy.
    """
    from utils.sync import legacy_dark

    if policy.batch_enabled and not known_unsupported_batch_language(language):
        return False
    return await _legacy_mode(legacy_mode, uid) is legacy_dark.LegacySyncMode.ON


async def _language_exclusion(store, uid, conversation):
    """Only a new owner/re-home needs this preference read; rollback adds no IO."""
    if not admission_language_exclusion_enabled():
        return None, None
    user = await run_blocking(db_executor, lambda: store.client.collection('users').document(uid).get().to_dict() or {})
    _, reason = batch_admission_language(user, conversation)
    return reason, conversation.get('language') or user.get('language')


async def _external_replay(store, pin, uid, cid, content_id, paths, source, device, session, claims, recovery):
    """Replay prior custody or bind a byte-identical WAL to completed native Go work."""
    content, segment = record_identity(uid, cid)
    job = 'bp_' + content

    def read(tx):
        snapshots = {}
        generation = read_batch_owner_snapshot(
            tx.client,
            tx.transaction,
            uid,
            conversation_ids=(cid,),
            expected_generation=None,
            snapshots=snapshots,
            read_budget=tx.read_budget,
        )
        row = snapshots['conversations'][cid]
        owner = tx.get('owners', privacy_owner_key(uid))
        cause = _replay_context_mismatch(row, owner, snapshots['user'], pin, source, device)
        if cause is not None:
            raise _Mismatch(cause)
        prior = tx.get('content', f'{uid}/{content_id}')
        revision = row.get('record_upload_revision')
        alias = None
        if prior and RECEIPT_FIELD not in prior and prior.get('engine') != 'go':
            intake = tx.get('intakes', job)
            if not revision or not record_wal_packet_diff.current_attestation(intake, row):
                raise _Mismatch(ReplayMismatch.ATTESTATION_STALE)
            # Polling durable_status can redrive work. Only read a completed canonical receipt.
            alias = duplicate_ledger.completed_alias_status(tx, uid, cid, content, intake, generation)
        held = bool(row.get('record_wal_handoff_present'))
        retained_merge = bool(row.get(MERGE_TARGET_FIELD))
        native = None
        if not prior and not held and not recovery and not retained_merge and record_wal_route_enabled():
            native = go_record_wal.completed_native(tx, uid, cid, content, segment, row, generation, pin)
        return prior, generation, revision, held, alias, native, retained_merge

    first = await run_blocking(db_executor, store.run_read_only, read)
    prior, generation, revision, held, alias, native, retained_merge = first
    status = None
    coverage_memo_hit = False
    if prior.get('status') == 'owner_cancelled' or prior.get('artifact_missing_units'):
        return _pending(RecordUploadWait.CONTENT_RECEIPT_CONFLICT)
    if prior.get('engine') == 'go':
        handle = prior.get('job_id')
        # A projected sync receipt identifies the file bundle, not this live recording.
        if prior.get('record_content_id') != content or prior.get('privacy_generation') != generation:
            return _pending(RecordUploadWait.CONTENT_RECEIPT_CONFLICT)
        if prior.get('status') == 'go_session_receipt' and isinstance(handle, str) and go_session.is_handle(handle):
            status = await run_blocking(sync_executor, go_session.status, uid, handle)
            if status and (
                status.get('job_id') != handle
                or status.get('total_files') != prior.get('native_unit_count', len(paths))
            ):
                status = None
    elif prior:
        if (
            prior.get('dispatch_protocol') != 'batch_v1'
            or prior.get('job_id') != job
            or prior.get('record_content_id') != content
        ):
            return _pending(RecordUploadWait.CONTENT_RECEIPT_CONFLICT)
        if RECEIPT_FIELD in prior:
            if len(prior[RECEIPT_FIELD]['file_ids']) == len(paths):
                status = await record_wal_duplicate.replay(store, uid, cid, source, device, content_id, session, claims)
        else:
            status = alias
    elif held:
        files = await run_blocking(sync_executor, record_wal_handoff.inspect_files, paths)
        if files:
            status = await run_blocking(
                db_executor,
                store.run_read_only,
                lambda tx: record_wal_handoff.receipts.accepted_bundle(
                    tx, uid, cid, files, generation, revision, source, device
                ),
            )
    elif native:
        handle = native[0]
        count = await run_blocking(sync_executor, go_record_wal.native_unit_count, uid, paths, handle)
        if count:
            status = await run_blocking(sync_executor, go_session.status, uid, handle)
            if (
                not status
                or status.get('job_id') != handle
                or status.get('status') != 'completed'
                or status.get('failed_segments') != 0
                or status.get('total_files') != count
            ):
                return _pending(RecordUploadWait.RECEIPT_STATUS_MISSING)

            def bind(tx):
                # Preserve the original content lookup through lost replies and epoch handback.
                if read(tx) != first:
                    return False
                tx.put(
                    'content',
                    f'{uid}/{content_id}',
                    {
                        'engine': 'go',
                        'engine_epoch': pin.epoch,
                        'job_id': handle,
                        'status': 'go_session_receipt',
                        'record_content_id': content,
                        'upload_revision': revision,
                        'native_unit_count': count,
                        'privacy_generation': generation,
                        'expires_at': datetime.now(timezone.utc) + timedelta(days=LEDGER_RETENTION_DAYS),
                    },
                )
                return True

            if not await run_blocking(db_executor, store.run, bind):
                return _mismatch(ReplayMismatch.BIND_RACED)
            receipt_replayed()
            return start_response(status)
    elif not retained_merge:
        # A record that Python batch_live_v1 already completed: prove these exact
        # bytes against its committed units, read-only. No alias, intake, STT job or
        # pin write; only the phone's copy is released, as a covered duplicate.
        status, coverage_memo_hit = await _python_completed_status(
            store, uid, cid, content_id, content, paths, generation
        )
    if status and status.get('status') in ('queued', 'processing', 'completed'):
        # Status/proof can span several reads. Discard it if deletion, repin,
        # revision or the exact content receipt changed while it was in flight.
        if await run_blocking(db_executor, store.run_read_only, read) == first:
            response = start_response(status)
            receipt_replayed()
            return response
        return _mismatch(ReplayMismatch.PROOF_RACED)
    if prior:
        return _pending(RecordUploadWait.RECEIPT_STATUS_MISSING)
    # A signed recovery grant cannot create new custody across engines. Keep
    # retrying: "retain" permanently parks this WAL on the released client.
    verified = bool(recovery and device) and verify_coverage_recovery_handle(recovery, uid, device, cid, content_id)
    if recovery and not verified and not retained_merge:
        return _mismatch(ReplayMismatch.RECOVERY_INVALID)
    response = _pending(
        RecordUploadWait.AUDIO_COVERAGE_UNPROVEN,
        path='coverage',
        memo='hit' if coverage_memo_hit else '-',
    )
    response.coverage_wait_conversation = cid
    if retained_merge and verified:
        # Same answer as the Python path: the merged donor's copy is parked.
        response.headers[RECOVERY_HEADER] = 'retain'
    return response


def _go_recording(tx, uid, cid, content_id) -> bool:
    """A Go native_record fence holds this recording's record or WAL content key."""
    content, _ = record_identity(uid, cid)
    keys = dict.fromkeys(key for key in (content, content_id) if key)
    return any(tx.get('content', f'{uid}/{key}').get('engine') == 'go' for key in keys)


async def _python_completed_status(store, uid, cid, content_id, content, paths, generation):
    """Completed Python record status, only when these WAL bytes are proven inside it."""
    job = 'bp_' + content

    def read(tx):
        intake = tx.get('intakes', job)
        if not intake.get('segment_ids'):
            return None, []
        status = duplicate_ledger.completed_alias_status(tx, uid, cid, content, intake, generation)
        return status, ([tx.get('jobs', segment) for segment in intake['segment_ids']] if status else [])

    status, jobs = await run_blocking(db_executor, store.run_read_only, read)
    if not status:
        return None, False
    identity = _upload_identity(paths) if coverage_wait_memo_enabled() else None
    key = None
    if identity is not None:
        key = 'python_completed_v1:' + _coverage_wait_key(uid, cid, content_id, jobs, identity)
        if await run_blocking(db_executor, cached_coverage_wait, key):
            return None, True
    try:
        artifacts = await run_blocking(storage_executor, artifacts_for, store)
        covered = await run_blocking(sync_executor, _covered, paths, jobs, artifacts)
    except Exception as error:
        # An erased or unreadable unit proves nothing: keep the coverage wait, no memo.
        logger.warning(
            'event=sync_record_coverage outcome=check_failed lane=python_completed type=%s', type(error).__name__
        )
        return None, False
    if covered:
        return status, False
    if key is not None:
        await run_blocking(db_executor, remember_coverage_wait, key)
    return None, False


# A receipt belonging to another owner/engine cannot be replaced by a new
# batch admission. Age changes the refusal, never the authority to write.
_BOUNDED_WAITS = frozenset(RecordUploadWait) - _WAIT_FAILURES


def record_wait_expired(audio_end_seconds) -> bool:
    return type(audio_end_seconds) in (int, float) and 0 < audio_end_seconds <= time() - 3600


class _ConflictBranch(StrEnum):
    SESSION_INVALID = 'session_invalid'
    SESSION_MISMATCH = 'session_mismatch'
    RECOVERY_INVALID = 'recovery_invalid'
    RECOVERY_NOT_READY = 'recovery_not_ready'
    HANDOFF_CONFLICT = 'handoff_conflict'
    REPLAY_NOT_READY = 'replay_not_ready'


# These store builds understand recording-scoped waits but lack daily conflict retries.
# Android 1877-r6 already paces 409s and shares its build header with earlier patches.
_SCOPED_WAIT_BUILDS = {
    'android': {'1789', '1795', '1815', '1841', '1851'},
    'ios': {'1790', '1792', '1844', '1854', '1870', '1874'},
}


def pace_legacy_conflict(response, platform, build, *, enabled: bool):
    """Adapt only the final Record refusal, after custody, coverage and archive decisions."""
    if (
        getattr(response, 'status_code', None) != 409
        or getattr(response, capture_receipt_telemetry.MARKER_ATTR, (None,))[0] != 'record_capture_conflict'
        or not isinstance(platform, str)
        or not isinstance(build, str)
        or build.strip() not in _SCOPED_WAIT_BUILDS.get(platform.strip().lower(), ())
        or not enabled
    ):
        return response

    # Preserve response-local branch and rollover evidence. The body paces this recording
    # at the released client's maximum. An integer Retry-After can pause the entire account.
    seconds = 1800
    response.status_code = 503
    response.body = response.render(
        {'code': 'record_capture_pending', 'detail': 'Retain local audio', 'retry_after_seconds': seconds}
    )
    response.headers['Content-Length'] = str(len(response.body))
    response.headers['Retry-After'] = format_datetime(
        datetime.now(timezone.utc) + timedelta(seconds=seconds), usegmt=True
    )
    designed_refusal.mark_designed_refusal('record_capture_conflict')
    return response


def _custody_conflict(branch: RecordUploadWait | _ConflictBranch):
    response = JSONResponse(
        status_code=409,
        content={'code': 'record_capture_conflict', 'detail': 'Retain local audio', 'retryable': False},
    )
    # Keep the wire code and aggregate reason stable. Only the metric distinguishes these exits.
    capture_receipt_telemetry.mark(response, reason='record_capture_conflict', branch=branch.value)
    return response


def _after_sealed_record(uid, cid, row, jobs, start):
    """All files must start strictly beyond the seal and every known end, including trailing audio."""
    # Compare the earliest plausible capture against every server and unit boundary.
    start -= CLOCK_SKEW_SECONDS
    server_end = row.get('server_batch_audio_end')
    if server_end is not None and (type(server_end) not in (int, float) or not 0 < server_end < start):
        return False
    sealed = row.get('record_sealed_at')
    finished = row.get('finished_at')
    if (
        row.get('record_audio_closed') is not True
        or row.get('status') != 'completed'
        or row.get('record_audio_partial')
        or row.get('record_upload_failed')
        or row.get('private_cloud_sync_enabled') is False
        or row.get('v3_audio_erased')
        or record_wal_handoff.receipts.original_blocked(row)
        or type(sealed) not in (float, int)
        or not 0 < sealed < start
        or not isinstance(finished, datetime)
        or finished.tzinfo is None
        or not 0 < finished.timestamp() < start
        or not jobs
    ):
        return False
    for job in jobs:
        capture, duration = job.get('capture_at'), job.get('duration_seconds')
        if (
            job.get('state') != 'committed'
            or job.get('owner_id') != uid
            or job.get('conversation_id') != cid
            or job.get('audio_erased_at') is not None
            or type(capture) not in (float, int)
            or type(duration) not in (float, int)
            or not (capture > 0 and duration > 0 and capture + duration < start)
        ):
            return False
    return True


async def registered_record_response(
    *, uid, policy=None, replay_pin=None, audio_end_seconds=None, **kwargs
) -> JSONResponse | RecordUploadRoute | None:
    expired = record_wait_expired(audio_end_seconds)
    # Only fresh admission may resolve policy. Pinned replay follows its existing owner.
    if policy is None and replay_pin is None:
        policy = resolve_batch_policy(uid)
    response = await _registered_record_response(
        uid=uid, policy=policy, replay_pin=replay_pin, expired=expired, **kwargs
    )
    if (
        expired
        and isinstance(response, _WaitResponse)
        and response.wait_reason in _BOUNDED_WAITS
        and not response.awaiting_recovery
        and not response.waiting_for_jobs
    ):
        # An unresolved Go replay, immutable prior receipt, or wrong device
        # must never fall through to an unrelated Python/Go dispatcher.
        go_held = getattr(response, 'go_held', False)
        response = _custody_conflict(response.wait_reason)
        setattr(response, 'go_held', go_held)
    if expired and replay_pin is not None:
        refused_speech.count_refusal(uid, response)
    return response


async def _registered_record_response(
    *,
    uid,
    conversation_id,
    content_id,
    paths,
    source,
    client_device_id,
    byok_enabled=False,
    recording_session_id=None,
    loaded_conversation=None,
    policy,
    legacy_mode=None,
    evidence: IntakeRouteEvidence | None = None,
    before_coverage=None,
    capture_claims=None,
    coverage_recovery_handle: str | None = None,
    recovery_file_ids: list[str] | None = None,
    replay_pin=None,
    rollover_target=None,
    rollover_skip=None,
    park_start=None,
    late_funded=False,
    rollover_s1=False,
    rollover_unsigned=None,
    measurement_clock=None,
    late_admit=None,
    expired=False,
) -> JSONResponse | RecordUploadRoute | None:
    async def offer_parts():
        return await late_rollover.accept_parts(
            store,
            uid,
            conversation_id,
            recording_session_id,
            source,
            client_device_id,
            measurement_clock,
            content_id,
            paths,
            replay_pin,
            late_admit,
        )

    session_only = not conversation_id and bool(recording_session_id)
    # A session-only Go upload has no preloaded owner. Permit read-only
    # discovery for park cuts, never a Python claim, settlement or handback.
    go_park = session_only and park_start is not None and replay_pin is not None and replay_pin.admits_go
    if replay_pin is not None and not go_park:
        owner = (loaded_conversation or {}).get('record_lane_owner')
        go_recording = True
        go_held = False
        if owner != OWNER:
            response = _mismatch(ReplayMismatch.CALLER_OWNER)
        elif not conversation_id:
            response = _mismatch(ReplayMismatch.CALLER_TARGET)
        elif byok_enabled:
            response = _mismatch(ReplayMismatch.CALLER_BYOK)
        else:
            try:
                store = await run_blocking(db_executor, FirestoreStore, f'batch_pipeline_{current_stage()}')
                go_recording = await run_blocking(
                    db_executor, store.run_read_only, lambda tx: _go_recording(tx, uid, conversation_id, content_id)
                )
                go_held = go_recording
                # A Go-pinned owner's recording without a Go native_record fence is
                # Python-owned batch_live_v1: settle it on the Python path below.
                # Each Python WAL writer re-reads that fence in its transaction.
                response = None
                if go_recording and replay_pin.engine == 'to_python':
                    # Go's recording waits for the handback, however old the audio is.
                    return go_session_intake.record_refusal(owner, 'go_handback_unavailable')
                elif go_recording:
                    response = await _external_replay(
                        store,
                        replay_pin,
                        uid,
                        conversation_id,
                        content_id,
                        paths,
                        source,
                        client_device_id,
                        recording_session_id,
                        capture_claims or {},
                        coverage_recovery_handle,
                    )
                    if (
                        expired
                        and recording_session_id
                        and not coverage_recovery_handle
                        and isinstance(response, _WaitResponse)
                        and response.coverage_wait
                        and default_on('SYNC_PART_CUSTODY')
                    ):
                        accepted = await offer_parts()
                        return (
                            accepted
                            if accepted is not None
                            else _custody_conflict(RecordUploadWait.AUDIO_COVERAGE_UNPROVEN)
                        )
            except _Mismatch as mismatch:
                response = _mismatch(mismatch.cause)
            except BatchPrivacyBlocked as error:
                if expired:
                    return _privacy_blocked(error)
                # Keep the existing paced refusal for recent replays. Older
                # Flutter builds retry a 409 without per-recording pacing.
                response = _mismatch(ReplayMismatch.PRIVACY_BLOCKED)
            except Exception:
                response = _pending(RecordUploadWait.RECEIPT_STATUS_READ_FAILED)
        if response is not None:
            setattr(response, 'go_held', go_held)
            if response.status_code == 503:
                go_session_intake.count_record_refusal(owner)
            return response

    if not conversation_id and not recording_session_id:
        return None
    # No owner-discovery read while dark. Callers can supply ownership from a
    # snapshot their existing provenance/privacy path already needed.
    if not (loaded_conversation or {}).get('record_lane_owner') and not policy.live_admission_enabled:
        return None
    store = await run_blocking(db_executor, FirestoreStore, f'batch_pipeline_{current_stage()}')

    def target_snapshot() -> tuple[str | None, Any]:
        user = store.client.collection('users').document(uid)
        target = resolve_target(uid, conversation_id, recording_session_id, firestore_client=store.client)
        return (target, user.collection('conversations').document(target).get()) if target else (None, None)

    snapshot = None
    if loaded_conversation is not None:
        row = loaded_conversation
    else:
        conversation_id, snapshot = await run_blocking(db_executor, target_snapshot)
        if go_park and conversation_id is None:
            # This session never bound to a record. Preserve ordinary Go intake.
            return RecordUploadRoute.BATCH
        if snapshot is None or conversation_id is None:
            return _pending(RecordUploadWait.TARGET_UNRESOLVED) if policy.live_record_enabled else None
        row = snapshot.to_dict() or {}
    if go_park and row.get('record_lane_owner') != OWNER:
        return go_session_intake.record_refusal(row.get('record_lane_owner'), 'go_record_target')
    if (
        expired
        and recording_session_id
        and conversation_id
        and client_device_id
        and not byok_enabled
        and replay_pin is None
        and not coverage_recovery_handle
        and before_coverage is not None
        and late_funded is True
        and (rollover_skip is None or (rollover_skip == 'skip_target' and not rollover_target))
        and mobile_late_upload.enabled()
        and (not row or row.get('closed_batch_lease_review_at'))
    ):
        from utils.batch_pipeline.retry_partial_upload import attempt

        if await attempt(
            store,
            uid,
            conversation_id,
            recording_session_id,
            source,
            client_device_id,
            content_id,
            paths,
            continuation=False,
            late_archive=before_coverage,
        ):
            # A job is not a custody receipt. Keep the original until the
            # normal replay proves coverage.
            return _pending(RecordUploadWait.RECORD_JOBS_MISSING, waiting_for_jobs=True)
    if row.get('record_lane_owner') != OWNER:
        if row.get('record_lane_owner') == 'legacy_final_pass_v1':
            # The upload follows a prior durable owner whether the re-home
            # succeeds (BATCH) or holds (LEGACY): never a fresh batch admission.
            if evidence is not None:
                evidence.final_pass_owner_followed = True
            return await _legacy_final_pass_route(uid, conversation_id, store, legacy_mode)
        if row.get('record_lane_owner') == 'batch_sync_v1':
            return RecordUploadRoute.BATCH
        # A pre-enable capture can exist without an owner until its finalizer
        # reserves one. Hold its WAL too: starting sync here would race that
        # reservation and process the same retained audio through two jobs.
        awaiting_reservation = (
            not row.get('record_lane_owner')
            and row.get('status') in {'in_progress', 'processing'}
            and not byok_enabled
            and record_capture_eligible(uid, row, policy=policy)
        )
        if awaiting_reservation or (snapshot is not None and not snapshot.exists and policy.live_record_enabled):
            if expired:
                return _custody_conflict(RecordUploadWait.RESERVATION_PENDING)
            return await conversation_pending(RecordUploadWait.RESERVATION_PENDING, uid, conversation_id)
        if snapshot is not None and snapshot.exists and not row.get('record_lane_owner'):
            # Only enabled admission may establish a new dispatcher. BYOK takes the
            # batch owner like any upload (David, 10-19): no request-scoped keys needed.
            legacy_mode = await _legacy_mode(legacy_mode, uid)
            reason, language = (
                await _language_exclusion(store, uid, row) if legacy_mode is LegacySyncMode.ON else (None, None)
            )
            if reason or legacy_mode is not LegacySyncMode.ON:
                # A prior batch content receipt must drain before new-custody
                # eligibility, even if this conversation has no owner marker.
                prior = await run_blocking(db_executor, store.run, lambda tx: tx.get('content', f'{uid}/{content_id}'))
                if prior.get('dispatch_protocol') == 'batch_v1':
                    return RecordUploadRoute.BATCH
            legacy_owner = bool(reason) or await _legacy_takes_new_owner(policy, legacy_mode, uid, row.get('language'))
            owner = 'legacy_final_pass_v1' if legacy_owner else 'batch_sync_v1'
            revision = await run_blocking(
                db_executor,
                claim_record_lane_owner,
                uid,
                conversation_id,
                owner,
                snapshot.update_time,
                firestore_client=store.client,
            )
            if revision is None:
                return _pending(RecordUploadWait.OWNER_CLAIM_RACED)
            if reason:
                record_admission_exclusion(language, reason, legacy_available=True)
            # A fresh legacy claim caused by this conversation's language is a
            # language exclusion like ``reason``; a narrowed policy is not (the
            # ramp already recorded its own exclusion).
            if (
                evidence is not None
                and legacy_owner
                and (reason or (policy.batch_enabled and known_unsupported_batch_language(row.get('language'))))
            ):
                evidence.language_excluded = True
            return RecordUploadRoute.BATCH if owner == 'batch_sync_v1' else RecordUploadRoute.LEGACY
        return None
    if byok_enabled or row.get('uses_custom_stt'):
        return JSONResponse(
            status_code=409,
            content={
                'code': 'record_capture_byok_conflict',
                'detail': 'BYOK audio cannot join this capture because server record processing already owns it',
                'retryable': False,
            },
        )
    retained_merge = bool(row.get(MERGE_TARGET_FIELD))
    if expired and (retained_merge or row.get('deleted') or row.get('sync_merged_into')):
        return _privacy_blocked()
    if (
        row.get('deleted')
        and not retained_merge
        or row.get('source') != source
        or row.get('client_device_id') != client_device_id
    ):
        if expired and not row.get('deleted') and row.get('source') == source:
            # Only the device differs. Count what the server holds, after this answer, which never changes.
            record_wal_device_shadow.launch(
                store=store,
                uid=uid,
                cid=conversation_id,
                content_id=content_id,
                paths=paths,
                source=source,
                device=client_device_id,
                session_id=recording_session_id,
                artifacts=lambda: artifacts_for(store),
            )
            if (
                replay_pin is not None
                and recording_session_id
                and record_wal_device_shadow.same_platform(row.get('client_device_id'), client_device_id)
            ):
                refused_speech.launch(
                    clock=measurement_clock,
                    store=store,
                    uid=uid,
                    sid=recording_session_id,
                    cid=conversation_id,
                    source=source,
                    device=row['client_device_id'],
                    content_id=content_id,
                    paths=paths,
                    go='changed',
                )
        return _pending(RecordUploadWait.OWNER_CONTEXT_MISMATCH)
    content, _ = record_identity(uid, conversation_id)

    consider_recovery = (
        expired
        and (recovery_file_ids or coverage_recovery_handle)
        and replay_pin is None
        and not record_wal_handoff.handoff_enabled()
        and record_wal_settle_enabled()
        and client_device_id
        and conversation_id != '-'
    )

    def read(tx):
        generation = tx.check_privacy(uid, (conversation_id,))
        prior = tx.get('content', f'{uid}/{content_id}')
        if prior.get('dispatch_protocol') == 'batch_v1' and prior.get('job_id') == 'bp_' + content:
            return prior, [], None, False, False, False
        intake = tx.get('intakes', 'bp_' + content)
        jobs = [tx.get('jobs', segment) for segment in intake.get('segment_ids', [])]
        if (
            not all(jobs)
            and intake.get('owner_cancelled_at') is None
            and time() - float(intake.get('accepted_at') or 0) > RECEIPT_RETENTION.total_seconds()
            and all(
                job.get('owner_id') == uid
                and job.get('privacy_generation') == generation
                and job.get('audio_erased_at') is None
                for job in jobs
                if job
            )
        ):
            # Admission writes the receipt and every unit together, and a unit outlives its admission
            # by RECEIPT_RETENTION: past that an absent unit has expired, before it one was lost.
            # The rest cannot prove the whole recording: answer as if the receipt had expired too.
            jobs = []
        coalesced = bool(intake.get('coalesce_group'))
        # Reuse the canonical receipt check for committed, same-owner units in
        # this privacy generation. It proves readiness, never these WAL bytes.
        owner_key = privacy_owner_key(uid) if consider_recovery else None
        can_defer = (
            owner_key
            and coverage_recovery_canary(owner_key)
            and recovery_file_ids
            and row.get('record_audio_closed') is True
            and row.get('private_cloud_sync_enabled') is True
            and not has_retained_custody(row)
            and not prior
            and not coalesced
            and intake.get('total_files')
            and intake.get('lane')
            and read_pin(tx.get('owners', owner_key)).engine == 'python'
            and tx.get('content', f'{uid}/{content}').get('engine') != 'go'
            and duplicate_ledger.completed_alias_status(tx, uid, conversation_id, content, intake, generation)
        )
        job_route = (
            expired
            and recording_session_id
            and not (jobs or prior or coalesced or coverage_recovery_handle)
            and pending_job_route(
                tx,
                uid,
                conversation_id,
                recording_session_id,
                source,
                client_device_id,
                now=datetime.fromtimestamp(time(), timezone.utc),
            )
        )
        attested = record_wal_packet_diff.current_attestation(intake, row)
        return prior, jobs, attested, coalesced, bool(can_defer), job_route

    try:
        prior, jobs, attestation, coalesced, can_defer, job_route = await run_blocking(db_executor, store.run, read)
    except BatchPrivacyBlocked as error:
        return _privacy_blocked(error)
    claims = capture_claims or {}
    proof_args = (store, uid, conversation_id, source, client_device_id, content_id, recording_session_id)
    positioned = record_wal_duplicate.has_positions(claims)
    if positioned:
        capture_claims = record_wal_duplicate.legacy_claims(claims, len(paths))

    async def replay_receipt(original_claims=claims):
        # Validate the original request against the durable receipt, including
        # its owner, privacy generation, terminal witness and file identities.
        try:
            status = await record_wal_duplicate.replay(*proof_args, original_claims)
        except Exception:
            return _pending(RecordUploadWait.RECEIPT_STATUS_READ_FAILED, content)
        return start_response(status) if status else _pending(RecordUploadWait.RECEIPT_STATUS_MISSING, content)

    if RECEIPT_FIELD in prior:
        return await replay_receipt()
    # Authorize against the same resolved target used for the read and handoff.
    coverage_recovery = (
        coverage_recovery_handle is not None
        and client_device_id
        and conversation_id
        and verify_coverage_recovery_handle(
            coverage_recovery_handle, uid, client_device_id, conversation_id, content_id
        )
    )
    if retained_merge:
        response = _pending(RecordUploadWait.AUDIO_COVERAGE_UNPROVEN, content)
        response.coverage_wait_conversation = conversation_id
        if coverage_recovery:
            response.headers[RECOVERY_HEADER] = 'retain'
        return response
    part_candidate = (
        expired
        and recording_session_id
        and not (prior or coalesced or coverage_recovery_handle)
        and not row.get('record_wal_handoff_present')
        and default_on('SYNC_PART_CUSTODY')
    )

    detached = (
        session_only
        and park_start is not None
        and evidence is not None
        and client_device_id
        and (replay_pin is None or go_park)
        and not (coalesced or coverage_recovery_handle)
        # Native intake can restore ring metadata before Dart retries. It is
        # additive evidence, never a reason to acknowledge or drop a cut.
        and (
            not claims
            or (
                len(claims) == len(paths)
                and all(c.get('position', {}).get('kind') in ('live', 'drain') for c in claims.values())
            )
        )
        and (
            not prior
            or (prior.get('dispatch_protocol') == 'batch_v1' and not prior.get('record_content_id'))
            or (go_park and prior.get('status') == 'go_session_receipt' and not prior.get('record_content_id'))
        )
        and _after_sealed_record(uid, conversation_id, row, jobs, park_start)
    )
    if go_park and not detached:
        return go_session_intake.record_refusal(OWNER, 'go_record_target')
    if (expired or detached) and recording_session_id:
        # A resume replaces the conversation's latest marker, but each
        # earlier session keeps its own immutable, user-scoped binding.
        try:
            binding = await run_blocking(
                db_executor,
                recording_sessions.get_recording_session,
                uid,
                recording_session_id,
                firestore_client=store.client,
            )
        except (KeyError, ValueError):
            return _custody_conflict(_ConflictBranch.SESSION_INVALID)
        except Exception:
            return _pending(RecordUploadWait.RECEIPT_STATUS_READ_FAILED, content)
        if not binding or binding['conversation_id'] != conversation_id:
            if go_park:
                return _custody_conflict(_ConflictBranch.SESSION_MISMATCH)
            # A rollover never authorizes an append. Either replay the already completed
            # native job for byte-proven input or keep the original mismatch response.
            proof = None
            if not binding:
                outcome = 'skip_missing_binding'
            elif not rollover_target or rollover_target != conversation_id:
                outcome = rollover_skip or 'skip_target'
            elif replay_pin is not None and not (
                rollover_s1 and rollover_unsigned is not None and rollover_unsigned.matches_moved_owner(uid, replay_pin)
            ):
                outcome = 'skip_pin_or_checkpoint'
            elif prior:
                outcome = 'skip_prior'
            elif not jobs:
                outcome = 'skip_no_jobs'
            elif coalesced:
                outcome = 'skip_coalesced'
            elif positioned or bool(claims) != rollover_s1:
                outcome = 'skip_capture_evidence'
            elif coverage_recovery_handle is not None or recovery_file_ids:
                outcome = 'skip_recovery'
            elif not client_device_id or source not in ('omi', 'phone'):
                outcome = 'skip_source_or_device'
            elif rollover_unsigned is not None and not (rollover_s1 and rollover_unsigned.selected(uid)):
                outcome = 'skip_not_selected'
            elif (
                rollover_unsigned is None
                and packet_diff_mode(uid) != 'enforce'
                and not (rollover_s1 and selected_s1_owner(uid))
            ):
                outcome = 'skip_not_selected'
            else:
                if rollover_s1 and rollover_unsigned is None:
                    proof = record_wal_rollover.ProofDiagnostics()
                status, outcome = await record_wal_rollover.completed(
                    *proof_args,
                    binding['conversation_id'],
                    paths,
                    lambda: artifacts_for(store),
                    claims=claims or None,
                    unsigned=rollover_unsigned,
                    proof=proof,
                )
                if outcome == 'privacy_blocked':
                    return _privacy_blocked()
                if outcome == 'storage_failed':
                    return _pending(RecordUploadWait.RECEIPT_STATUS_READ_FAILED, content, path='retain_original')
                if status:
                    response = start_response(status)
                    if outcome == 'stored':
                        handoff_committed()
                        upload_response_attribution.mark_rollover(
                            response, 'stored', s1=True, unsigned=rollover_unsigned is not None
                        )
                        return response
                    receipt_replayed()
                    upload_response_attribution.mark_rollover(
                        response, 'replayed', s1=rollover_s1, unsigned=rollover_unsigned is not None
                    )
                    return response
            if binding and not (prior or coalesced or coverage_recovery_handle or recovery_file_ids):
                accepted = await late_rollover.accept(
                    store=store,
                    uid=uid,
                    sid=recording_session_id,
                    cid=conversation_id,
                    source=source,
                    device=client_device_id,
                    content_id=content_id,
                    clock=measurement_clock,
                    paths=paths,
                    pin=replay_pin,
                    admit=late_admit,
                )
                if accepted is not None:
                    return accepted
            if binding and part_candidate:
                accepted = await offer_parts()
                if accepted is not None:
                    return accepted
            record_wal_metrics.observe_phone_clock(measurement_clock)
            response = _custody_conflict(_ConflictBranch.SESSION_MISMATCH)
            if proof is not None and outcome == 'not_attested':
                setattr(response, 's1_proof', proof.reason)
            upload_response_attribution.mark_rollover(
                response, outcome, s1=rollover_s1, unsigned=rollover_unsigned is not None
            )
            if binding:
                refused_speech.launch(
                    clock=measurement_clock,
                    store=store,
                    uid=uid,
                    sid=recording_session_id,
                    cid=conversation_id,
                    source=source,
                    device=client_device_id,
                    content_id=content_id,
                    paths=paths,
                    go=None if replay_pin is None else 'same',
                )
            return response
    if detached and evidence is not None:
        # A marker can belong to a sibling. A processing receipt stays on
        # the existing settlement path below, where upload retries can make progress.
        held = None
        if row.get('record_wal_handoff_present'):
            try:
                held = await record_wal_handoff.handoff(
                    store=store,
                    uid=uid,
                    cid=conversation_id,
                    paths=paths,
                    source=source,
                    device=client_device_id,
                    replay_only=True,
                    content_id=content_id,
                )
            except BatchPrivacyBlocked as error:
                return _privacy_blocked(error)
            except Exception:
                return _pending(RecordUploadWait.RECEIPT_STATUS_READ_FAILED, content)
            if held and held.get('status') == 'completed':
                handoff_committed()
                return covered_response()
        if go_park and held is not None:
            return go_session_intake.record_refusal(OWNER, 'go_record_target')
        if held is None:
            record_wal_metrics.park_after_seal.inc()
            evidence.detached_record = conversation_id
            return None
    if expired and coverage_recovery_handle is not None and not coverage_recovery:
        return _custody_conflict(_ConflictBranch.RECOVERY_INVALID)
    position_proof = positioned and record_wal_duplicate.positions_enabled()
    if position_proof:
        duplicate_mode = 'settle' if record_wal_duplicate.position_mode(uid) == 'settle' else 'off'
        shadow_slot = None
    else:
        duplicate_mode, shadow_slot = record_wal_duplicate.select(uid, content_id)
        if positioned:
            claims = capture_claims
    if duplicate_mode == 'settle' and not prior and jobs and client_device_id and claims:
        try:
            status = await record_wal_duplicate.evaluate(
                *proof_args, paths, claims, duplicate_mode, positioned=position_proof
            )
        except Exception:
            return _pending(RecordUploadWait.ALIAS_WRITE_FAILED, content)
        if status is not None:
            return start_response(status)
    envelope_allowed = _envelope_settlement_allowed(position_proof, duplicate_mode, claims)
    # Strict coverage may unlink the staged paths. Verify eligibility for
    # exact-original handoff before decode, including on a negative memo hit.
    oldest_capture = None
    if can_defer and envelope_allowed:
        try:
            files = await run_blocking(sync_executor, record_wal_handoff.inspect_files, paths)
            captures = [job.get('capture_at') for job in jobs]
            if files and captures and all(type(t) in (int, float) and 0 < t < float('inf') for t in captures):
                # Check both the admitted filename clock and the WAL header.
                oldest_capture = min(
                    min(captures),
                    min(get_timestamp_from_path(str(path)) for path in paths),
                    min(entry['capture_start'] for entry in files),
                )
        except (ValueError, OSError):
            pass
    # SCA-9435 F2: the 5% coverage-recovery cohort may settle its quota reservation
    # inside this request only when the record is closed and every unit is committed.
    # Deciding that here, before _answer_registered_upload, lets us preserve the staged
    # originals via zero-copy hard-link into a tempdir before _covered()'s decode
    # removes them (SCA-9435 Codex P2 #4998094457); the handoff and the settlement
    # outcome both need the raw bundle, not the decoded WAV. When the gate is False
    # we never call handoff(admit_recovery=True), so an open or uncommitted record
    # cannot leak a 202 polling receipt that never retries settlement (F2).
    # A conversation marker can belong to a sibling. The normal handoff below
    # checks this exact bundle first and marks any held receipt handoff_held.
    sibling_allowed = not (expired and row.get('record_wal_handoff_present')) or oldest_capture is not None
    recovery_settle_ready = bool(
        coverage_recovery
        and record_wal_settle_enabled()
        and envelope_allowed
        and row.get('record_audio_closed')
        and jobs
        and all(job.get('state') == 'committed' for job in jobs)
        and sibling_allowed
    )
    recovery_paths = paths
    recovery_tmpdir = None
    defer_archive = bool(part_candidate and jobs and row.get('record_audio_closed'))
    if recovery_settle_ready or defer_archive:
        try:
            recovery_tmpdir, recovery_paths = await run_blocking(sync_executor, _preserve_recovery_paths, paths)
        except Exception:
            # A preservation failure must not change the normal answer; fall back to
            # the original paths and let the standard retryable 503 apply.
            if defer_archive:
                return _custody_conflict(RecordUploadWait.AUDIO_COVERAGE_UNPROVEN)
            recovery_tmpdir = None
            recovery_paths = paths
            recovery_settle_ready = False
    # The coverage check removes the staged files. No await between here and the ``finally`` that drops the links.
    # A recovery grant can still settle the upload below, so it is not counted.
    kept = refused_speech.keep(content_id, paths) if expired and jobs and not coverage_recovery else None
    try:
        response = await _answer_registered_upload(
            store,
            uid,
            conversation_id,
            content_id,
            recovery_paths if defer_archive else paths,
            source,
            client_device_id,
            row,
            content,
            prior,
            jobs,
            before_coverage,
            envelope_allowed=envelope_allowed,
            attestation=attestation,
            coalesced=coalesced,
            expired=expired,
            gap_fill=replay_pin is None,
            wait_for_jobs=job_route == 'open' or bool(job_route and replay_pin is None),
            replay_receipt=replay_receipt if expired else None,
            defer_archive=defer_archive,
        )
        if (
            defer_archive
            and isinstance(response, _WaitResponse)
            and response.wait_reason == RecordUploadWait.AUDIO_COVERAGE_UNPROVEN
            and not response.handoff_held
        ):
            accepted = await offer_parts()
            return accepted if accepted is not None else _custody_conflict(RecordUploadWait.AUDIO_COVERAGE_UNPROVEN)
        if isinstance(response, _WaitResponse) and row.get('status') == 'in_progress':
            response.archive_record_open = True
        if (
            isinstance(response, _WaitResponse)
            and response.waiting_for_jobs
            and job_route
            and before_coverage is not None
            and (replay_pin is None and retry_partial_selected(content))
        ):
            from utils.batch_pipeline.retry_partial_upload import attempt

            await attempt(
                store,
                uid,
                conversation_id,
                recording_session_id,
                source,
                client_device_id,
                content_id,
                paths,
                continuation=job_route == "continuation",
            )
        if isinstance(response, _WaitResponse) and response.coverage_wait:
            response.coverage_wait_conversation = conversation_id
            if (
                not coverage_recovery
                and recovery_file_ids
                and oldest_capture is not None
                and not response.handoff_held
                and time() < coverage_recovery_park_at(None, oldest_capture)
            ):
                first = await run_blocking(
                    db_executor,
                    remember_recovery_waits,
                    client_device_id,
                    conversation_id,
                    recovery_file_ids,
                    int(time()),
                    read_first=True,
                )
                # A missing observation can delay parking, never issue a grant.
                response.awaiting_recovery = time() < coverage_recovery_park_at(first, oldest_capture)
        handoff_held = getattr(response, 'handoff_held', False)
        if (
            kept
            and isinstance(response, _WaitResponse)
            and response.coverage_checked
            and not (response.awaiting_recovery or handoff_held)
        ):
            refused_speech.launch(
                clock=measurement_clock,
                store=store,
                uid=uid,
                sid=recording_session_id,
                cid=conversation_id,
                source=source,
                device=client_device_id,
                content_id=content_id,
                go=refused_speech.UNPROVEN,
                links=kept,
            )
        if coverage_recovery and isinstance(response, _WaitResponse) and response.coverage_wait and not handoff_held:
            # A valid grant still works after the unsigned retry window. Only
            # extension-eligible records get the capture cutoff and paced retries.
            if can_defer:
                if oldest_capture is None or time() >= coverage_recovery_park_at(None, oldest_capture):
                    return _custody_conflict(_ConflictBranch.RECOVERY_NOT_READY)
                response.awaiting_recovery = True
            if expired and (
                not sibling_allowed
                or not envelope_allowed
                or not row.get('record_audio_closed')
                or not jobs
                or any(job.get('state') != 'committed' for job in jobs)
            ):
                # Exact replay already ran. A grant cannot turn an unready record into a receipt.
                return _custody_conflict(_ConflictBranch.RECOVERY_NOT_READY)
            if recovery_settle_ready:
                try:
                    held = await record_wal_handoff.handoff(
                        store=store,
                        uid=uid,
                        cid=conversation_id,
                        paths=recovery_paths,
                        source=source,
                        device=client_device_id,
                        admit_recovery=True,
                        content_id=content_id,
                    )
                except Exception as error:
                    record_wal_metrics.answers.labels('refused').inc()
                    branch = await _handoff_failure_branch(error)
                    if response.awaiting_recovery:
                        if isinstance(error, BatchPrivacyBlocked):
                            return _privacy_blocked(error)
                        if isinstance(error, record_wal_handoff.receipts.HandoffConflict) or branch == 'wal_invalid':
                            return _custody_conflict(_ConflictBranch.HANDOFF_CONFLICT)
                    # Keep the coverage wait's reason/memo, but name the handoff exit
                    # (capacity/privacy/wal_invalid/write) apart from a genuine coverage
                    # miss (SCA-7276).
                    capture_receipt_telemetry.rebranch(response, branch)
                else:
                    if held is not None:
                        handoff_committed()
                        # SCA-9435: a closed, fully committed record on the recovery lane
                        # settles its reservation immediately — the same envelope-v2 contract
                        # the normal handoff path uses at lines 1037-1055. recovery_settle_ready
                        # already witnessed the preconditions, so a non-completed held receipt
                        # must always run _settlement_outcome + settle; a 202 polling receipt
                        # cannot retry settlement and would leak the reservation until erasure.
                        if held.get('status') == 'completed':
                            return covered_response()
                        outcome, speech, memo, key, identity = await _settlement_outcome(
                            uid, conversation_id, content_id, recovery_paths, jobs, store
                        )
                        if await record_wal_handoff.settle(
                            store=store, uid=uid, held=held, outcome=outcome, speech_seconds=speech
                        ):
                            return covered_response()
                        # A polling receipt cannot recheck coverage or retry a failed
                        # check/settlement write. Keep the originals and their
                        # reservation, and let the phone retry.
                        retry = _coverage_pending(uid, conversation_id, content, key, identity, memo=memo)
                        retry.handoff_held = True
                        if outcome in ('check_failed', record_wal_settle.COVERED):
                            retry.awaiting_recovery = response.awaiting_recovery
                        retry.coverage_wait_conversation = conversation_id
                        if replay_pin is not None:
                            go_session_intake.count_record_refusal(OWNER)
                        return retry
        if replay_pin is not None and response.status_code == 503:
            go_session_intake.count_record_refusal(OWNER)
    finally:
        if kept:
            kept.drop()
        if recovery_tmpdir is not None:
            await run_blocking(sync_executor, recovery_tmpdir.cleanup)
    if response.status_code == 503 and not prior and not handoff_held:
        await record_wal_settle_shadow.observe(uid=uid, row=row, paths=paths, jobs=jobs, store=store)
        if duplicate_mode == 'shadow' and client_device_id:
            await record_wal_duplicate.evaluate(*proof_args, paths, claims, 'shadow', shadow_slot)
    await record_wal_sample.observe(
        store=store,
        uid=uid,
        cid=conversation_id,
        source=source,
        device=client_device_id,
        paths=paths,
        content_id=content_id,
        claims=capture_claims or {},
        status_code=response.status_code,
        has_jobs=bool(jobs or prior or row.get('record_wal_handoff_present')),
    )
    return response


def _preserve_recovery_paths(paths) -> tuple[tempfile.TemporaryDirectory[str], list[str]]:
    """Zero-copy hardlink (or copy fallback) staged originals into a temp dir off the event loop."""
    tmpdir = tempfile.TemporaryDirectory(prefix='omi-wal-recovery-')
    try:
        preserved: list[str] = []
        for index, original in enumerate(paths):
            # Scope each copy under its own numeric subdir so duplicate basenames
            # cannot collide; handoff still sees the exact original basename.
            subdir = Path(tmpdir.name) / str(index)
            subdir.mkdir()
            destination = subdir / Path(original).name
            try:
                os.link(original, destination)
            except OSError:
                shutil.copy2(original, destination)
            preserved.append(str(destination))
        return tmpdir, preserved
    except Exception:
        tmpdir.cleanup()
        raise


def _envelope_settlement_allowed(position_proof: bool, duplicate_mode: str, claims) -> bool:
    """Envelope settlement never stands in for a source-position proof (SCA-5807 design review).

    A positioned upload in an active position cohort settles only by its own
    proof, and any measured position conflict rules the envelope out too.
    """
    if not position_proof:
        return True
    if duplicate_mode == 'settle':
        return False
    measured = getattr(claims, 'measured', None) or {}
    return not any(outcome == 'conflict' and seconds > 0 for (_, outcome), seconds in measured.items())


async def _settlement_outcome(
    uid, conversation_id, content_id, paths, jobs, store
) -> tuple[str, float, str, str | None, tuple[int, int] | None]:
    """v2 proof for a committed hold. Uncovered outcomes are memoized under the
    coverage-wait key (same bytes, same record units); never raises."""
    try:
        identity = _upload_identity(paths) if coverage_wait_memo_enabled() else None
        key = None
        if identity is not None:
            key = 'envelope_v2:' + _coverage_wait_key(uid, conversation_id, content_id, jobs, identity)
        if key is not None and await run_blocking(db_executor, cached_coverage_wait, key):
            return 'memo_uncovered', 0.0, 'hit', key, identity
        outcome, speech = await record_wal_handoff.coverage(paths, jobs, store)
        if key is not None and outcome in record_wal_settle.UNCOVERED:
            await run_blocking(db_executor, remember_coverage_wait, key)
        return outcome, speech, 'miss' if key is not None else 'off', key, identity
    except Exception as error:
        logger.warning('event=record_wal_settle outcome=check_failed exception_type=%s', type(error).__name__)
        return 'check_failed', 0.0, 'off', None, None


def _coverage_pending(uid, conversation_id, content, key, identity, *, memo):
    response = _pending(RecordUploadWait.AUDIO_COVERAGE_UNPROVEN, content, path='coverage', memo=memo)
    owner = _record_key(uid, conversation_id)
    if owner is not None and key is not None and identity is not None:
        response.retry_coverage = (owner, key, identity[1])
    return response


async def _answer_registered_upload(
    store,
    uid,
    conversation_id,
    content_id,
    paths,
    source,
    client_device_id,
    row,
    content,
    prior,
    jobs,
    before_coverage,
    envelope_allowed=True,
    attestation=None,
    coalesced=False,
    expired=False,
    gap_fill=True,
    wait_for_jobs=False,
    replay_receipt=None,
    defer_archive=False,
) -> JSONResponse:
    # A prior native alias already has a proven disposition. New originals need
    # their own custody/status handle, never that old job's completed status.
    hold = (
        not defer_archive
        and not prior
        and (record_wal_handoff.handoff_enabled() or row.get('record_wal_handoff_present'))
    )
    settling = hold and record_wal_settle_enabled()
    replay_only = expired and not settling
    if replay_only:
        # The record marker is not proof for these bytes. Recover a lost
        # acknowledgment only by exact bundle lookup, never a new reservation.
        hold = not prior and row.get('record_wal_handoff_present')
    if settling and not envelope_allowed:
        # Only the source-position proof may release this copy; it did not.
        record_wal_metrics.settlements.labels('position_proof_required').inc()
        if row.get('record_wal_handoff_present'):
            return _pending(RecordUploadWait.AUDIO_COVERAGE_UNPROVEN, content, path='settle')
        hold = False
    elif settling and (not row.get('record_audio_closed') or any(job.get('state') != 'committed' for job in jobs)):
        # Phase 2 never settles until the record is closed and every unit has
        # committed: until then a unit can trail or still fail. A held receipt is
        # only polled, never re-checked, so keep phone custody with a retry answer
        # and the phone's retry settles it later.
        reason = 'deferred_open_record' if not row.get('record_audio_closed') else 'record_jobs_pending'
        record_wal_metrics.settlements.labels(reason).inc()
        if row.get('record_wal_handoff_present'):
            # Handoff owns this record, so the legacy coverage path must not run.
            return _pending(RecordUploadWait.AUDIO_COVERAGE_UNPROVEN, content, path='settle')
        hold = False
    if hold:
        try:
            held = await record_wal_handoff.handoff(
                store=store,
                uid=uid,
                cid=conversation_id,
                paths=paths,
                source=source,
                device=client_device_id,
                replay_only=replay_only,
                content_id=content_id,
            )
        except Exception as error:
            branch = await _handoff_failure_branch(error)
            if expired:
                if isinstance(error, BatchPrivacyBlocked):
                    return _privacy_blocked(error)
                if isinstance(error, record_wal_handoff.receipts.HandoffConflict) or branch == 'wal_invalid':
                    return _custody_conflict(_ConflictBranch.HANDOFF_CONFLICT)
                if replay_only:
                    return _pending(RecordUploadWait.RECEIPT_STATUS_READ_FAILED, content, path='settle')
                # A transient storage/quota failure has no durable receipt.
                return _pending(RecordUploadWait.ALIAS_WRITE_FAILED, content, path=branch)
            record_wal_metrics.answers.labels('refused').inc()
            # The exact-original handoff failed; capacity, privacy and
            # malformed-WAL refusals are not write failures, so the branch split
            # keeps them out of the write count (SCA-7276).
            response = _pending(RecordUploadWait.AUDIO_COVERAGE_UNPROVEN, content)
            capture_receipt_telemetry.rebranch(response, branch)
            return response
        if replay_only and held is None:
            # The marker can belong to a sibling WAL. Only independent proof
            # against committed units can release this copy after rollback.
            if not envelope_allowed or not jobs or any(job.get('state') != 'committed' for job in jobs):
                return _custody_conflict(_ConflictBranch.REPLAY_NOT_READY)
            gap_fill = False
            before_coverage = None
        if held is not None:
            handoff_committed()
            if held.get('status') == 'completed':
                return covered_response()
            if settling:
                # The record is closed with every unit committed (checked above).
                # Contract B29: the exact originals are committed before any
                # decode, so a failed check below only leaves them held and pending.
                outcome, speech, memo, key, identity = await _settlement_outcome(
                    uid, conversation_id, content_id, paths, jobs, store
                )
                if await record_wal_handoff.settle(
                    store=store, uid=uid, held=held, outcome=outcome, speech_seconds=speech
                ):
                    return covered_response()
                # A failed proof or commit is not a negative coverage verdict.
                # Polling cannot retry either operation, even on an old upload.
                pending = held.get('reason_code') == record_wal_handoff.receipts.PENDING_REASON
                if outcome == 'check_failed':
                    response = _pending(RecordUploadWait.COVERAGE_CHECK_FAILED, content, path='settle')
                elif outcome == record_wal_settle.COVERED and pending:
                    response = _pending(RecordUploadWait.ALIAS_WRITE_FAILED, content, path='settle')
                elif pending or outcome in record_wal_settle.UNCOVERED or outcome == 'memo_uncovered':
                    response = _coverage_pending(uid, conversation_id, content, key, identity, memo=memo)
                else:
                    return start_response(held)
                response.handoff_held = True
                return response
            return start_response(held)

    if before_coverage is not None and not defer_archive:
        await before_coverage(hint_cid=conversation_id)
    from utils.batch_pipeline.record_lease_append import rearm_partial, retain_upload

    coverage_key = identity = None
    if coverage_wait_memo_enabled():
        identity = _upload_identity(paths)
        if identity is not None:
            coverage_key = _coverage_wait_key(uid, conversation_id, content_id, jobs, identity)
    # A copy only its source-position proof may release (envelope_allowed False) is not
    # released by packet identity either.
    packet_mode = packet_diff_mode(uid) if jobs and not prior and client_device_id and envelope_allowed else 'off'
    if packet_mode == 'enforce' and coverage_key is not None:
        # A miss memoized before enforcement never ran the packet diff. Still 64 hex:
        # the coverage-wait ticket embeds the key and only verifies that shape.
        coverage_key = hashlib.sha256(('packet_diff_v1:' + coverage_key).encode()).hexdigest()
    memo_checked = False
    if coverage_key is not None and record_wait_memo_first_enabled() and not prior and jobs:
        # Fast path: the same bytes were already compared against these same
        # record units and lost, so the copy below would be a create-only no-op
        # and the decode/fetch would repeat a proven negative. Answer before
        # either. The partial wake still runs: it is what lets the record
        # discover chunks it already holds, and dropping it would trade one
        # kind of wasted work for slower delivery.
        memo_checked = True
        if await run_blocking(db_executor, cached_coverage_wait, coverage_key):
            # The partial-run wake would admit Python custody; a Go-pinned
            # replay-pin fall-through (gap_fill=False) stays read-only.
            if gap_fill:
                await rearm_partial(uid, conversation_id, row, store)
            return _coverage_pending(uid, conversation_id, content, coverage_key, identity, memo='hit')
    if gap_fill:
        await retain_upload(uid, conversation_id, row, paths, store)
    if prior.get('dispatch_protocol') == 'batch_v1' and prior.get('job_id') == 'bp_' + content:
        status = await run_blocking(db_executor, durable_status, store, uid, prior['job_id'])
        return start_response(status) if status else _pending(RecordUploadWait.RECEIPT_STATUS_MISSING, content)
    if prior:
        return _pending(RecordUploadWait.CONTENT_RECEIPT_CONFLICT, content)
    if not jobs:
        # Never for a Go-pinned owner: gap fill would admit new record custody.
        if gap_fill and gap_fill_enabled(uid):
            # A closed record whose retained tail never landed cannot admit;
            # write this owner WAL's missing span so the drain's next normal
            # pass can. Option A (RECORD_RETAINED_ACK): once the server holds
            # a byte-exact durable copy of every WAL sample, answer the covered
            # 200 so the phone releases this batch and sends the next one.
            # Otherwise the answer is the same 503.
            _, acked = await record_gap_fill.run_gap_fill(
                uid=uid,
                conversation_id=conversation_id,
                paths=paths,
                wal_content_id=content_id,
                store=store,
            )
            if acked:
                if before_coverage is not None:

                    def acknowledge():
                        if archive_links.enabled():
                            store.run(lambda tx: archive_links.covered(tx, uid, content_id, [conversation_id]))

                    await run_blocking(db_executor, acknowledge)
                return covered_response()
        if expired:
            owner = (uid, conversation_id, source, client_device_id)
            path = 'conversation' if wait_for_jobs else await unadmitted_wait(store, *owner)
            if path:
                return _pending(
                    RecordUploadWait.RECORD_JOBS_MISSING, content, path=path, memo='off', waiting_for_jobs=True
                )
            return _custody_conflict(RecordUploadWait.RECORD_JOBS_MISSING)
        return await conversation_pending(RecordUploadWait.RECORD_JOBS_MISSING, uid, conversation_id)
    if (
        coverage_key is not None
        and not memo_checked
        and await run_blocking(db_executor, cached_coverage_wait, coverage_key)
    ):
        # Memo disabled at the fast path, or a receipt/jobs branch kept this
        # request below it: the identical check still answers without decoding.
        return _coverage_pending(uid, conversation_id, content, coverage_key, identity, memo='hit')
    failure_reason = RecordUploadWait.ARTIFACT_LOOKUP_FAILED
    shadow_handle = None
    try:
        packets = record_wal_packet_diff.PacketDiff('off')
        if packet_mode == 'shadow':
            # Read only local staged files before _covered() removes them; network diff runs detached after.
            shadow_handle = await record_wal_packet_diff.prepare_shadow(paths)
        elif packet_mode != 'off':
            # Before the PCM check: its decode removes the staged files the diff hashes.
            packets = await record_wal_packet_diff.evaluate(
                mode=packet_mode,
                uid=uid,
                cid=conversation_id,
                source=source,
                device=client_device_id,
                paths=paths,
                store=store,
                attestation=attestation,
                jobs=jobs,
                artifacts_factory=lambda: artifacts_for(store),
                coalesced=coalesced,
            )
        covered = packet_mode == 'enforce' and packets.state == 'matched'
        if not covered:
            artifacts = await run_blocking(storage_executor, artifacts_for, store)
            failure_reason = RecordUploadWait.COVERAGE_CHECK_FAILED
            covered = await run_blocking(sync_executor, _covered, paths, jobs, artifacts)
            if packets.state != 'off':
                record_wal_metrics.packet_diff_pcm.labels(packets.state, 'covered' if covered else 'miss').inc()
        if shadow_handle is not None:
            record_wal_packet_diff.launch_shadow(
                shadow_handle,
                covered=covered,
                uid=uid,
                cid=conversation_id,
                source=source,
                device=client_device_id,
                paths=paths,
                store=store,
                attestation=attestation,
                jobs=jobs,
                artifacts_factory=lambda: artifacts_for(store),
                coalesced=coalesced,
            )
            shadow_handle = None
        if not covered:
            if packet_mode == 'enforce' and packets.state in record_wal_packet_diff.RETRYABLE:
                # A PCM miss cannot resolve an interrupted packet proof. Keep
                # retries possible after expiry, without a memo or coverage ticket.
                return _pending(RecordUploadWait.COVERAGE_CHECK_FAILED, content, path='coverage', memo='off')
            if coverage_key is not None:
                await run_blocking(db_executor, remember_coverage_wait, coverage_key)
            return _coverage_pending(
                uid, conversation_id, content, coverage_key, identity, memo='miss' if coverage_key else 'off'
            )

        if defer_archive and before_coverage is not None:
            await before_coverage(hint_cid=conversation_id)

        def alias(tx) -> bool | None:
            """True publishes the alias, False conflicts, None preserves a concurrent receipt."""
            if not record_wal_handoff.receipts.python_owns_recording(tx, uid, content, content_id):
                return False
            current = tx.get('content', f'{uid}/{content_id}')
            original = tx.get('content', f'{uid}/{content}')
            tx.check_privacy(uid, (conversation_id,))
            if original.get('dispatch_protocol') != 'batch_v1' or original.get('job_id') != 'bp_' + content:
                return False
            if current and current.get('job_id') != original.get('job_id'):
                return False
            if RECEIPT_FIELD in current:
                # Another request settled this job after the initial read.
                # Never overwrite its receipt or trust the alias alone.
                return None
            tx.put(
                'content',
                f'{uid}/{content_id}',
                {
                    **(original | packets.receipt()),
                    'record_content_id': content,
                    'expires_at': datetime.now(timezone.utc) + timedelta(days=LEDGER_RETENTION_DAYS),
                },
            )
            return True

        failure_reason = RecordUploadWait.ALIAS_WRITE_FAILED
        published = await run_blocking(db_executor, store.run, alias)
        if published is None and expired and replay_receipt is not None:
            return await replay_receipt()
        if not published:
            return _pending(RecordUploadWait.ALIAS_CONFLICT, content)
        failure_reason = RecordUploadWait.RECEIPT_STATUS_READ_FAILED
        status = await run_blocking(db_executor, durable_status, store, uid, 'bp_' + content)
        return start_response(status) if status else _pending(RecordUploadWait.RECEIPT_STATUS_MISSING, content)
    except Exception:
        # An erased/missing manifest cannot prove WAL coverage. Retain it;
        # never translate a storage/privacy failure into legacy compute.
        return _pending(failure_reason, content)
    finally:
        if shadow_handle is not None:
            shadow_handle.release()
