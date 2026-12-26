"""Flagged sync admission. Failures never fall through to the legacy dispatcher."""

import asyncio
from dataclasses import replace
from functools import partial
import hashlib
import io
import logging
import os
import shutil
import tempfile
import time
import wave

from fastapi import HTTPException
from fastapi.responses import JSONResponse

from config import firestore_read_pair as read_pair
from config import mobile_late_upload
from config.account_cloud_sync import account_cloud_sync_setting
from config.batch_pipeline import Priority, known_unsupported_batch_language, language_inheritance_enabled, priority_for
from config.batch_pipeline import python_intake_refused
from config.batch_pipeline_language import (
    MULTILINGUAL_PROFILE,
    admission_language_exclusion_enabled,
    admission_language_sample_enabled,
    batch_admission_language,
    declared_language,
    go_session_language,
    guarded_unit_provider_enabled,
    profile_inherited_language,
    unsupported_declaration_kept,
)
from config.batch_pipeline_vendor_overflow import (
    legacy_capacity_fallback_enabled,
)
from config.policy import BatchUnitPolicy, resolve_batch_policy
from config.batch_pipeline_coverage_wait import decode_failure_memo_enabled, decode_failure_terminal_refusal_enabled
from config.batch_pipeline_providers import provider_config
from config.firestore_read_levers import lever_enabled
from config.go_batch import byok_held_on_python, byok_sync_route_contains, session_log_configured
from config.prerecorded_language import language_guard_enabled, language_class
from config.reliability_experiments import enabled as experiment
from config.policy.kill_switches import cloud_admission_enabled
from config.request_clock import context_fields
from config.stt_cap_dispatch import offline_enforcement_enabled
from config.stt_provider_policy import normalized_stt_language, PARAKEET_SUPPORTED_LANGUAGES_BY_MODEL
from database import archive_links
from database import batch_pipeline_allowance_hold as allowance_hold
from database.batch_engine_pin import EnginePin, requires_python_byok
from database import record_wal_duplicate as wal_duplicate
from database import record_wal_handoff as wal_receipts
from database.batch_pipeline_intake import admit, cache_completed
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.privacy_check_metrics import STATUS_SKIP
from utils.batch_pipeline.artifact_reads import status_read_budget
from database.batch_pipeline_recovery_fence import RecoveryFence
from database.batch_pipeline_store import FirestoreStore
from database.batch_pipeline_shadow_hook import shadow_from_env
from database.sync_record_wait_cache import cached_decode_failure, remember_decode_failure
from database.sync_ledger import (
    BATCH_PARTIAL_STATUS,
    is_valid_completed_sync_content_result,
    is_valid_partial_sync_content_result,
)
from utils.batch_pipeline.artifact_policy import artifacts_for
from utils.batch_pipeline.audio import AudioUnit, with_context
from utils.batch_pipeline import frame_outcomes, pcm_overlap, wal_overlap
from utils.batch_pipeline.capture_decode import (
    AUDIO_DECODE_FAILED_DETAIL,
    is_deterministic_decode_failure,
)
from utils.sync import future_capture_request
from utils.sync.future_capture_request import Outcome as FutureCaptureOutcome
from utils.sync.receipt_clock import (
    FutureCaptureRefused,
    FutureCaptureRetry,
)
from utils.batch_pipeline.repair_lineage import language_proof, lineage_record
from utils.batch_pipeline.packing_counterfactual import IntakePacking
from utils.capture.batch_coverage import covered_response
from utils.capture.sync_coverage import legacy_audio_trim
from utils.sync.source_reuse_decode import decode_for_intake, eligible as source_reuse_eligible
from utils.sync.receipt_provenance import upload_run
from config.refactor_modes import serving_for
from utils.batch_pipeline.contracts import ProjectionBinding, WorkItem, WorkResult
from utils.batch_pipeline.erased_receipt import batch_receipt_response
from utils.batch_pipeline.intake_outcome import IntakeRouteEvidence
from utils.batch_pipeline.go_session_intake import admit_session_upload
from utils.batch_pipeline.intake_support import (
    next_unit,
    select_intake_route,
    source_decode_context,
    sync_unavailable_response,
    start_response as start_response,
    upload_capture_trust,
    upload_decoder,
)
from utils.batch_pipeline.intake_silence import (
    MAX_VAD_SCAN_SECONDS,
    inspect_intake_audio,
    intake_silence_drop_enabled,
    silence_duration,
)
from utils.batch_pipeline.merge import _backlog_held  # pyright: ignore[reportPrivateUsage]
from utils.batch_pipeline.owner_cancel import cancelled_status
from database.outbox import Outbox, OutboxKind, outbox_for
from utils.batch_pipeline import (
    backlog_release,
    fresh_class,
    go_engine,
    go_backfill,
    go_session_intake,
    gpu_overflow,
    live_receipt_overlap,
)
from utils.batch_pipeline.provider_stt_admission import SttRoute, provider_enqueue
from utils.batch_pipeline.route_selection import select_route
from utils.sync import designed_refusal, lanes, legacy_dark
from utils.sync.legacy_dark import LegacySyncMode
from utils.batch_pipeline.language_decision_reuse import ConversationLanguageMemo
from utils.batch_pipeline.language_metrics import record_admission_exclusion, record_route, record_sample_window
from utils.batch_pipeline.retention import batch_artifact_authorize
from utils.batch_pipeline.scheduler import Scheduler, owner_key
from utils.executors import db_executor, run_blocking, storage_executor, sync_executor
from utils.metrics import OMI_PIPELINE_RECORD_WAIT_ANSWERS_TOTAL, OMI_PIPELINE_RECORD_WAIT_MEMO_HITS_TOTAL
from utils.observability import batch_rollout
from utils.observability.fallback import record_fallback
from utils.observability.stt_cap_dispatch import BATCH_ADMISSION_STAGE_SECONDS
from utils.sync.admission_responses import (
    owner_cancelled_response,
    privacy_blocked_response,
    sync_content_in_progress_response,
)
from utils.sync.stage import current_stage
from utils.sync.capture import chunk_identity
from utils.sync.deleted_conversation import (
    CONVERSATION_DELETED_REASON_CODE,
    confirm_only_user_deletions,
    deleted_conversation_result,
    is_conversation_deleted,
)

logger = logging.getLogger(__name__)
JOB_PREFIX = 'bp_'
# Every failed unit settled its one paid recovery without words and waits for a
# reviewed operator decision server-side. Released apps ACK `completed`.
HELD_REASON_CODE = 'batch_unit_held'
ALLOWANCE_HELD_REASON_CODE = 'allowance_held'


SAMPLE_SCAN_SECONDS = 600  # a sampled upload is held and classified whole up to this much audio; larger stays legacy
INTAKE_PROBE_SECONDS = 1.0


def _speech_windows(wav: bytes) -> list[bytes] | None:
    """All strict-VAD speech of a unit's first SAMPLE_SCAN_SECONDS as 30 s WAVs; None when silent.

    The first window is the vendor sample. Further windows cover the rest of the speech, the last
    overlapping its predecessor so every window is a full 30 s.
    """
    from utils.stt.local_vad import offline_pcm_speech_segments

    with wave.open(io.BytesIO(wav), 'rb') as source:
        if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1, 2, 16000):
            raise ValueError('speech sample requires 16kHz mono PCM16')
        pcm = source.readframes(SAMPLE_SCAN_SECONDS * 16000)
    return _pack_speech_windows(pcm, offline_pcm_speech_segments(pcm))


def _pack_speech_windows(pcm, spans):
    speech = b''.join(pcm[int(span['start'] * 16000) * 2 : int(span['end'] * 16000) * 2] for span in spans)
    if not speech:
        return None
    step = 30 * 32000
    windows = []
    for start in [0, *(min(start, len(speech) - step) for start in range(step, len(speech), step))]:
        output = io.BytesIO()
        with wave.open(output, 'wb') as target:
            target.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
            target.writeframes(speech[start : start + step])
        windows.append(output.getvalue())
    return windows


def _batch_admission(user: dict, target: dict) -> tuple[str | None, str | None]:
    """``batch_admission_language``, with a multilingual-profile upload classified on audio like an unknown one.

    Its admission language is 'multi' (never the conversation's supported pin) where legacy draining or dark
    admits it unsampled. Outside ``accept_upload``, which is at the type checker's complexity limit."""
    language, reason = batch_admission_language(user, target)
    if reason != MULTILINGUAL_PROFILE:
        return language, reason
    logger.info('event=batch_admission_language outcome=reclassified reason=%s', reason)
    return 'multi', 'unknown_multilingual_conversation'


def _sampled_refusal(target: dict, user: dict, evidence, reason: str = 'unknown_multilingual_conversation') -> None:
    """An unsafe, silent, refused-to-legacy or unclassified sample (or an admission exclusion) keeps legacy."""
    record_admission_exclusion(target.get('language') or user.get('language'), reason, legacy_available=True)
    if evidence is not None:
        evidence.language_excluded = True
    return None


def _private_sample_paths(paths: list[str]) -> tuple[str, list[str]]:
    """Link the caller's uploads under their own names for a decode that may refuse.

    WAL decode deletes its inputs; a sampled refusal hands the upload back to legacy,
    which must still stage these exact files (else FileNotFoundError -> 503 loop).
    """
    if len(set(paths)) != len(paths):
        # The router wrote every body under one repeated name to one file, so
        # an earlier body is already gone. Never acknowledge it; the phone keeps
        # its audio (the same fail-closed answer as an unsampled batch decode).
        raise ValueError('sampled upload repeats a filename')
    directory = tempfile.mkdtemp(prefix='omi-batch-sample-')
    try:
        linked = []
        for path in paths:
            target = os.path.join(directory, os.path.basename(path))
            try:
                os.link(path, target)
            except OSError:
                shutil.copy2(path, target)
            linked.append(target)
        return directory, linked
    except Exception:
        shutil.rmtree(directory, ignore_errors=True)
        raise


def _open_operator_intent(job: dict) -> bool:
    """A reviewed redrive/disposition is preparing or running for this unit."""
    # `completed` and an operator call that itself settled `failed_held` are closed;
    # prepared, running and any unknown state stay open.
    return any(
        isinstance(job.get(key), dict) and job[key].get('state') not in {'completed', 'failed_held'}
        for key in ('speech_redrive', 'terminal_disposition', 'silence_disposition')
    )


def _terminally_held(job: dict) -> bool:
    """The unit's one paid recovery settled without words; nothing automatic follows.

    Its encrypted artifacts stay server-side for a reviewed operator redrive, so
    a re-upload can neither change the outcome nor add a recovery path.
    """
    return (
        job.get('state') == 'quarantine_parked'
        or (job.get('state') == 'quarantined' and job.get('recovery_state') == 'failed_held')
        or (job.get('state') == 'dead' and job.get('dead_letter_reason') == 'held_expired')
    )


def _waiting_on_allowance(jobs: list[dict]) -> bool:
    """Every unit not yet committed is parked behind the monthly allowance, and at least one is."""
    waiting = [job for job in jobs if job.get('state') != 'committed']
    return bool(waiting) and all(job.get('state') == 'allowance_held' for job in waiting)


def _waiting_on_backlog_release(jobs: list[dict]) -> bool:
    """Every unit is transcribed, and at least one can commit only through the metered backlog release."""
    return all(job.get('state') in {'committed', 'result_ready'} for job in jobs) and any(
        job.get('state') == 'result_ready' and _backlog_held(job) for job in jobs
    )


