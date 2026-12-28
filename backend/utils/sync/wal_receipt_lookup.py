"""Metadata-only WAL retry probes. Only exact admitted content can return a job handle."""

import time

from fastapi import HTTPException, Response
from fastapi.responses import JSONResponse

from config.sync_owner_cancel import owner_cancelled
from config.batch_pipeline_coverage_wait import coverage_recovery_due_at, coverage_recovery_enabled
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.record_custody_append import resolve_target
from database.sync_record_wait_cache import first_recovery_wait
from utils.batch_pipeline.intake import get_durable_job_status
from utils.sync.admission_responses import privacy_blocked_response
from utils.executors import db_executor, run_blocking
from utils.sync import legacy_dark
from utils.sync.capture_clock import is_early_capture_time
from utils.sync.capture_manifest import RECOVERY_HEADER, issue_coverage_recovery_handle, validate_file_claims
from utils.sync.content_id import sync_content_id_from_claims
from utils.sync.files import get_timestamp_from_path
from utils.sync.poll_limit import SYNC_POLL_WINDOW_SECONDS, admit_sync_job_poll
from utils.sync.upload_names import canonical_sync_upload_filenames


def accepted_wal_receipt(uid: str, claims: list[dict]) -> Response:
    """Reattach to the admission transaction for these exact original files."""
    if not admit_sync_job_poll(uid):
        raise HTTPException(429, 'Receipt lookup throttled', headers={'Retry-After': str(SYNC_POLL_WINDOW_SECONDS)})
    try:
        files = validate_file_claims(claims)
    except ValueError as error:
        raise HTTPException(422, 'Invalid receipt lookup') from error
    names = canonical_sync_upload_filenames([file['name'] for file in files])
    content_id = sync_content_id_from_claims(uid, [(name, file['sha256']) for name, file in zip(names, files)])
    row = legacy_dark.read_ledger_row(uid, content_id) or {}
    job_id = row.get('job_id')
    if (
        row.get('dispatch_protocol') != 'batch_v1'
        or row.get('artifact_missing_units')
        or owner_cancelled(row)
        or not isinstance(job_id, str)
    ):
        return Response(status_code=204)
    try:
        status = get_durable_job_status(job_id, uid, artifact_retry=True)
    except BatchPrivacyBlocked as error:
        return privacy_blocked_response(error)
    except HTTPException as error:
        if error.status_code == 404:
            return Response(status_code=204)
        raise
    if (
        not status
        or status.get('reason_code') == 'batch_artifact_missing'
        or status.get('status') not in {'queued', 'processing', 'completed'}
    ):
        return Response(status_code=204)
    # Only the handle crosses this boundary. Polling retains all existing
    # held/partial/failure semantics and the local bytes until confirmation.
    return JSONResponse(
        status_code=202,
        headers={'X-Omi-Wal-Receipt': 'found'},
        content={key: status[key] for key in ('job_id', 'status', 'total_files', 'total_segments', 'poll_after_ms')},
    )


async def prepare_coverage_recovery(
    uid: str,
    device_id: str | None,
    conversation_id: str,
    recording_session_id: str | None,
    claims: list[dict[str, str]],
) -> Response:
    if device_id and len(claims) == 1 and coverage_recovery_enabled(uid):
        try:
            claim = validate_file_claims(claims)[0]
            name = claim['name']
            capture_at = get_timestamp_from_path(name)
            session = recording_session_id.strip() if isinstance(recording_session_id, str) else None
            explicit_target = None if conversation_id == '-' else conversation_id
            target = await run_blocking(db_executor, resolve_target, uid, explicit_target, session)
            if not target or target == '-':
                return Response(status_code=204)
            content_id = sync_content_id_from_claims(uid, [(name, claim['sha256'])])
            first_wait = await run_blocking(db_executor, first_recovery_wait, device_id, target, content_id)
            now = time.time()
            if first_wait is not None and 0 < first_wait <= now:
                due = coverage_recovery_due_at(first_wait, capture_at)
                if not is_early_capture_time(capture_at) and now >= due:
                    grant = issue_coverage_recovery_handle(uid, device_id, target, claim)
                    return Response(status_code=204, headers={RECOVERY_HEADER: grant})
        except (ValueError, RuntimeError):
            pass
    return Response(status_code=204)
