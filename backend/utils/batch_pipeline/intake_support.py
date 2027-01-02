"""Shared decoding, routing and response helpers for Python and Go batch intake."""

from functools import partial
from typing import Literal

from fastapi.responses import JSONResponse

from config.batch_pipeline import known_unsupported_batch_language
from config.batch_pipeline_vendor_overflow import overflow_enabled, overflow_priorities
from config.policy import BatchUnitPolicy
from database.batch_pipeline_store import FirestoreStore
from utils.batch_pipeline import gpu_overflow
from utils.batch_pipeline.capture_decode import decode_units
from utils.batch_pipeline.future_capture_decode import decode_future_units
from utils.batch_pipeline.provider_stt_admission import SttRoute, resolve_route
from utils.batch_pipeline.route_selection import (
    VendorTier,
    log_vendor_start,
    overflow_language as route_overflow_language,
    select_route,
)
from utils.sync import capture_receipt_telemetry
from utils.sync.clock_run import ESTIMATED_POLICY
from utils.sync.deleted_conversation import CONVERSATION_DELETED_REASON_CODE
from utils.sync.legacy_dark import LegacySyncMode
from utils.sync.receipt_clock import POLICY as FUTURE_CLOCK_POLICY

# Terminal receipt for measured silence and clips with no audio samples.
SILENCE_PROVED = 'silence_proved'


def completed_disposition(result: dict, jobs: list[dict]) -> str | None:
    if result.get('reason_code') == CONVERSATION_DELETED_REASON_CODE:
        return None
    # A terminal empty transcript can include detected speech. Require positive
    # silence evidence for every committed unit, never just expected_silence.
    if result.get('held_audio') or result.get('failed_segments') or result.get('errors'):
        return 'unproved'
    if result.get('new_memories') or result.get('updated_memories'):
        return None  # Preserve legacy transcript acknowledgement, without claiming byte storage.
    if (
        jobs
        and not result.get('speech_detected_no_text')
        and all(
            job.get('state') == 'committed'
            and job.get('intake_vad_speech_seconds') == 0
            and (job.get('result') or {}).get('outcome') == 'silence'
            for job in jobs
        )
    ):
        return SILENCE_PROVED
    return 'unproved'


def empty_upload_response():
    return JSONResponse(content={'new_memories': [], 'updated_memories': [], 'audio_disposition': SILENCE_PROVED})


def status_receipt(status, jobs=None):
    """Legacy and Go completion paths may have no per-unit audio evidence."""
    if (
        not isinstance(status, dict)
        or status.get('status') != 'completed'
        or status.get('reason_code') == CONVERSATION_DELETED_REASON_CODE
        or 'audio_disposition' in status
    ):
        return status
    result = status.get('result') or {}
    if 'audio_disposition' in result:
        return status
    disposition = completed_disposition(result, jobs or [])
    return {**status, 'audio_disposition': disposition} if disposition is not None else status


def start_response(status: dict) -> JSONResponse:
    return JSONResponse(
        status_code=202,
        content={
            key: status[key] for key in ('job_id', 'status', 'total_files', 'total_segments', 'poll_after_ms', 'lane')
        },
    )


def upload_decoder(uid, device_id, context):
    if (context or {}).get('capture_clock_policy') in {FUTURE_CLOCK_POLICY, ESTIMATED_POLICY}:
        return partial(
            decode_future_units,
            uid=uid,
            device_id=device_id,
            retained_offsets_by_name=(context or {}).get('retained_capture_offsets_by_name'),
        )
    return decode_units


def upload_capture_trust(context):
    return (
        'untrusted' if (context or {}).get('capture_clock_policy') in {FUTURE_CLOCK_POLICY, ESTIMATED_POLICY} else None
    )


# Internal 503 markers, including upload-only routes and passing privacy fences.
# Each new reason needs a held-audio decision in cap_hold_admission.
UnavailableBranch = Literal[
    'backfill_capacity',
    'data_protection_changed',
    'go_byok',
    'go_cohort_closed',
    'go_content_missing',
    'go_epoch_draining',
    'go_handback_unavailable',
    'go_intake_ineligible',
    'go_intake_paused',
    'go_missing_target',
    'go_pin_changed',
    'go_pin_unavailable',
    'go_privacy_pending',
    'go_receipt_page',
    'go_receipt_unfinished',
    'go_record_snapshot',
    'go_record_target',
    'go_router_ineligible',
    'go_session_closed',
    'go_status_missing',
    'go_submit_not_sent',
    'go_unsupported_target',
    'go_v3_closed',
    'intake_error',
    'pre_connection_gate',
    'privacy_generation_changed',
    'python_intake_refused',
    'python_prior_content',
    'repaired_clock_batch_declined',
]


def sync_unavailable_response(branch: UnavailableBranch = 'intake_error') -> JSONResponse:
    """The single retryable intake answer for every failure except a proven decode refusal."""
    response = JSONResponse(
        status_code=503,
        headers={'Retry-After': '30'},
        content={'code': 'sync_batch_unavailable', 'detail': 'Sync is temporarily unavailable; retain local audio'},
    )
    capture_receipt_telemetry.mark(response, reason='sync_batch_unavailable', branch=branch)
    return response


def next_unit(iterator):
    # StopIteration cannot cross asyncio Future boundaries.
    return next(iterator, None)


def source_decode_context(context, device, source, locked, record_origin, conversation_id, sampled, group):
    return {
        **(context or {}),
        'client_device_id': device,
        'source': source,
        'should_lock': locked,
        'source_reuse_excluded': bool(record_origin or conversation_id or sampled or group),
    }


def select_intake_route(
    language: str,
    *,
    uid: str,
    byok: bool,
    policy: BatchUnitPolicy,
    mode: LegacySyncMode,
    vendor_table: bool,
    store: FirestoreStore,
    priority: int,
    sync_predecessor: bool,
    tier: VendorTier = VendorTier.UNKNOWN,
    batch_owned: bool = False,
) -> tuple[SttRoute, bool, str | None]:
    """Restore immediate overflow at the backend-sync upload boundary only."""
    saturated = (
        (lambda: overflow_enabled() and gpu_overflow.saturated(store, priority))
        if sync_predecessor and priority in overflow_priorities()
        else None
    )
    decision = select_route(
        language,
        byok=byok,
        uid=uid,
        batch_percent=policy.batch_percent,
        vendor_eligible=vendor_table and mode is not LegacySyncMode.ON,
        immediate_gpu_overflow=saturated,
        tier=tier,
    )
    if known_unsupported_batch_language(language):
        route = decision.route if decision.route.stt_route == 'provider' else resolve_route(language, byok=byok)
        if route.stt_route == 'provider' and (mode is not LegacySyncMode.ON or batch_owned):
            log_vendor_start('upload', tier, route)
            return route, True, None
    provider = mode is not LegacySyncMode.ON and decision.route.stt_route == 'provider'
    deferred = (
        None
        if sync_predecessor or provider or mode is LegacySyncMode.ON
        else route_overflow_language(decision, language)
    )
    if provider:
        log_vendor_start('upload', tier, decision.route)
    return decision.route, provider, deferred