def _held_status(jobs: list[dict]) -> tuple[str, str | None] | None:
    """Terminal or waiting answer for uploads whose failures are all held units."""
    from config.batch_pipeline import held_terminal_status_enabled

    failed = [
        job
        for job in jobs
        if _terminally_held(job)
        or (job.get('state') == 'quarantined' and job.get('recovery_state') not in {'held', 'prepared', 'running'})
    ]
    if not failed or not all(_terminally_held(job) for job in failed) or not held_terminal_status_enabled():
        return None
    # An operator intent or a sibling still in flight (including a quarantined
    # sibling whose own recovery is held/prepared/running) can still change
    # this upload; wait rather than sending the phone into a re-upload loop.
    if any(_open_operator_intent(job) for job in failed) or any(
        job.get('state') != 'committed' and not _terminally_held(job) for job in jobs
    ):
        return 'processing', None
    # Retained server audio is not a successful transcription receipt. Keep
    # the phone's only independent copy until every unit actually completes.
    return 'processing', HELD_REASON_CODE


def _deleted_conversation_status(ledger: dict, intake: dict, job_id: str) -> dict | None:
    result = ledger.get('result')
    if not isinstance(result, dict) or not (
        ledger.get('status') == 'completed' and is_valid_completed_sync_content_result(result)
    ):
        return None
    total = result['total_segments']
    return {
        'job_id': job_id,
        'status': 'completed',
        'completed_at': ledger.get('completed_at'),
        'lane': intake['lane'],
        'total_files': intake['total_files'],
        'total_segments': total,
        'processed_segments': total,
        'successful_segments': total,
        'failed_segments': 0,
        'errors': [],
        'result': deleted_conversation_result(total),
        'reason_code': CONVERSATION_DELETED_REASON_CODE,
        'poll_after_ms': 0,
    }


def _only_deleted_total(tx, uid: str, content_id: str) -> int | None:
    """Total segments of a completed receipt whose only privacy denials are user deletions."""
    ledger = tx.get('content', f'{uid}/{content_id}')
    result = ledger.get('result')
    if (
        ledger.get('status') != 'completed'
        or not isinstance(result, dict)
        or not is_valid_completed_sync_content_result(result)
    ):
        return None
    ids = [*(result.get('new_memories') or []), *(result.get('updated_memories') or [])]
    confirm_only_user_deletions(lambda one: tx.check_privacy(uid, one), ids)
    return result['total_segments']


def durable_status(store, uid: str, job_id: str, *, poll: bool = False) -> dict | None:
    if job_id.startswith(wal_receipts.JOB_PREFIX):
        authority_store = getattr(store, 'store', store)
        budget = status_read_budget.get()
        read_only = partial(authority_store.run_read_only, deadline=budget.deadline) if budget is not None else None
        return wal_receipts.read_status(
            authority_store.client, authority_store.namespace, uid, job_id, poll=poll, read_only=read_only
        )
    from database.batch_pipeline_artifact_missing import artifact_missing, REASON_CODE
    from utils.batch_pipeline.upload_coalescing import member_status

    spent_redrives: list[str] = []
    waits_for_release = False

    def read(tx):
        nonlocal waits_for_release
        waits_for_release = False
        spent_redrives.clear()  # a retried transaction reports only its own commit
        intake = tx.get('intakes', job_id)
        if not intake:
            return None
        if intake['owner_id'] != uid:
            raise HTTPException(status_code=403, detail='Not authorized to view this sync job')
        if intake.get('owner_cancelled_at') is not None:
            # The owner deleted this recording: never redrive or ACK it as processed.
            return cancelled_status(intake, job_id)
        if intake.get('coalesce_group'):
            return {'_coalescing_intake': intake}
        ledger = tx.get('content', f"{uid}/{intake['content_id']}")
        jobs = [tx.get('jobs', segment) for segment in intake['segment_ids']]
        if any(job.get('audio_erased_at') is not None for job in jobs):
            raise BatchPrivacyBlocked('recording_privacy_changed')
        # Polling sometimes redrives a job in this transaction, and partial or
        # complete results may expose conversation IDs. Keep both paths fenced.
        may_redrive = any(job.get('state') == 'dead' and job.get('merge_pending') for job in jobs)
        skip = poll and lever_enabled('bpp_status_skip', uid) and not ledger.get('result') and not may_redrive
        if not skip:
            sources = {
                value
                for job in jobs
                for value in (job.get('conversation_id'), job.get('capture_source_conversation_id'))
                if value
            }
            result_ids = ledger.get('result') or {}
            sources.update(result_ids.get('new_memories') or [])
            sources.update(result_ids.get('updated_memories') or [])
            try:
                tx.check_privacy(uid, sources, jobs[0].get('privacy_generation') if jobs else None)
            except BatchPrivacyBlocked as error:
                # Completed content whose conversation the user deleted is final:
                # ACK without IDs so the phone stops re-uploading deleted audio.
                # Unfinished work and every other denial keep the 409.
                terminal = (
                    _deleted_conversation_status(ledger, intake, job_id)
                    if is_conversation_deleted(error) and not any(artifact_missing(job) for job in jobs)
                    else None
                )
                if terminal is None:
                    raise
                generation = jobs[0].get('privacy_generation') if jobs else None
                confirm_only_user_deletions(lambda one: tx.check_privacy(uid, one, generation), sources)
                logger.info('event=batch_intake_status outcome=conversation_deleted_terminal')
                return terminal
        else:
            STATUS_SKIP.labels('batch_job').inc()
        result = ledger.get('result')
        from utils.batch_pipeline.input_retention import input_expiring

        expiring = sum(input_expiring(job) for job in jobs)
        if expiring:
            # Existing failed-upload UI keeps local custody and offers retry.
            # This precedes completion/partial receipts and the legacy polling redrive.
            projected = sum(job.get('state') == 'committed' for job in jobs)
            return {
                'job_id': job_id,
                'status': 'failed',
                'reason_code': REASON_CODE,
                'lane': intake['lane'],
                'total_files': intake['total_files'],
                'total_segments': len(jobs),
                'processed_segments': projected,
                'successful_segments': projected,
                'failed_segments': expiring,
                'errors': ['batch_worker_quarantined'],
                'result': result if is_valid_partial_sync_content_result(result) else None,
                'poll_after_ms': 0,
            }
        missing = sum(artifact_missing(job) for job in jobs)
        if missing:
            # Must precede both all-success and held-partial completion. Phones
            # acknowledge only `completed`; missing bytes remain in custody.
            projected = sum(job.get('state') == 'committed' for job in jobs)
            return {
                'job_id': job_id,
                'status': 'failed',
                'reason_code': REASON_CODE,
                'lane': intake['lane'],
                'total_files': intake['total_files'],
                'total_segments': len(jobs),
                'processed_segments': projected,
                'successful_segments': projected,
                'failed_segments': missing,
                'errors': [],
                'result': result if is_valid_partial_sync_content_result(result) else None,
                'poll_after_ms': 0,
            }
        completed = ledger.get('status') == 'completed' and is_valid_completed_sync_content_result(result)
        if not completed:
            # FirestoreTransaction buffers every put until this callback returns;
            # later units may still read their fences before the shared flush.
            for index, job in enumerate(jobs):
                outcome = Scheduler.redrive_in_transaction(tx, job, time.time(), checked=RecoveryFence(store).checked)
                if outcome is not None:
                    # The fence requeues a checked copy. Use that written value
                    # without another transactional read after staging writes.
                    jobs[index] = outcome.job
                    if outcome.spent:
                        spent_redrives.append(job['segment_id'])
        if ledger.get('status') == BATCH_PARTIAL_STATUS and is_valid_partial_sync_content_result(result):
            # Siblings are already visible independently. A partial ledger must
            # never ACK custody of unresolved units, including after 30 minutes.
            held_count, total = result['held_segments'], result['total_segments']
            return {
                'job_id': job_id,
                'status': 'processing',
                'lane': intake['lane'],
                'total_files': intake['total_files'],
                'total_segments': total,
                'processed_segments': total - held_count,
                'successful_segments': total - held_count,
                'failed_segments': held_count,
                'errors': [],
                'result': result,
                'reason_code': HELD_REASON_CODE,
                'poll_after_ms': 300000,
            }
        recovering = any(
            job.get('state') == 'quarantined' and job.get('recovery_state') in {'held', 'prepared', 'running'}
            for job in jobs
        )
        failed = sum(
            _terminally_held(job)
            or (job.get('state') == 'quarantined' and job.get('recovery_state') not in {'held', 'prepared', 'running'})
            for job in jobs
        )
        held = None if completed else _held_status(jobs)
        if held is not None:
            held_state, reason_code = held
            committed = sum(job.get('state') == 'committed' for job in jobs)
            status = {
                'job_id': job_id,
                'status': held_state,
                'lane': intake['lane'],
                'total_files': intake['total_files'],
                'total_segments': len(jobs),
                'processed_segments': committed,
                'successful_segments': committed if reason_code else 0,
                'failed_segments': failed,
                'errors': [],
                # Committed siblings are already projected; never name
                # conversations from an upload whose completion is held.
                'result': (
                    {
                        'new_memories': [],
                        'updated_memories': [],
                        'failed_segments': failed,
                        'total_segments': len(jobs),
                        'errors': [],
                    }
                    if reason_code
                    else None
                ),
                'poll_after_ms': 300000 if reason_code else 3000,
            }
            if reason_code:
                status['reason_code'] = reason_code
            return status
        status = (
            'failed'
            if failed
            else (
                'completed'
                if completed
                else (
                    'processing'
                    if recovering or any(job.get('state') in {'leased', 'result_ready', 'committed'} for job in jobs)
                    else 'queued'
                )
            )
        )
        if status == 'completed' and experiment('batch_frame_outcomes', uid):
            # Experiment batch_frame_outcomes: the completed result also names which source
            # frames became text and which were evaluated and are empty. Computed from the
            # intake and unit rows this read already holds; a held, failed or unattributable
            # unit gets no verdict, and a copy keeps the ledger's own result untouched.
            result = frame_outcomes.attach(result, intake, jobs)
        answer = {
            'job_id': job_id,
            'status': status,
            'lane': intake['lane'],
            'total_files': intake['total_files'],
            'total_segments': result.get('total_segments', len(jobs)) if completed else len(jobs),
            'processed_segments': sum(job.get('state') == 'committed' for job in jobs),
            'successful_segments': result.get('total_segments', len(jobs)) if completed else 0,
            'failed_segments': failed,
            'errors': ['batch_worker_quarantined'] if failed else [],
            'result': result if completed and not failed else None,
            'completed_at': ledger.get('completed_at') if completed else None,
            'poll_after_ms': 0 if completed or failed else 3000,
        }
        if status in {'queued', 'processing'} and not recovering and _waiting_on_allowance(jobs):
            # A new month restores allowance, but held work still needs an explicit release.
            answer.update(reason_code=ALLOWANCE_HELD_REASON_CODE, poll_after_ms=300000)
        waits_for_release = status == 'processing' and not recovering and _waiting_on_backlog_release(jobs)
        return answer

    status = store.run(read)
    if status is not None and '_coalescing_intake' in status:
        if experiment('batch_frame_outcomes', uid):
            # Experiment batch_frame_outcomes: a coalesced member stores its target's result as
            # its own receipt. The target's verdicts span every member, so they stay out of it.
            return member_status(
                store, uid, status['_coalescing_intake'], partial(_status_without_frame_outcomes, poll=poll)
            )
        return member_status(store, uid, status['_coalescing_intake'], partial(durable_status, poll=poll))
    if spent_redrives:
        # Class 6 counter: same signal as the nightly scan, once per committed poll re-drive.
        from utils.backlog_metrics import record_transition

        record_transition('held_redrive_budget_spent', len(spent_redrives))
    if waits_for_release and status is not None and (release := backlog_release.observed_state(store)):
        # Only the interval changes: the phone keeps its copy and still reads an upload in progress.
        return {**status, 'poll_after_ms': backlog_release.held_poll_ms(release, job_id)}
    return status


