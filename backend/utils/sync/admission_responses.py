"""Compatible admission responses for clients recovering retained sync audio."""

from typing import Optional, cast

from fastapi import HTTPException
from fastapi.responses import JSONResponse

from database.batch_pipeline_privacy import BatchPrivacyBlocked, BatchPrivacyReason
from utils.batch_pipeline.intake_support import UnavailableBranch, sync_unavailable_response
from utils.sync import capture_receipt_telemetry, designed_refusal

# Raise-site texts outside ``BatchPrivacyReason``, which reads them as UNKNOWN for control
# flow. Listed for the counter only, so its label set stays closed.
_UNLISTED_PRIVACY_TEXTS = frozenset(
    {
        'privacy_epoch_frozen',
        'privacy_epoch_unavailable',
        'recording_policy_changed',
        'shadow_artifact_owner',
        'shadow_artifact_state',
    }
)


def sync_content_in_progress_response(job_id: Optional[str]) -> JSONResponse:
    # Shipped clients keep the 409/Retry-After contract. New clients follow the
    # current owner instead of repeatedly posting the same audio bytes.
    return JSONResponse(
        status_code=409,
        headers={'Retry-After': '10'},
        content={
            'code': 'sync_content_in_progress',
            'detail': 'The same audio is already processing',
            'job_id': job_id,
            'poll_after_ms': 10000,
        },
    )


def _privacy_branch(error: BatchPrivacyBlocked) -> str:
    reason = error.reason
    text = error.args[0] if error.args else None
    if reason is BatchPrivacyReason.UNKNOWN and isinstance(text, str) and text in _UNLISTED_PRIVACY_TEXTS:
        return text
    return reason.value


def sync_disabled_headers(error: BatchPrivacyBlocked | None) -> dict[str, str]:
    return {'X-Omi-Sync-Disabled': 'account'} if error and error.account_sync_disabled is True else {}


def privacy_blocked_response(error: BatchPrivacyBlocked | None = None) -> JSONResponse:
    if error is not None and error.passing:
        # A phone never sends a file again after this 409, and the protection change will end.
        designed_refusal.mark_designed_refusal('privacy_passing')
        # Only data protection and privacy generation changes raise a passing fence.
        return sync_unavailable_response(cast(UnavailableBranch, _privacy_branch(error)))
    response = JSONResponse(
        status_code=409,
        headers=sync_disabled_headers(error),
        content={
            'code': 'sync_batch_privacy_blocked',
            'detail': 'Capture is unavailable for server processing',
        },
    )
    if error is not None:
        # Counter label only (#28256): the answer is the same for every reason, so name the
        # bounded privacy reason on the upload response counter's ``branch``.
        capture_receipt_telemetry.mark(response, reason='sync_batch_privacy_blocked', branch=_privacy_branch(error))
    return response


def owner_cancelled_response(job_id: str | None, *, total_files: int, lane: str) -> JSONResponse:
    return JSONResponse(
        status_code=202,
        content={
            'job_id': job_id,
            'status': 'failed',
            'reason_code': 'owner_cancelled',
            'total_files': total_files,
            'total_segments': 0,
            'poll_after_ms': 0,
            'lane': lane,
        },
    )


def sync_finalization_retrying() -> HTTPException:
    return HTTPException(
        status_code=503,
        detail='Sync recovery finalization is retrying; local audio remains available.',
        headers={'Retry-After': '10'},
    )
