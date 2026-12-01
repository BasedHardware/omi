"""Phone-first answer for a sync upload refused over the monthly allowance (SCA-6157 C).

A free owner's phone-first client keeps over-allowance audio on the phone and
transcribes it there. Intake answers ``kept_on_device`` instead of parking the
upload; nothing server-side waits for it.
"""

import time

from fastapi.responses import JSONResponse

from database import batch_pipeline_allowance_hold as allowance_hold
from database.batch_pipeline_intake import KEPT_ON_DEVICE_REASON_CODE, KEPT_ON_DEVICE_STATUS, keep_on_device
from utils.executors import db_executor, run_blocking
from utils.sync import future_capture_request
from utils.sync.future_capture_request import Outcome as FutureCaptureOutcome


def kept_on_device_status(job_id: str, intake: dict) -> dict:
    """The receipt answer for a phone-first upload refused over the monthly allowance (SCA-6157 C).

    ``retry_after`` is when the monthly cloud allowance renews. The phone keeps
    the WAL and transcribes it on the device; nothing server-side is waiting.
    """
    from utils.sync.held_audio_summary import next_utc_month_start

    return {
        'job_id': job_id,
        'status': KEPT_ON_DEVICE_STATUS,
        'reason_code': KEPT_ON_DEVICE_REASON_CODE,
        'lane': intake['lane'],
        'total_files': intake['total_files'],
        'total_segments': intake.get('total_segments', 0),
        'processed_segments': 0,
        'successful_segments': 0,
        'failed_segments': 0,
        'errors': [],
        'result': None,
        'retry_after': max(0, next_utc_month_start() - int(time.time())),
        'poll_after_ms': 0,
    }


def kept_on_device_response(status: dict) -> JSONResponse:
    return JSONResponse(
        status_code=202,
        content={
            key: status[key]
            for key in (
                'job_id',
                'status',
                'reason_code',
                'retry_after',
                'total_files',
                'total_segments',
                'poll_after_ms',
                'lane',
            )
        },
    )


def keeps_on_device(phone_first: bool, intake_context: dict | None, *, provider: bool, server_held: tuple) -> bool:
    """A plain phone upload from a phone-first client of a free owner (SCA-6157 C).

    Paid, trial and unknown entitlements keep today's parking. ``server_held`` lists
    the upload's server-custody markers (record custody, cap-hold adapter, repair,
    coalescing, legacy adoption, an automatic release, a funded-period re-entry);
    any one set means there is no phone copy to keep.
    """
    return (
        phone_first
        and not provider
        and not any(server_held)
        and (intake_context or {}).get('upload_entitlement') == 'free'
        and allowance_hold.keep_on_device_enabled()
    )


async def kept_on_device_answer(
    store,
    refusal: allowance_hold.IntakeRefusal | None,
    items: list,
    source_aliases: dict,
    *,
    phone_first: bool,
    intake_context: dict | None,
    provider: bool,
    server_held: tuple,
    uid: str,
    job_id: str,
    content_id: str,
    total_files: int,
    lane: str,
) -> JSONResponse | None:
    """The ``kept_on_device`` answer, or None to admit normally (parking still applies).

    None also when a release check crossed the probe: the refusal is then stale
    and would not park either.
    """
    if refusal is None or not phone_first:
        return None

    def keep() -> bool:
        # The live switch read and the transaction both run off the event loop.
        if not keeps_on_device(phone_first, intake_context, provider=provider, server_held=server_held):
            return False
        return keep_on_device(
            store,
            items,
            uid=uid,
            job_id=job_id,
            content_id=content_id,
            total_files=total_files,
            lane=lane,
            source_aliases=source_aliases,
            refusal=refusal,
            now=time.time(),
        )

    if not await run_blocking(db_executor, keep):
        return None
    future_capture_request.mark(FutureCaptureOutcome.PREFLIGHT_REFUSED)
    return kept_on_device_response(
        kept_on_device_status(job_id, {'lane': lane, 'total_files': total_files, 'total_segments': len(items)})
    )