def _status_without_frame_outcomes(store, uid: str, job_id: str, *, poll: bool = False) -> dict | None:
    status = durable_status(store, uid, job_id, poll=poll)
    if not status:
        return status
    result = status.get('result')
    if isinstance(result, dict) and frame_outcomes.FIELD in result:
        return {**status, 'result': {key: value for key, value in result.items() if key != frame_outcomes.FIELD}}
    return status


def _decode_failure_response(terminal: bool) -> JSONResponse:
    """The answer for bytes this server's decoder has proven it cannot read.

    A retryable 503 here held every later recording on the phone behind one
    undecodable file. Shipped clients treat a 400 as a definitive refusal of that
    one recording: they isolate it from its batch, keep its audio on the phone
    (``uploadRejected``) and continue the drain with the next recording.
    ``terminal`` is the kill switch read once by the caller; off restores the 503.
    """
    if not terminal:
        return sync_unavailable_response()
    return JSONResponse(
        status_code=400,
        content={'code': 'audio_decode_failed', 'detail': AUDIO_DECODE_FAILED_DETAIL},
    )


def _decode_failure_key(uid: str, content_id: str, paths: list[str]) -> str | None:
    """Upload identity only: owner, content hash, file count and total bytes.

    ``content_id`` already HMACs each basename and the SHA-256 of its bytes, so
    this key cannot move to different audio. Neither the key nor its log line
    carries a path, file name, uid or id.
    """
    try:
        sizes = [os.path.getsize(path) for path in paths]
    except OSError:
        return None
    payload = f'{uid}\n{content_id}\n{len(paths)}\n{sum(sizes)}'
    return hashlib.sha256(payload.encode()).hexdigest()


async def _probe_upload_allowance(
    store, uid, policy, lane, items, source_aliases
) -> allowance_hold.IntakeRefusal | None:
    """Recognize the funded gate's monthly refusal using a verified usage total."""
    if not (
        policy.stt_route == 'parakeet'
        and policy.provider_reason != 'byok'
        and lane in {'fresh', 'backfill'}
        and any(item.requires_compute_admission and item.segment_id not in source_aliases for item in items)
        and offline_enforcement_enabled('batch')
        and lever_enabled('usage_month_total', uid)
    ):
        return None

    deadline = time.monotonic() + INTAKE_PROBE_SECONDS

    def probe():
        if time.monotonic() >= deadline or not allowance_hold.intake_enabled() or cloud_admission_enabled(uid):
            return None
        from utils import funded_processing
        from utils.stt_cap_dispatch import funded_allowance

        if time.monotonic() >= deadline or not funded_processing.consent_allows(uid):
            return None
        key = owner_key(uid)
        fence = store.run(lambda tx: allowance_hold.release_fence(tx.get(allowance_hold.OWNERS, key)))
        if fence is None or time.monotonic() >= deadline:
            return None
        observed_at = time.time()
        # The GPU gate uses the same monthly allowance for both lanes. Sync
        # upload enforces the independent Unlimited V2 backfill day cap.
        allowance = funded_allowance(uid, lane='batch', ready_usage_only=True)
        if time.monotonic() < deadline and not allowance.managed and allowance.reason == 'plan_allowance_exhausted':
            return allowance_hold.IntakeRefusal(observed_at, fence)
        return None

    try:
        with BATCH_ADMISSION_STAGE_SECONDS.labels(stage='intake_funding').time():
            return await asyncio.wait_for(run_blocking(db_executor, probe), timeout=INTAKE_PROBE_SECONDS)
    except Exception as error:
        logger.warning('event=batch_allowance_intake outcome=unevaluated exception_type=%s', type(error).__name__)
        return None


async def _completed_legacy_upload_response(store, uid, content_id, job_id, *, conversation_id, total_files, lane):
    try:
        cached = await run_blocking(
            db_executor,
            cache_completed,
            store,
            uid,
            content_id,
            job_id,
            {
                'owner_key': owner_key(uid),
                'conversation_id': conversation_id,
                'total_files': total_files,
                'lane': lane,
            },
            time.time(),
        )
    except BatchPrivacyBlocked as error:
        # cache_completed checks privacy only after proving a valid
        # completed receipt. The user deleted its conversation: answer
        # the synchronous all-success shape (no IDs, no intake write) so
        # the phone ACKs instead of looping on a 409.
        if not is_conversation_deleted(error):
            raise
        # Re-prove in one transaction that every denial is a deletion;
        # any other denial raises here and keeps the 409.
        total = await run_blocking(db_executor, store.run, lambda tx: _only_deleted_total(tx, uid, content_id))
        if total is None:
            raise error
        logger.info('event=batch_intake outcome=conversation_deleted_terminal')
        return JSONResponse(status_code=200, content=deleted_conversation_result(total))
    if cached:
        status = await run_blocking(db_executor, durable_status, store, uid, job_id)
        if status:
            return start_response(status)
    return None


def _end_checkpoint_metadata(intake_context: dict | None) -> dict:
    if not intake_context or not intake_context.get('end_id'):
        return {}
    return {
        'end_checkpoint': {
            'end_id': intake_context['end_id'],
            'end_through_s': intake_context.get('audio_end_seconds'),
        }
    }


async def _upload_languages(
    target: dict,
    user: dict,
    uid: str,
    admission_language: str | None,
    sampled: bool,
    mode: LegacySyncMode,
    evidence: IntakeRouteEvidence | None,
) -> tuple[str, str, str | None] | None:
    """Resolve upload-level language and apply legacy eligibility before staging."""
    # Experiment declared_unsupported_language_route: a multilingual-profile user's declared language that
    # Parakeet cannot serve stays the declaration, so the route below is the vendor's from admission.
    keep_unsupported = await unsupported_declaration_kept(target, user, uid)
    language = declared_language(target, user, keep_unsupported)
    # Switch-off retains legacy sync's input; new custody inherits known
    # context. Previous batch receipts above always keep their original lane.
    prefs = user.get('transcription_preferences') or {}
    input_language = normalized_stt_language(user.get('language')) if prefs.get('single_language_mode') else 'multi'
    inherit = language_inheritance_enabled()
    inherited = profile_inherited_language(target, user, inherit, keep_unsupported)
    if inherited:
        language = inherited
        if language_class(inherited) == 'supported':
            # Bound supported context outranks a later user single-mode
            # preference, including in the legacy eligibility guard.
            input_language = inherited
    elif inherit:
        # Unknown declarations are classification inputs, not capability
        # proof, even if single-language mode was selected.
        language = input_language = 'multi'
    if admission_language is not None:
        language = input_language = admission_language
    if sampled or admission_language == 'multi':
        # The user's declared language (or a multilingual profile's supported pin, admitted unsampled
        # while legacy drains or is dark) is not capability proof without single-language mode.
        inherited = None
        language = input_language = 'multi'
    if (
        mode is LegacySyncMode.ON
        and target.get('record_lane_owner') != 'batch_sync_v1'
        and language_guard_enabled()
        and language_class(input_language) == 'unsupported'
    ):
        # Main's prerecorded language guard; with legacy draining or dark the C8
        # provider-STT route below serves unsupported speech instead of legacy.
        record_route('intake', input_language, 'multilingual')
        record_fallback(
            component='stt_selection', from_mode='batch', to_mode='modulate', reason='other', outcome='recovered'
        )
        if evidence is not None:
            evidence.language_excluded = True
        future_capture_request.mark(FutureCaptureOutcome.ROUTE_DECLINED)
        return None
    if (
        mode is LegacySyncMode.ON
        and target.get('record_lane_owner') != 'batch_sync_v1'
        and known_unsupported_batch_language(language)
    ):
        # Batch eligibility (lead 41e13b, scope 304254): the conversation-or-user
        # language names a language the batch Parakeet model cannot serve, so the
        # worker guard would quarantine its speech. Keep it on legacy sync before
        # any custody or probe spend. Blank, 'multi' and unknown languages are not
        # known-unsupported and stay admitted exactly as before. A conversation
        # with a durable batch-sync owner never falls through to legacy here.
        record_route('intake', language, 'multilingual')
        logger.info('event=batch_language_eligibility outcome=legacy reason=known_unsupported_language')
        if evidence is not None:
            evidence.language_excluded = True
        future_capture_request.mark(FutureCaptureOutcome.ROUTE_DECLINED)
        return None
    if inherited:
        input_language = inherited
    return language, input_language, inherited


def _upload_route_inputs(
    store: FirestoreStore,
    user: dict,
    target: dict,
    mode: LegacySyncMode,
    seed: WorkItem,
    evidence: IntakeRouteEvidence | None,
) -> tuple[str | None, bool] | None:
    """Choose the language inputs or decline while the legacy route can still serve."""
    admission_language = None
    sampled = False
    if admission_language_exclusion_enabled() and target.get('record_lane_owner') != 'batch_sync_v1':
        admission_language, exclusion_reason = _batch_admission(user, target)
        # Exclusion is safe only while this owner still has legacy. Once its
        # legacy is draining/dark the upload is admitted (C8's provider route
        # serves it) instead of being refused by both lanes; a supported
        # conversation keeps its pinned input language in every mode.
        if (
            exclusion_reason == 'unknown_multilingual_conversation'
            and mode is LegacySyncMode.ON
            and admission_language_sample_enabled()
        ):
            # Decide on audio, not the declaration: the first unit's LID runs below,
            # before any staging, and an unsafe answer keeps the upload on legacy.
            sampled = True
        elif exclusion_reason and mode is LegacySyncMode.ON:
            _sampled_refusal(target, user, evidence, exclusion_reason)
            future_capture_request.mark(FutureCaptureOutcome.ROUTE_DECLINED)
            return None
    fresh = seed.priority == Priority.FRESH
    if (
        fresh
        and mode is LegacySyncMode.ON
        and target.get('record_lane_owner') != 'batch_sync_v1'
        and legacy_capacity_fallback_enabled()
        and gpu_overflow.saturated(store)
    ):
        # Capacity fallback: the GPU ring is past its fresh-backlog SLO and this owner still
        # has legacy sync, which serves the upload now instead of queueing it (same exit as
        # heavy-owner exclusion; nothing was written). Backfill waits for the ring.
        record_fallback(
            component='sync_dispatch',
            from_mode='batch',
            to_mode='legacy',
            reason='capacity_full',
            outcome='recovered',
        )
        future_capture_request.mark(FutureCaptureOutcome.ROUTE_DECLINED)
        return None
    return admission_language, sampled


def _intake_mode(uid, admission_store):
    # Committed journal content cannot fall back to a legacy claimant.
    return LegacySyncMode.DARK if admission_store is not None else legacy_dark.current_mode(uid)


async def _go_admission_refusal(uid, backfill, user, intake_context, conversation_id, target) -> JSONResponse | None:
    if backfill is not None and go_session_intake.step0_session_cohort_contains(uid):
        # Protected Step 0 sends no content manifest, so it cannot own this acknowledgement.
        return sync_unavailable_response('go_intake_ineligible')
    if (backfill is not None or not byok_sync_route_contains(uid)) and await run_blocking(
        db_executor, requires_python_byok, user
    ):
        return sync_unavailable_response('go_byok')
    if (intake_context or {}).get('origin') == 'cap_hold' and conversation_id and (not target or target.get('deleted')):
        # Go's SessionWriter.Initialize treats a missing or merged-donor target row as
        # ErrDeleted, tombstoning the session and rejecting sibling holds with 410 deleted.
        # Keep the hold intact instead of handing it to Go.
        return sync_unavailable_response('go_missing_target')
    return None


async def _enroll_backfill(uid, store, content_id, pin, previous, mode, policy, user, lane):
    # Replay before coverage can change the decoded manifest. An old worker
    # without generation and receipt support cannot take the first pin.
    if await run_blocking(db_executor, requires_python_byok, user):
        return pin, None
    prior = await run_blocking(sync_executor, go_backfill.receipt, uid, content_id)
    if prior['found']:
        read_pair.receipt('go', 'retry')
        return pin, go_session_intake.queued_response(prior['job_id'], lane, 1, prior['segments'])
    from utils import backfill_hours_cap

    if await run_blocking(db_executor, partial(backfill_hours_cap.refuses, uid, plane='batch')):
        return pin, sync_unavailable_response('backfill_capacity')
    pin, _ = await go_session_intake.enroll_external_owner(
        uid, store, content_id, pin, previous, mode, policy, exclusions=()
    )
    return pin, None


async def _prior_record_replay(store, uid, conversation_id, previous, pin, eligible, replay, policy):
    if (
        not previous
        or not pin
        or not pin.admits_go
        or not eligible
        or previous.get('status') == 'owner_cancelled'
        or not (conversation_id or previous.get('record_content_id'))
        or not go_session_intake.external_record_enabled(uid, policy, established=True)
    ):
        return None
    target = {}
    if conversation_id:
        target = await run_blocking(
            db_executor, store.run, lambda tx: tx.get('conversations', f'{uid}/{conversation_id}')
        )
    if (
        target.get('record_lane_owner') == 'batch_sync_v1'
        and not (target.get('deleted') or target.get('sync_merged_into'))
        and pin.follows_receipt(previous)
    ):
        return None  # Its own Go receipt answers, after the target is checked again.
    if target.get('record_lane_owner') or previous.get('record_content_id'):
        return await replay(pin, target)
    return None


def _desktop_record_origin(provider, target, source, policy, user, language) -> bool:
    return bool(
        not provider
        and target
        and source == 'desktop'
        and policy.live_record_enabled
        and not target.get('uses_custom_stt')
        and account_cloud_sync_setting(user)
        # The same conversation-or-user language as the escape above: a blank
        # conversation language must replace, not append beside provisional text.
        and language in PARAKEET_SUPPORTED_LANGUAGES_BY_MODEL['nvidia/parakeet-tdt-0.6b-v3']
    )


async def _mobile_upload_files(store, uid, content_id, paths, decode):
    if decode is not None or not mobile_late_upload.guard_active():
        return ()
    from database.mobile_late_identity import require_unclaimed, standard_files

    files = await run_blocking(sync_executor, standard_files, uid, content_id, paths)
    if files:
        # Check after resolving the pin. An already-Go owner cannot take a new late claim.
        # A first handoff or a Python admission repeats this read in its writing transaction.
        await run_blocking(db_executor, store.run, lambda tx: require_unclaimed(tx, uid, content_id, files))
    return files


def _acknowledge_coverage(store, uid, content_id, overlap=None):
    if overlap is None and not archive_links.enabled():
        return

    def acknowledge(tx):
        if overlap is not None:
            overlap.commit(tx)
        archive_links.covered(tx, uid, content_id, ())

    store.run(acknowledge)


def _archive_context(uid, context, overlap, ceiling, per_file):
    fields = {}
    if context and context.get('capture_evidence_claims') and not legacy_audio_trim(uid):
        fields['archive_cut'] = True
    if overlap is not None and overlap.cuts:
        fields['wal_overlap_repair'] = {'cuts': overlap.cuts, 'ceiling': ceiling, 'per_file': per_file}
    return fields


async def accept_upload(
    *,
    uid: str,
    job_id: str,
    content_id: str,
    paths: list[str],
    lane: str,
    recording_age_seconds: float | None,
    source: str,
    should_lock: bool,
    conversation_id: str | None,
    client_device_id: str | None,
    client_platform: str | None,
    byok_enabled: bool = False,
    allowance_claim: object = None,
    v3_required: bool = False,
    intake_context: dict | None = None,
    routing_pin: EnginePin | None = None,
    record_router=None,
    decode=None,
    policy: BatchUnitPolicy | None = None,
    usage_period: str | None = None,
    evidence: IntakeRouteEvidence | None = None,
    repair_job_id: str | None = None,
    vendor_table: bool = True,
    sync_predecessor: bool = False,
    release: str | None = None,
    tail_capture_received_at: float | None = None,
    _coalescing_group: dict | None = None,
    admission_store: FirestoreStore | None = None,
    backfill: go_backfill.Backfill | None = None,
) -> JSONResponse | None:
    """None preserves a prior legacy receipt; batch outcomes never fall through.

    ``decode(max_seconds)`` replaces WAL decoding of ``paths`` for server-held audio
    (the cap-hold adapter); it must yield the same ``AudioUnit`` shape. ``evidence``
    records this request's language-exclusion declines for the caller's intake
    outcome counter; declines that follow a prior owner carry no fresh decision.
    """
    policy = policy or resolve_batch_policy(uid)
    public_job_id = JOB_PREFIX + job_id
    iterator = None
    sample_directory = None
    deterministic_key = None
    phase = 'receipt_read'
    started = time.monotonic()

    async def replay_record(pin, target):
        future_capture_request.mark(FutureCaptureOutcome.PRIOR_CUSTODY)
        if record_router is not None and not byok_enabled and session_log_configured():
            response = await record_router(
                uid=uid,
                conversation_id=conversation_id,
                content_id=content_id,
                paths=paths,
                source=source,
                client_device_id=client_device_id,
                loaded_conversation=target,
                policy=policy,
                evidence=evidence,
                replay_pin=pin,
            )
            if isinstance(response, JSONResponse):
                return response
        return go_session_intake.record_refusal(target.get('record_lane_owner'), 'go_record_target')

    try:
        # A journal store is fenced per claim. Never cache it in the namespace-wide shadow store.
        store = await run_blocking(
            db_executor, lambda: admission_store or shadow_from_env(FirestoreStore(f'batch_pipeline_{current_stage()}'))
        )
        previous = await run_blocking(db_executor, store.run, lambda tx: tx.get('content', f'{uid}/{content_id}'))
        previous = await _coalescing_previous(store, previous, public_job_id, _coalescing_group)
        # A lost reply can reach the generic content fast path before target
        # discovery. Never acknowledge a Record alias as an ordinary batch job.
        replay_eligible = all(
            value is None for value in (decode, repair_job_id, _coalescing_group, release, admission_store)
        )
        early = await _prior_record_replay(
            store, uid, conversation_id, previous, routing_pin, replay_eligible, replay_record, policy
        )
        if early is not None:
            return early
        existing_response = await _existing_upload_response(
            store,
            previous,
            uid,
            content_id,
            public_job_id,
            paths,
            lane,
            repair_job_id,
            decode,
            {
                'source': source,
                'should_lock': should_lock,
                'conversation_id': conversation_id,
                'client_device_id': client_device_id,
                'client_platform': client_platform,
                'intake_context': intake_context,
            },
            routing_pin,
            replay_eligible,
        )
        if existing_response is not None:
            return existing_response
        previous = _row_to_admit_over(previous, routing_pin if replay_eligible else None, repair_job_id)
        pin = await _pin_or_reply(store, routing_pin, previous, uid, conversation_id, repair_job_id)
        if not isinstance(pin, EnginePin):
            return pin
        mobile_wal_ids = await _mobile_upload_files(store, uid, content_id, paths, decode)
        byok_on_python = byok_held_on_python(uid, byok_enabled)  # SCA-4373 BYOK percent
        if backfill and pin.admits_go and admission_store is None:
            backfill = replace(backfill, pinned_hold=True)
        routed = go_backfill.eligible(
            backfill,
            uid,
            content_id,
            lane,
            decode,
            admission_store,
            previous,
            byok_enabled,
            repair_job_id,
            _coalescing_group,
            session_log_configured,
        )
        if pin.admits_go and (
            byok_on_python or not session_log_configured() or (admission_store is not None and not routed)
        ):
            return sync_unavailable_response('go_intake_ineligible')
        phase = 'ownership_fence'
        mode = await run_blocking(db_executor, _intake_mode, uid, admission_store)
        adopt = None
        if previous:
            if mode is LegacySyncMode.ON:
                # Existing legacy ownership includes capped/retryable/missing-Redis
                # recovery. Its original claimant remains the sole authority.
                future_capture_request.mark(FutureCaptureOutcome.PRIOR_CUSTODY)
                return None
            # Contract (h) invariant 4: legacy-owned content is acknowledged, never
            # re-admitted; only a row legacy can no longer finish is adopted, by a
            # ledger CAS inside the admission transaction.
            # The Redis owner's existence decides a fresh-looking claim, as in
            # claim_sync_content; a live repeat-failure pause stays 409 (fence).
            owner_job_present = await run_blocking(db_executor, legacy_dark.legacy_owner_job_present, previous)
            decision = legacy_dark.fence_decision(
                previous, mode, owner_job_present=owner_job_present, batch_adopts_stranded=True
            )
            if decision.action is not legacy_dark.FenceAction.ADMIT_BATCH:
                future_capture_request.mark(FutureCaptureOutcome.PRIOR_CUSTODY)
                return legacy_dark.fence_response(decision, total_files=len(paths), lane=lane)
            adopt = stranded_adopter(previous, owner_job_present=owner_job_present)
        batch_enabled = policy.batch_enabled
        if not batch_enabled and not pin.admits_go:
            # Main's owner-load filter (ramp narrowing) applies only after durable
            # dispatch ownership checks; accepted batch receipts above always drain.
            if mode is LegacySyncMode.ON:
                future_capture_request.mark(FutureCaptureOutcome.ROUTE_DECLINED)
                return None
            # Legacy draining/dark cannot take a narrowed owner back (contract (h)),
            # so the upload stays on batch rather than being refused.
            policy = replace(policy, batch_enabled=True)
        # BYOK uploads are admitted like every other upload (David, 10-19); the
        # stage never needs request-scoped keys and enrichment runs on Omi's keys.
        seed = WorkItem(
            hashlib.sha256(f'{content_id}:0'.encode()).hexdigest(),
            uid,
            0,
            'intake:pending',
            1,
            priority_for(lane, recording_age_seconds),
            requires_compute_admission=True,
            conversation_id=conversation_id,
            privacy_generation=_coalescing_generation(_coalescing_group),
            journal_generation=getattr(admission_store, 'generation', None),
            capture_source_conversation_id=(intake_context or {}).get('capture_source_conversation_id'),
        )
        phase = 'authorization'
        snapshots = {}
        context = await run_blocking(db_executor, batch_artifact_authorize, store, seed, snapshots=snapshots)
        user = snapshots['user']
        target = snapshots.get('conversations', {}).get(conversation_id) or {}
        user, target = _coalescing_language(user, target, _coalescing_group)
        record_owner, sync_wal = go_session_intake.record_route(
            uid,
            policy,
            target,
            user,
            source,
            client_device_id,
            intake_context,
            replay_eligible,
            previous,
            byok_enabled,
            lane,
            mode,
            established=pin.admits_go,
        )

        async def enroll_owner(pin):
            if routed and go_backfill.supports_target(conversation_id, target):
                pin, response = await _enroll_backfill(uid, store, content_id, pin, previous, mode, policy, user, lane)
                return pin, response, None
            refusal_cause = None
            if admission_store is None:
                pin, refusal_cause = await go_session_intake.enroll_external_owner(
                    uid,
                    store,
                    content_id,
                    pin,
                    previous,
                    mode,
                    policy,
                    mobile_wal_ids=mobile_wal_ids,
                    exclusions=(
                        byok_on_python,
                        repair_job_id,
                        decode,
                        release,
                        _coalescing_group,
                        record_owner,
                    ),
                )
            return pin, None, refusal_cause

        pin, response, refusal_cause = await enroll_owner(pin)
        if response is not None:
            return response
        if pin.admits_go and not previous:
            refusal = await _go_admission_refusal(uid, backfill, user, intake_context, conversation_id, target)
            if refusal is not None:
                return refusal
            if record_owner:
                if replay_eligible and go_session_intake.external_record_enabled(uid, policy, established=True):
                    return await replay_record(pin, target)
                go_session_intake.count_record_refusal(record_owner)
            phase = 'go_session_admit'
            deterministic_key, memo_hit = await _cached_decode_refusal(uid, content_id, paths, decode)
            if memo_hit:
                future_capture_request.mark(FutureCaptureOutcome.DECODE_MEMO_HIT)
                return _decode_failure_response(decode_failure_terminal_refusal_enabled())
            return await admit_session_upload(
                uid,
                paths,
                decode,
                pin,
                context,
                seed,
                policy,
                go_session_language(target, user),
                source,
                client_device_id,
                should_lock,
                lane,
                evidence,
                intake_context=intake_context,
                store=store,
                vendor_table=vendor_table,
                record_owned=bool(record_owner),
                wal_target=sync_wal,
                unsupported=bool(repair_job_id or _coalescing_group is not None),
                user=user,
                content_id=content_id,
                **({'backfill': backfill} if routed else {}),
                byok=byok_enabled,
                client_platform=client_platform,
                allowance_claim=allowance_claim,
                v3_required=v3_required,
            )
        # Privacy authorization already loaded this row. Rollback may drain a
        # native owner here without adding an ownership-discovery read to dark
        # uploads, or accidentally admitting a second GPU job.
        if target.get('record_lane_owner') == 'batch_live_v1':
            future_capture_request.mark(FutureCaptureOutcome.PRIOR_CUSTODY)
            phase = 'record_routing'
            if record_router is None:
                OMI_PIPELINE_RECORD_WAIT_ANSWERS_TOTAL.labels(reason='record_router_missing').inc()
                logger.info('event=sync_record_upload outcome=pending reason=record_router_missing')
                return JSONResponse(
                    status_code=503, headers={'Retry-After': '30'}, content={'code': 'record_capture_pending'}
                )
            # Return the original response. The HTTP boundary uses its private
            # coverage proof to annotate waits after either owner lookup.
            return await record_router(
                uid=uid,
                conversation_id=conversation_id,
                content_id=content_id,
                paths=paths,
                source=source,
                client_device_id=client_device_id,
                byok_enabled=byok_enabled,
                loaded_conversation=target,
                policy=policy,
                evidence=evidence,
            )
        phase = 'route_selection'
        python_reason = go_session_intake.python_intake_reason(
            uid,
            pin,
            mode,
            batch_enabled,
            journal=admission_store is not None,
            byok=byok_enabled,
            repair=repair_job_id is not None,
            release=bool(release),
            held_decode=decode is not None,
            coalesced=_coalescing_group is not None,
            record_target=bool(target.get('record_lane_owner')),
            prior_content=bool(previous),
        )
        refused = _python_intake_refused_code(previous, decode, admission_store, conversation_id, target, routed)
        if refused:
            return _python_intake_refusal(refused)
        route_inputs = _upload_route_inputs(store, user, target, mode, seed, evidence)
        if route_inputs is None:
            return None
        admission_language, sampled = route_inputs
        if isinstance(conversation_id, str) and target.get('record_lane_owner') == 'legacy_final_pass_v1':
            if mode is LegacySyncMode.ON:
                future_capture_request.mark(FutureCaptureOutcome.PRIOR_CUSTODY)
                return None
            # Legacy can no longer serve this conversation: move its route to batch
            # (the same revision-fenced CAS as every owner transition) and admit
            # below. A held re-home (a live legacy job for the uid, a lost CAS)
            # keeps the in-flight owner's ACK (h, invariant 4); the client retries.
            from utils.sync import final_pass_rehome

            rehome = await run_blocking(db_executor, final_pass_rehome.upload_rehome, mode, uid, conversation_id)
            if not final_pass_rehome.rehomes_to_batch(rehome):
                future_capture_request.mark(FutureCaptureOutcome.PRIOR_CUSTODY)
                return legacy_dark.fence_response(
                    legacy_dark.FenceDecision(
                        legacy_dark.FenceAction.ACK,
                        legacy_dark.LegacyDarkReason.LEGACY_ACTIVE,
                        legacy_dark.LegacyOwnership.ACTIVE,
                    ),
                    total_files=len(paths),
                    lane=lane,
                )
        upload_languages = await _upload_languages(target, user, uid, admission_language, sampled, mode, evidence)
        if upload_languages is None:
            return None
        language, input_language, inherited = upload_languages
        route, provider, overflow_language = select_intake_route(
            language,
            uid=uid,
            byok=byok_enabled,
            policy=policy,
            mode=mode,
            vendor_table=vendor_table,
            store=store,
            priority=int(seed.priority),
            sync_predecessor=sync_predecessor and lane == lanes.SyncLane.FRESH.value,
            batch_owned=target.get('record_lane_owner') == 'batch_sync_v1',
        )
        route_guarded_units = not provider and guarded_unit_provider_enabled()
        # Contract (c): admission records the route it actually takes. A unit that
        # stays on Parakeet keeps only the BYOK funding decision (lane 6's dispatch
        # re-check reads job['policy']['provider_reason']).
        policy = replace(
            policy,
            stt_route='provider' if provider else 'parakeet',
            provider_reason=route.provider_reason if provider else ('byok' if byok_enabled else 'none'),
            provider_service=route.provider_service if provider else 'none',
        )
        # legacy_sync 'on' keeps today's fallback exactly, including unknown and
        # 'multi' languages.
        if (
            mode is LegacySyncMode.ON
            and not provider
            and policy.live_record_enabled
            and (route.stt_route == 'provider' or language in {'', 'multi'})
        ):
            # Keep the supported existing provider route. Never silently send
            # an unsupported language to the record worker's fixed Parakeet.
            record_fallback(
                component='stt_selection', from_mode='none', to_mode='none', reason='other', outcome='recovered'
            )
            future_capture_request.mark(FutureCaptureOutcome.ROUTE_DECLINED)
            return None
        record_origin = _desktop_record_origin(provider, target, source, policy, user, language)
        phase = 'artifact_setup'
        artifacts = await run_blocking(storage_executor, artifacts_for, store)
        upload_arguments = {
            'uid': uid,
            'job_id': job_id,
            'content_id': content_id,
            'paths': paths,
            'lane': lane,
            'recording_age_seconds': recording_age_seconds,
            'source': source,
            'should_lock': should_lock,
            'conversation_id': conversation_id,
            'client_device_id': client_device_id,
            'client_platform': client_platform,
            'byok_enabled': byok_enabled,
            'intake_context': intake_context,
        }
        check_overlap = pcm_overlap.eligible(
            intake_context,
            device=client_device_id,
            platform=client_platform,
            conversation=conversation_id,
            record=record_origin,
            sampled=sampled,
            group=_coalescing_group,
            decode=decode,
        )
        held_response = await _coalescing_try_offer(
            store,
            artifacts,
            seed,
            context,
            language,
            policy,
            (
                _coalescing_group,
                previous,
                adopt,
                provider,
                sampled,
                record_origin,
                decode,
                repair_job_id,
                release,
                usage_period,
                uid,
                language,
                input_language,
            ),
            upload_arguments,
            evidence,
            # Coalescing acknowledges its own receipt before the per-file transaction.
            check_overlap=any((check_overlap, mobile_wal_ids)),
        )
        if held_response is not None:
            return held_response
        config = provider_config()
        if config.pool_kind != 'dedicated_batch':
            raise ValueError('serving intake requires a dedicated batch GPU pool')
        deterministic_key, memo_hit = await _cached_decode_refusal(uid, content_id, paths, decode)
        if memo_hit:
            future_capture_request.mark(FutureCaptureOutcome.DECODE_MEMO_HIT)
            return _decode_failure_response(decode_failure_terminal_refusal_enabled())
        # A sampled upload is held whole before staging, so no single unit may exceed the hold bound.
        max_unit_seconds = min(config.max_unit_seconds, SAMPLE_SCAN_SECONDS) if sampled else config.max_unit_seconds
        decode_paths = paths
        if sampled and decode is None:
            sample_directory, decode_paths = await run_blocking(sync_executor, _private_sample_paths, paths)
        decode_context = source_decode_context(
            intake_context,
            client_device_id,
            source,
            should_lock,
            record_origin,
            conversation_id,
            sampled,
            _coalescing_group,
        )
        iterator = (
            decode(max_unit_seconds)
            if decode is not None
            else decode_for_intake(
                decode_paths,
                max_unit_seconds,
                uid,
                decode_context,
                decoder=upload_decoder(uid, client_device_id, intake_context),
            )
        )
        items = []
        source_aliases = {}

        overlap = None
        per_file = False
        if check_overlap:
            phase = 'wal_overlap'
            overlap = wal_overlap.IntakeOverlap(
                store,
                artifacts,
                uid,
                client_device_id,
                source,
                should_lock,
                context.generation,
                content_id,
                time.time(),
            )
            per_file = source_reuse_eligible(decode_paths, decode_context)
            iterator = overlap.prepare(iterator)
        # Experiment batch_frame_outcomes: the source frames each unit holds, kept for the status read.
        frame_runs: dict[str, tuple] = {}
        receipt_group = upload_run(content_id, client_device_id, paths, intake_context)

        def unit_item(unit, index):
            item = unit_work_item(unit, index)
            frame_runs[item.segment_id] = getattr(unit, 'coverage_runs', ())
            return item

        def unit_work_item(unit, index):
            return replace(
                seed,
                segment_id=hashlib.sha256(f'{content_id}:{index}'.encode()).hexdigest(),
                capture_at=(
                    unit.stored_capture_at if getattr(unit, 'stored_capture_at', None) is not None else unit.capture_at
                ),
                duration_seconds=unit.duration_seconds,
                unit_kind='conversation' if conversation_id else 'capture_span',
                conversation_id=conversation_id
                or getattr(unit, 'recovery_id', None)
                or chunk_identity(uid, source, client_device_id, should_lock, unit.capture_at),
                privacy_generation=context.generation,
                # Only built-in WAL decoding proves sync timing.
                timing_store='sync' if decode is None else None,
                source_reuse_key=getattr(unit, 'source_reuse_key', None),
                capture_time_trust='untrusted' if getattr(unit, 'recovery_id', None) else None,
                receipt_clock_group=receipt_group if getattr(unit, 'recovery_id', None) else None,
                capture_clock_reset=getattr(unit, 'stored_capture_at', None) is not None,
            )

        memo = ConversationLanguageMemo(store, uid, conversation_id, input_language)

        # A sampled upload is decided whole before anything is staged: every unit's strict-VAD
        # speech must be Parakeet-safe vendor audio LID, and every further 30 s of it a Parakeet
        # language to the self gate. Units settled as strict silence need no language probe.
        drop_silence = intake_silence_drop_enabled()
        queue, decisions, sampled_silence = [], {}, {}
        silent_results: dict[str, WorkResult] = {}
        if sampled:

            def set_sample_phase(value):
                nonlocal phase
                phase = value

            sample = await _sample_language_units(
                iterator,
                unit_item,
                store,
                input_language,
                uid,
                target,
                user,
                evidence,
                set_sample_phase,
                memo,
                drop_silence=drop_silence,
            )
            if sample is None:
                future_capture_request.mark(FutureCaptureOutcome.ROUTE_DECLINED)
                return None
            queue, decisions, sampled_silence = sample
        # A missing-input repair replays these exact decisions; it never probes again.
        repair_languages: dict[str, dict] = {}
        unit_routes: dict[str, SttRoute] = {}
        packing = IntakePacking(upload_arguments, canonical_decode=decode is None)
        phase = 'decode'

        async def stage_unit(unit: AudioUnit, item: WorkItem, index: int) -> WorkItem:
            nonlocal phase
            silent_seconds = sampled_silence.get(index)
            if drop_silence and not sampled:
                phase = 'strict_vad'
                silent_seconds = await silence_duration(item, unit.wav)

            async def classify():
                nonlocal phase
                if index in decisions:
                    language_decision = decisions[index]
                else:
                    phase = 'language_probe'
                    language_decision, _ = await _classify_unit(memo, store, item, input_language, unit.wav)
                proof = _frozen_language_proof(input_language, language_decision)
                await _route_guarded_unit(
                    unit_routes,
                    item.segment_id,
                    proof['stt_language'],
                    uid,
                    policy,
                    vendor_table and mode is not LegacySyncMode.ON,
                    route_guarded_units,
                )
                repair_languages[item.segment_id] = proof
                packing.note(item.segment_id, unit, proof)
                return proof

            proof = await classify() if silent_seconds is None else {}
            phase = 'freeze_audio'
            frozen = await run_blocking(
                sync_executor,
                with_context,
                unit.wav,
                {
                    **(intake_context or {}),
                    'owner_id': uid,
                    'job_id': public_job_id,
                    'content_id': content_id,
                    'segment_id': item.segment_id,
                    'capture_at': item.capture_at,
                    'source': source,
                    'should_lock': should_lock,
                    'client_device_id': client_device_id,
                    'client_platform': client_platform,
                    'conversation_id': conversation_id,
                    'capture_coverage_runs': list(getattr(unit, 'coverage_runs', ())),
                    **proof,
                },
            )
            phase = 'stage_audio'
            uri = await run_blocking(storage_executor, artifacts.stage_audio, item, frozen, record_origin=record_origin)
            staged = replace(
                item,
                audio_uri=uri,
                requires_compute_admission=(
                    silent_seconds is None and not provider and item.segment_id not in unit_routes
                ),
            )
            if silent_seconds is not None:
                phase = 'stage_silence'
                try:
                    result_uri = await run_blocking(
                        storage_executor,
                        artifacts.stage_intake_silence,
                        staged,
                        silent_seconds,
                        record_origin=record_origin,
                    )
                except Exception:
                    record_fallback(
                        component='sync_dispatch',
                        from_mode='strict_vad',
                        to_mode='normal_admission',
                        reason='enqueue_failed',
                        outcome='degraded',
                    )
                    await classify()
                    staged = replace(
                        staged, requires_compute_admission=not provider and item.segment_id not in unit_routes
                    )
                else:
                    silent_results[item.segment_id] = WorkResult(item.segment_id, result_uri, 'silence')
            return staged

        while unit := (
            queue.pop(0) if queue else None if sampled else await run_blocking(sync_executor, next_unit, iterator)
        ):
            if len(items) >= 128:
                raise ValueError('capture bundle exceeds bounded conversation-unit limit')
            item = unit_item(unit, len(items))
            if overlap is not None:
                overlap.note(item)
            if item.source_reuse_key:
                from utils.batch_pipeline.source_reuse_intake import stage_alias

                alias = await stage_alias(
                    store,
                    artifacts,
                    item,
                    unit,
                    {
                        **(intake_context or {}),
                        'owner_id': uid,
                        'job_id': public_job_id,
                        'content_id': content_id,
                        'segment_id': item.segment_id,
                        'capture_at': item.capture_at,
                        'source': source,
                        'should_lock': should_lock,
                        'client_device_id': client_device_id,
                        'client_platform': client_platform,
                    },
                    record_origin=record_origin,
                )
                if alias is not None:
                    staged, proposal = alias
                    items.append(staged)
                    source_aliases[item.segment_id] = proposal
                    packing.note_alias(item.segment_id)
                    continue
            items.append(await stage_unit(unit, item, len(items)))
            phase = 'decode'
        if not items and overlap is not None and overlap.cuts:
            await run_blocking(db_executor, _acknowledge_coverage, store, uid, content_id, overlap)
            return covered_response()
        if not items and serving_for('CAPTURE_COVERAGE_MODE', uid):
            await run_blocking(db_executor, _acknowledge_coverage, store, uid, content_id)
            return covered_response()
        binding = ProjectionBinding(
            owner_id=uid,
            job_id=public_job_id,
            content_id=content_id,
            segment_ids=tuple(item.segment_id for item in items),
            source=source,
            client_device_id=client_device_id,
            client_platform=client_platform,
            is_locked=should_lock,
            private_cloud_sync_enabled=bool(account_cloud_sync_setting(user)),
            data_protection_level=context.level,
            target_conversation_id=conversation_id,
            privacy_generation=context.generation,
            language=inherited or target.get('language'),
            record_origin=record_origin,
        )
        wakes: dict[str, str] = {}
        phase = 'admit'
        enqueue_provider = provider and len(silent_results) < len(items)
        outbox = (
            await run_blocking(db_executor, outbox_for, OutboxKind.PROVIDER_STT)
            if enqueue_provider or unit_routes
            else None
        )
        intake_refusal = await _probe_upload_allowance(store, uid, policy, lane, items, source_aliases)
        accepted_at = time.time()
        items, live_receipt_proof = await _prepare_live_receipt_overlap(
            store,
            artifacts,
            items,
            binding,
            accepted_at,
            intake_context,
            excluded=any((conversation_id, decode is not None, repair_job_id, _coalescing_group, source_aliases)),
        )
        packing_observations = packing.observations(
            subscription=user.get('subscription'),
            protection=context,
            policy=policy,
            priority=seed.priority,
            release=release,
            now=accepted_at,
            excluded=(
                provider,
                unit_routes,
                sampled,
                record_origin,
                repair_job_id,
                _coalescing_group,
                adopt,
                usage_period,
            ),
            input_language=input_language,
            language=language,
        )
        archive_context = _archive_context(uid, intake_context, overlap, max_unit_seconds, per_file)

        async def admit_prepared():
            return await run_blocking(
                db_executor,
                fresh_class.admit_served,
                partial(go_engine.attempt_python_admission, admit, reason=python_reason, refusal_cause=refusal_cause),
                store,
                items,
                binding,
                accepted_at,
                namespace=store.namespace,
                policy=policy,
                require_artifacts=True,
                intake={
                    'owner_id': uid,
                    'owner_key': owner_key(uid),
                    'content_id': content_id,
                    'conversation_id': conversation_id,
                    'segment_ids': list(binding.segment_ids),
                    'total_files': len(paths),
                    'total_audio_seconds': sum(item.duration_seconds for item in items),
                    'lane': lane,
                    'raw_capture_paths': list((intake_context or {}).get('raw_capture_paths') or ()),
                    **_end_checkpoint_metadata(intake_context),
                    'repair_lineage': lineage_record(intake_context),
                    'repair_languages': repair_languages,
                    **archive_context,
                    **context_fields(intake_context),
                    # Funded period the owner's choice was made in (cap-hold re-entry); projection
                    # attributes usage to it across a month rollover (lane 6, Subscription ruling B).
                    **({'usage_period': usage_period} if usage_period else {}),
                    # An automatic release (trial or conversion) is backfill the owner did not tap for;
                    # its rows carry the source so hard-3 and the 2h alarm can count it apart.
                    **({'release': release} if release else {}),
                    # When the server accepted this held file: its card is quiet if the words land over a day later.
                    **({'held_accepted_at': backfill.accepted_at} if backfill and backfill.accepted_at else {}),
                    # Experiment batch_frame_outcomes: that mapping otherwise exists only inside the
                    # encrypted staged audio, which the status route cannot read. Off, nothing is added.
                    **frame_outcomes.intake_fields(uid, frame_runs),
                },
                enqueue=provider_enqueue(route, outbox, wakes) if enqueue_provider else None,
                silent_results=silent_results,
                unit_enqueues={
                    segment_id: _guarded_unit_enqueue(unit_route, outbox, wakes)
                    for segment_id, unit_route in unit_routes.items()
                },
                overflow_language=overflow_language,
                served=(
                    lane,
                    recording_age_seconds,
                    seed.priority,
                    provider or len(silent_results) == len(items),
                    release,
                    repair_job_id,
                    _coalescing_group,
                ),
                adopt=adopt,
                coalescing_group=_coalescing_group,
                source_aliases=source_aliases,
                packing_observations=packing_observations,
                **({'live_receipt_proof': live_receipt_proof} if live_receipt_proof is not None else {}),
                intake_refusal=intake_refusal,
                tail_capture_received_at=(
                    tail_capture_received_at
                    if not any(
                        (provider, record_origin, decode is not None, repair_job_id, _coalescing_group, adopt, release)
                    )
                    else None
                ),
                wal_overlap_commit=overlap.commit if overlap is not None else None,
                mobile_wal_ids=mobile_wal_ids,
            )

        outcome = await admit_prepared()
        if isinstance(outcome, EnginePin) and outcome.admits_go:
            # Go custody is not Python's to move: no percent change, pause or retry parks this owner.
            # The phone keeps its audio and retries; routing sends it to Go once intake is open.
            batch_rollout.python_intake('error', python_reason).inc()
            return sync_unavailable_response(
                'go_pin_unavailable' if go_session_intake.external_intake_open() else 'go_intake_paused'
            )
        if isinstance(outcome, EnginePin):
            # Only a transaction aborted by the owner fence is safe to repeat.
            # Reuse the staged artifacts and never replay decoding or Go submission.
            phase = 'go_handback'
            try:
                await go_session_intake.resume_external_handback(uid, store, outcome)
            except go_session_intake.GoAdmissionUnavailable as error:
                batch_rollout.python_intake('error', python_reason).inc()
                return go_session_intake.pin_unavailable_response(error, handback=True)
            except Exception:
                batch_rollout.python_intake('error', python_reason).inc()
                raise
            # Handback can have restored this very upload since the receipt read.
            response, adopt = await _restored_reply(store, uid, content_id, conversation_id, adopt, len(paths), lane)
            if response is not None:
                return response
            wakes.clear()
            phase = 'admission_retry'
            outcome = await admit_prepared()
            if isinstance(outcome, EnginePin):
                batch_rollout.python_intake('error', python_reason).inc()
                return sync_unavailable_response('go_pin_changed')
        phase = 'wake'
        await _wake_provider_rows(outbox, wakes)
        if adopt is not None and outcome['outcome'] == 'batch' and outcome.get('job_id') == public_job_id:
            legacy_dark.record_dark_ack(legacy_dark.LegacyDarkReason.LEGACY_STRANDED_ADOPTED)
        if outcome['outcome'] == 'batch':
            # Only this request's own admission is fresh work: a concurrent
            # winner commits the same content and admit returns its existing
            # job (Luna r2), which is a re-ACK, not a new admission.
            if outcome.get('job_id') == public_job_id:
                if evidence is not None:
                    evidence.batch_accepted = True
                batch_rollout.observe_byok_intake('python', byok_enabled, user)
            phase = 'status_read'
            status = await run_blocking(db_executor, durable_status, store, uid, outcome['job_id'])
            return await batch_receipt_response(store, uid, content_id, outcome['job_id'], status)
        return sync_content_in_progress_response(outcome.get('job_id'))
    except BatchPrivacyBlocked as error:
        future_capture_request.mark(FutureCaptureOutcome.PREFLIGHT_REFUSED)
        return privacy_blocked_response(error)
    except Exception as error:
        return await _upload_failure_response(
            error, phase, started, decode is None, deterministic_key, uid, content_id, paths
        )
    finally:
        if iterator is not None:
            await run_blocking(sync_executor, iterator.close)
        if sample_directory is not None:
            await run_blocking(sync_executor, shutil.rmtree, sample_directory, True)


async def _pin_or_reply(
    store, pin: EnginePin | None, previous, uid, conversation_id, repair_job_id
) -> EnginePin | JSONResponse | None:
    """The engine that owns this upload, or the reply when that cannot be read or Go already answered."""
    if pin is None:
        try:
            pin = await go_session_intake.admission_pin(uid, store)
        except go_session_intake.GoAdmissionUnavailable as error:
            return go_session_intake.pin_unavailable_response(error)
    if _expired_go_receipt(previous, repair_job_id) and pin.admits_go:
        # An owner Go holds again keeps its receipt; only a handed-back owner re-admits.
        return await go_session_intake.prior_go_response(uid, previous, conversation_id, store=store)
    return pin


async def _restored_reply(store, uid, content_id, conversation_id, adopt, total_files, lane):
    """The reply when handback restored this upload's Go receipt, and the adoption to admit it with otherwise."""
    restored = await run_blocking(db_executor, store.run, lambda tx: tx.get('content', f'{uid}/{content_id}'))
    if restored.get('engine') != 'go':
        return None, adopt
    if restored.get('status') == 'owner_cancelled':
        response = owner_cancelled_response(restored.get('job_id'), total_files=total_files, lane=lane)
    else:
        response = await go_session_intake.prior_go_response(
            uid, restored, conversation_id, store=store, readmit_expired=True
        )
    if response is None:
        # An expired receipt is a new attempt.
        return None, stranded_adopter(restored)
    future_capture_request.mark(FutureCaptureOutcome.PRIOR_CUSTODY)
    return response, adopt


def _row_to_admit_over(previous: dict, pin: EnginePin | None, repair_job_id) -> dict:
    """A file Go will transcribe again is admitted like a new one.

    A receipt that reached here without a Go ``pin`` lapsed unfunded: it keeps its row, so a
    Python owner's stranded adoption replaces it by CAS and a Go owner gets the receipt back.
    """
    if previous.get('engine') != 'go':
        return previous
    if _expired_go_receipt(previous, repair_job_id) and not (pin is not None and pin.admits_go):
        return previous
    return {}


async def _existing_upload_response(
    store,
    previous,
    uid,
    content_id,
    public_job_id,
    paths,
    lane,
    repair_job_id,
    decode,
    binding,
    pin,
    replay_eligible,
) -> JSONResponse | None:
    if repair_job_id is None and previous.get('engine') == 'go' and previous.get('status') != 'owner_cancelled':
        # An upload Go expired unfunded is a new attempt (None), never the old failed handle.
        answer = await go_session_intake.prior_go_response(
            uid,
            previous,
            binding.get('conversation_id'),
            store=store,
            pin=pin if replay_eligible else None,
            readmit_expired=True,
        )
        if answer is not None:
            future_capture_request.mark(FutureCaptureOutcome.PRIOR_CUSTODY)
        return answer
    refused = await _repair_prior_upload(store, previous, uid, content_id, paths, repair_job_id, decode, binding)
    if refused is not None:
        future_capture_request.mark(FutureCaptureOutcome.PREFLIGHT_REFUSED)
        return refused
    if previous.get('status') == 'owner_cancelled':
        future_capture_request.mark(FutureCaptureOutcome.PRIOR_CUSTODY)
        return owner_cancelled_response(previous.get('job_id'), total_files=len(paths), lane=lane)
    if previous.get('dispatch_protocol') == 'batch_v1':
        read_pair.receipt('python', 'retry')
        status = await run_blocking(db_executor, durable_status, store, uid, previous['job_id'])
        future_capture_request.mark(FutureCaptureOutcome.PRIOR_CUSTODY)
        return await batch_receipt_response(store, uid, content_id, previous['job_id'], status)
    if previous.get('status') == 'completed':
        completed = await _completed_legacy_upload_response(
            store,
            uid,
            content_id,
            public_job_id,
            conversation_id=binding['conversation_id'],
            total_files=len(paths),
            lane=lane,
        )
        if completed is not None:
            read_pair.receipt('python', 'retry')
            future_capture_request.mark(FutureCaptureOutcome.PRIOR_CUSTODY)
            return completed
    return None


async def _prepare_live_receipt_overlap(
    store, artifacts, items, binding: ProjectionBinding, accepted_at: float, intake_context, *, excluded: bool
):
    if (
        live_receipt_overlap.enabled()
        and binding.client_platform == 'ios'
        and binding.client_device_id
        and upload_capture_trust(intake_context) == 'untrusted'
        and not (intake_context or {}).get('capture_source_conversation_id')
        and not excluded
    ):
        return await run_blocking(
            storage_executor,
            live_receipt_overlap.prepare,
            store,
            artifacts,
            items,
            binding,
            accepted_at,
            kind='receipt',
        )
    return items, None


async def _wake_provider_rows(outbox: Outbox | None, wakes: dict[str, str]) -> None:
    if outbox is None:
        return
    for row_id, wake_token in wakes.items():
        try:
            await run_blocking(db_executor, outbox.wake, row_id, wake_token)
        except Exception as error:
            # The row is durable; the outbox sweep re-wakes it (contract (b), invariant 4).
            logger.warning(
                'event=batch_provider_stt action=wake outcome=deferred exception_type=%s', type(error).__name__
            )


async def _upload_failure_response(
    error: Exception,
    phase: str,
    started: float,
    uses_wal_decoder: bool,
    deterministic_key: str | None,
    uid: str,
    content_id: str,
    paths: list[str],
) -> JSONResponse:
    if isinstance(error, (FutureCaptureRefused, FutureCaptureRetry)):
        return JSONResponse(status_code=error.status_code, headers=error.headers, content=error.detail)
    # A transaction may have committed even when its reply was lost. Keep
    # the staging outbox for reconciliation; never release/re-route content.
    # The sampled path advances the same decoder over the same bytes under
    # its own phase (`sample_decode`) before anything is staged; its probe
    # phase classifies already-decoded audio, so a decoder fault can only
    # surface while the sample itself is being decoded. Go admission decodes
    # inside its own phase; none of its other failures is in the closed set.
    deterministic = (
        phase in ('decode', 'sample_decode', 'go_session_admit')
        and uses_wal_decoder
        and is_deterministic_decode_failure(error)
    )
    if deterministic and decode_failure_memo_enabled():
        # These bytes cannot decode however often they are retried. Remember
        # the proven failure so the next retry gets the same answer without
        # decoding or staging again. The response never changes.
        try:
            key = deterministic_key or await run_blocking(sync_executor, _decode_failure_key, uid, content_id, paths)
            if key:
                await run_blocking(db_executor, remember_decode_failure, key)
                logger.info('event=batch_intake_decode_memo outcome=stored')
        except Exception:
            # A memo is an optimization: never let it replace the answer.
            logger.info('event=batch_intake_decode_memo outcome=degraded')
    refused = deterministic and decode_failure_terminal_refusal_enabled()
    (logger.warning if refused else logger.error)(
        'event=batch_intake outcome=%s exception_type=%s phase=%s deterministic=%s elapsed_ms=%d',
        'refused' if refused else 'retry',
        type(error).__name__,
        phase,
        'yes' if deterministic else 'no',
        round((time.monotonic() - started) * 1000),
    )
    return _decode_failure_response(refused)


async def _classify_unit(memo, store, item, input_language, wav):
    """One unit's LID decision and its probe guard: the conversation's sticky multilingual decision, else a probe.

    A reused decision is never Parakeet-safe and costs no probe, guard or vendor call. A fresh one is
    recorded for the conversation when it routes multilingual.
    """
    from utils.stt.batch_language import resolve_language
    from utils.batch_pipeline.language_probe_authorization import ServingLanguageProbeGuard

    probe_guard = ServingLanguageProbeGuard(store, item, authorize=batch_artifact_authorize)
    reused = await memo.reusable()
    if reused is not None:
        return reused, probe_guard
    # Every self/vendor classification gets fresh dispatch authority on CPU.
    decision = await run_blocking(
        sync_executor,
        resolve_language,
        input_language,
        wav,
        surface='batch',
        before_probe=probe_guard,
        before_self_probe=probe_guard,
    )
    # Refusal preserves the caller's source; never acknowledge or admit it.
    probe_guard.raise_if_denied()
    await memo.remember(decision, item)
    return decision, probe_guard


async def _sample_language_units(
    iterator, unit_item, store, input_language, uid, target, user, evidence, set_phase, memo, *, drop_silence
) -> tuple[list, dict, dict] | None:
    """Decide a sampled upload whole before staging, preserving phase and privacy fences."""
    from utils.stt.batch_language import LanguageDecision, self_language_class

    queue, decisions, first = [], {}, None
    set_phase('sample_decode')
    speeches, silent = [], {}
    while unit := await run_blocking(sync_executor, next_unit, iterator):
        if len(queue) >= 128 or sum(u.duration_seconds for u in queue) + unit.duration_seconds > (SAMPLE_SCAN_SECONDS):
            return _sampled_refusal(target, user, evidence)
        if drop_silence and unit.duration_seconds <= MAX_VAD_SCAN_SECONDS:
            inspected = await inspect_intake_audio(unit_item(unit, len(queue)), unit.wav, fallback='legacy')
            if inspected is None:
                return _sampled_refusal(target, user, evidence)
            pcm, duration, spans = inspected
            speech = await run_blocking(sync_executor, _pack_speech_windows, pcm, spans)
            if not spans:
                silent[len(queue)] = duration
        else:
            try:
                speech = await run_blocking(sync_executor, _speech_windows, unit.wav)
            except Exception:
                return _sampled_refusal(target, user, evidence)
        queue.append(unit)
        speeches.append(speech)
    if not silent and all(speech is None for speech in speeches):
        # No strict-VAD speech to sample: nothing was probed or staged; the upload keeps legacy.
        return _sampled_refusal(target, user, evidence)
    for index, (unit, speech) in enumerate(zip(queue, speeches)):
        if index in silent:
            continue
        set_phase('language_probe')
        # Every probe of the upload runs here, so any refusal happens before anything is staged.
        # Authorize each as the exact unit it will replay as (index, derived conversation). A conversation
        # already decided multilingual refuses at its first speech unit without a probe; only a speech
        # unit's own answer is recorded (a silent unit's audio is not evidence of the conversation's language).
        if speech is None:
            decisions[index] = LanguageDecision('und', 0.0, 'unavailable')
            continue
        decision, probe_guard = await _classify_unit(
            memo,
            store,
            unit_item(unit, index),
            input_language,
            speech[0],
        )
        decisions[index] = decision
        # Only vendor audio LID admits: worker self-LID evidence is bound to the unit's first 30 s.
        if not decision.parakeet_safe or decision.evidence != 'audio_lid':
            return _sampled_refusal(target, user, evidence)
        # The vendor heard only this unit's first 30 s of speech; the rest is frozen with it.
        for window in speech[1:]:
            capability = await run_blocking(sync_executor, self_language_class, window, before_probe=probe_guard)
            probe_guard.raise_if_denied()
            record_sample_window(capability)
            if capability != 'supported':
                return _sampled_refusal(target, user, evidence)
        first = first or decision
    if first is not None:
        record_route('intake', first.language, 'parakeet')
    return queue, decisions, silent


async def _coalescing_try_offer(
    store,
    artifacts,
    seed,
    context,
    language,
    policy,
    eligibility: tuple,
    arguments: dict,
    evidence: IntakeRouteEvidence | None,
    *,
    check_overlap: bool = False,
) -> JSONResponse | None:
    if check_overlap:
        # The unbound iOS lane compares and admits the same original bundle.
        return None
    if upload_capture_trust(arguments.get('intake_context')) == 'untrusted':
        return None  # Do not pack independent unknown-date sources together.
    if not _coalescing_eligible(*eligibility):
        return None
    from utils.batch_pipeline.upload_coalescing import offer

    response = await offer(
        store, artifacts, seed, context=context, language=language, policy=policy, arguments=arguments
    )
    if response is not None and response.status_code == 202 and evidence is not None:
        evidence.batch_accepted = True
    return response


async def _coalescing_previous(store, previous, public_job_id, group) -> dict:
    """A reentry owns only this exact held receipt, under its drain lease."""
    if group is None:
        return previous
    from database.batch_pipeline_coalescing import guard

    await run_blocking(db_executor, store.run, lambda tx: guard(tx, group, time.time()))
    if group['mode'] == 'individual' and previous.get('job_id') == public_job_id:
        held = await run_blocking(db_executor, store.run, lambda tx: tx.get('intakes', public_job_id))
        if held.get('coalesce_group') == group['id'] and not held.get('coalesce_target'):
            return {}
    return previous


def _coalescing_generation(group) -> int | None:
    return group['privacy_generation'] if group is not None else None


def _coalescing_language(user, target, group) -> tuple[dict, dict]:
    if group is None:
        return user, target
    # Freeze only the initially declared supported language. All privacy and
    # consent fields continue to come from the current authoritative snapshots.
    language = group['members'][0]['language']
    return (
        {
            **user,
            'language': language,
            'transcription_preferences': {
                **(user.get('transcription_preferences') or {}),
                'single_language_mode': True,
            },
        },
        {**target, 'language': language},
    )


def _coalescing_eligible(
    group,
    previous,
    adopt,
    provider,
    sampled,
    record_origin,
    decode,
    repair_job_id,
    release,
    usage_period,
    uid,
    language,
    input_language,
):
    return (
        group is None
        and not previous
        and adopt is None
        and not provider
        and not sampled
        and not record_origin
        and decode is None
        and repair_job_id is None
        and not release
        and not usage_period
        and not serving_for('CAPTURE_COVERAGE_MODE', uid)
        and language in PARAKEET_SUPPORTED_LANGUAGES_BY_MODEL['nvidia/parakeet-tdt-0.6b-v3']
        and language not in {'', 'multi'}
        and input_language == language
    )


def stranded_adopter(observed: dict, *, owner_job_present: bool | None = None):
    """admit() ``adopt`` hook: take over only the legacy row we classified, still stranded, unchanged.

    ``owner_job_present`` is the Redis probe made for ``observed``; the field
    match pins the same owner job id, so it still applies inside the CAS.
    """
    fields = ('dispatch_protocol', 'status', 'job_id', 'updated_at', 'repeat_failure_pause_until')
    expected = tuple(observed.get(name) for name in fields)

    def adopt(existing: dict) -> bool:
        return (
            tuple(existing.get(name) for name in fields) == expected
            and legacy_dark.classify_ledger_row(existing, owner_job_present=owner_job_present)
            is legacy_dark.LegacyOwnership.STRANDED
        )

    return adopt


async def _repair_prior_upload(
    store, previous: dict, uid: str, content_id: str, paths, repair_job_id: str | None, decode, binding: dict
) -> JSONResponse | None:
    """The original batch owner's missing-span repair; a 409 when the retry is not that upload.

    Kept out of ``accept_upload`` so that function stays within the type checker's complexity bound.
    """
    if repair_job_id is not None and not _repair_owner_matches(previous, repair_job_id):
        # A regrouped/subset retry must never enter fresh admission. The
        # client retains every surviving file and the original repair tag.
        return JSONResponse(
            status_code=409,
            content={
                'code': 'sync_repair_bundle_changed',
                'detail': 'The original complete upload is required; retain local audio',
            },
        )
    if previous.get('dispatch_protocol') == 'batch_v1' and previous.get('artifact_missing_units'):
        if python_intake_refused():
            # Go cannot repair a Python job; the client keeps its audio and retries.
            return _python_intake_refusal('python_intake_refused' if decode is None else 'python_prior_content')
        # A fresh owner would lose batch checkpoint identities. Repair
        # only missing spans under the original content/job binding.
        from utils.batch_pipeline.artifact_reupload import restore_upload

        repair_artifacts = await run_blocking(storage_executor, artifacts_for, store)
        await restore_upload(store, uid, content_id, paths, artifacts=repair_artifacts, decode=decode, **binding)
    return None


def _expired_go_receipt(previous, repair_job_id) -> bool:
    # Reaching here with a Go receipt means _existing_upload_response chose to re-admit it.
    return repair_job_id is None and previous.get('engine') == 'go' and previous.get('status') == 'go_session_receipt'


def _python_intake_refused_code(previous, decode, admission_store, conversation_id, target, routed) -> str | None:
    # Go never adopts content a prior owner holds; held and journal audio stays server-side
    # (cap hold defers, journal stays claimed) and the client keeps its audio and retries.
    # A helper keeps accept_upload under Pyright's code-flow complexity limit.
    if not (previous or decode is not None or admission_store is not None) or not python_intake_refused():
        return None
    if decode is not None and admission_store is None:
        # A held file that intake would refuse even when the owner's other held files are taken.
        if conversation_id and (not target or target.get('deleted')):
            return 'go_missing_target'
        if previous:
            return 'python_prior_content'
        if routed and not go_backfill.supports_target(conversation_id, target):
            return 'go_unsupported_target'
    return 'python_intake_refused'


def _python_intake_refusal(code: str = 'python_intake_refused') -> JSONResponse:
    # Intentional (BATCH_PIPELINE_PYTHON_INTAKE_REFUSE): the rollout guard must not count it as an error.
    designed_refusal.mark_designed_refusal(code)
    return sync_unavailable_response(code)


def _repair_owner_matches(ledger: dict, job_id: object) -> bool:
    return (
        isinstance(job_id, str)
        and job_id.startswith(JOB_PREFIX)
        and len(job_id) <= 128
        and '/' not in job_id
        and ledger.get('dispatch_protocol') == 'batch_v1'
        and ledger.get('engine') != 'go'
        and ledger.get('job_id') == job_id
    )


def repair_upload_owner_matches(uid: str, content_id: str, job_id: str) -> bool:
    """Read-only original-owner proof before archiving or waiving new-upload age.

    Admission rechecks this row and every privacy/binding fence transactionally;
    this lookup cannot grant a fresh owner, processing, completion or a write.
    """
    store = shadow_from_env(FirestoreStore(f'batch_pipeline_{current_stage()}'))
    return store.run(lambda tx: _repair_owner_matches(tx.get('content', f'{uid}/{content_id}'), job_id))


def _wal_receipt_status(uid: str, job_id: str) -> dict | None:
    # WAL receipts are Firestore-owned and independent of ordinary jobstore
    # shadow/index modes, including released clients' headerless status polls.
    return durable_status(FirestoreStore(f'batch_pipeline_{current_stage()}'), uid, job_id, poll=True)


def get_durable_job_status(job_id: str, uid: str, *, artifact_retry: bool = False) -> dict | None:
    if not job_id.startswith(JOB_PREFIX):
        return None
    if len(job_id) > 128 or '/' in job_id:
        raise HTTPException(status_code=404, detail='Sync job not found')
    if job_id.startswith(wal_receipts.JOB_PREFIX):
        status = _wal_receipt_status(uid, job_id)
    else:
        store = FirestoreStore(f'batch_pipeline_{current_stage()}')
        witnessed, status = wal_duplicate.terminal_status(store, uid, job_id)
        # A2 seam: durable_status may redrive a dead job (writes jobs/queues/control).
        if not witnessed:
            status = durable_status(shadow_from_env(store), uid, job_id, poll=True)
    if status is None:
        raise HTTPException(status_code=404, detail='Sync job not found')
    if status.get('reason_code') == 'batch_artifact_missing' and not artifact_retry:
        # Released clients regroup terminal failures and cannot preserve the
        # original content identity. Only a capable exact-bundle client retries.
        return {**status, 'status': 'processing', 'poll_after_ms': 300000}
    return status


def _frozen_language_proof(input_language, decision):
    frozen = (
        decision.language
        if decision.parakeet_safe or language_class(decision.language) == 'unsupported'
        else 'und' if language_guard_enabled() else input_language
    )
    return language_proof(frozen, decision)


async def _route_guarded_unit(
    unit_routes: dict[str, SttRoute],
    segment_id: str,
    language: str,
    uid: str,
    policy: BatchUnitPolicy,
    vendor_eligible: bool,
    enabled: bool,
) -> None:
    if enabled and language_class(language) != 'supported':
        unit_routes[segment_id] = await run_blocking(
            db_executor, _guarded_unit_route, language, uid, policy, vendor_eligible
        )


def _guarded_unit_route(language: str, uid: str, policy: BatchUnitPolicy, vendor_eligible: bool) -> SttRoute:
    # The batch model advertises "multi", but its worker rejects it. Use the
    # unavailable language code to select a multilingual vendor with auto LID.
    return select_route(
        'und' if language_class(language) == 'unknown' else language,
        byok=policy.provider_reason == 'byok',
        uid=uid,
        batch_percent=policy.batch_percent,
        vendor_eligible=vendor_eligible,
    ).route


def _guarded_unit_enqueue(route, outbox, wakes):
    enqueue = provider_enqueue(route, outbox, wakes)

    def enqueue_with_route(tx, item, now, *, policy):
        return enqueue(
            tx,
            item,
            now,
            policy=replace(
                policy,
                stt_route=route.stt_route,
                provider_reason=route.provider_reason,
                provider_service=route.provider_service,
            ),
        )

    return enqueue_with_route


async def _cached_decode_refusal(uid, content_id, paths, decode):
    if decode is not None or not decode_failure_memo_enabled():
        return None, False
    # Identical bytes and decoder faults get the same answer as the first decode.
    key = await run_blocking(sync_executor, _decode_failure_key, uid, content_id, paths)
    if key and await run_blocking(db_executor, cached_decode_failure, key):
        OMI_PIPELINE_RECORD_WAIT_MEMO_HITS_TOTAL.labels(memo='decode_failure').inc()
        logger.info('event=batch_intake_decode_memo outcome=hit')
        return key, True
    return key, False
