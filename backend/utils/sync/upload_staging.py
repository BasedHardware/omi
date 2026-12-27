"""Upload staging for the batch ``/v2/sync-local-files`` front door.

Class (b) helpers moved verbatim out of the deleted ``utils/sync/pipeline.py`` (plan C C11): the
front door must not depend on a frozen retiring module.
"""

# pyright: reportPrivateUsage=false, reportUnusedFunction=false, reportUnusedVariable=false, reportUnusedImport=false, reportUnnecessaryComparison=false, reportAssignmentType=false, reportIndexIssue=false, reportArgumentType=false

from __future__ import annotations

import logging
import os
import shutil
import time
from datetime import datetime, timezone
from typing import List
from fastapi import HTTPException, UploadFile
from utils.observability.fallback import record_fallback
from utils.sync.capture_clock import (
    CaptureTimeWindowError,
    SyncCaptureTimeRejected,
    capture_time_rejection,
    is_early_capture_time,
)
from utils.sync.files import get_timestamp_from_path
from utils.metrics import OMI_SYNC_CAPTURE_TIME_TOTAL
from utils.observability.reasons import ReasonFamily, SyncCaptureTimeReason, reason_label

logger = logging.getLogger(__name__)


def _record_capture_time_admission(outcome: SyncCaptureTimeReason, ahead_seconds: float = 0.0) -> None:
    """Count one capture-time admission disposition; log only the notable ones.

    Plain acceptances are counter-only (per-file volume); skew and rejections
    get a log line so the readback can count and sample both sides.
    """
    closed_outcome = reason_label(ReasonFamily.SYNC_CAPTURE_TIME, outcome, SyncCaptureTimeReason)
    try:
        OMI_SYNC_CAPTURE_TIME_TOTAL.labels(
            outcome=reason_label(ReasonFamily.SYNC_CAPTURE_TIME, outcome, SyncCaptureTimeReason)
        ).inc()
    except Exception:
        pass
    if outcome != SyncCaptureTimeReason.ACCEPTED:
        logger.info(
            'event=sync_capture_time outcome=%s reason=%s ahead_seconds=%.1f',
            closed_outcome,
            closed_outcome,
            ahead_seconds,
        )
    if outcome is SyncCaptureTimeReason.ACCEPTED_EARLY_CLAMPED:
        record_fallback(component='sync_dispatch', from_mode='none', to_mode='none', reason='other', outcome='degraded')


def _retrieve_file_paths_v2(files: List[UploadFile], uid: str, job_id: str, *, probe_future: bool = False):
    """Like retrieve_file_paths but uses a job-specific directory to avoid concurrency conflicts."""
    names = [file.filename for file in files if file.filename]
    if len(set(names)) != len(names):
        # Each body is written to its own name, so a repeat would overwrite an
        # earlier body before anything can keep it. Refuse before writing: a
        # request-level 400 makes the app retry each retained file on its own.
        raise HTTPException(status_code=400, detail={'code': 'invalid_file', 'message': 'Repeated sync filename'})
    directory = f'syncing/{uid}/{job_id}/'
    os.makedirs(directory)
    try:
        paths = []
        for file in files:
            filename = file.filename
            if not filename:
                raise HTTPException(
                    status_code=400, detail={'code': 'invalid_file', 'message': 'Missing sync filename'}
                )
            if '/' in filename or '\\' in filename or not filename.endswith('.bin'):
                raise HTTPException(
                    status_code=400, detail={'code': 'invalid_file', 'message': 'Invalid sync file format'}
                )
            if '_' not in filename:
                raise HTTPException(
                    status_code=400, detail={'code': 'invalid_file', 'message': 'Invalid sync file format'}
                )
            try:
                timestamp = get_timestamp_from_path(filename)
            except CaptureTimeWindowError as error:
                _record_capture_time_admission(error.capture_time_reason)
                raise SyncCaptureTimeRejected() from error
            except ValueError:
                _record_capture_time_admission(SyncCaptureTimeReason.REJECTED_MALFORMED)
                raise SyncCaptureTimeRejected()

            time_val = datetime.fromtimestamp(timestamp, tz=timezone.utc)
            now = datetime.now(timezone.utc)
            ahead_seconds = (time_val - now).total_seconds()
            rejection = capture_time_rejection(time_val, now=now)
            if rejection is not None and not (probe_future and rejection is SyncCaptureTimeReason.REJECTED_FUTURE):
                # Defense in depth: the shared parser already enforces this window.
                _record_capture_time_admission(rejection, ahead_seconds=ahead_seconds)
                raise SyncCaptureTimeRejected()
            if rejection is None:
                _record_capture_time_admission(
                    (
                        SyncCaptureTimeReason.ACCEPTED_EARLY_CLAMPED
                        if is_early_capture_time(timestamp)
                        else (
                            SyncCaptureTimeReason.ACCEPTED_FUTURE_SKEW
                            if ahead_seconds > 0
                            else SyncCaptureTimeReason.ACCEPTED
                        )
                    ),
                    ahead_seconds=max(0.0, ahead_seconds),
                )

            path = f"{directory}{filename}"
            try:
                with open(path, "wb") as buffer:
                    shutil.copyfileobj(file.file, buffer)
                paths.append(path)
            except Exception as error:
                raise HTTPException(status_code=500, detail='Unable to stage sync file') from error
        return paths
    except Exception:
        # The caller has no paths until this function returns successfully.
        # No custody or worker handoff can use this request's staging yet.
        try:
            shutil.rmtree(directory)
        except OSError as error:
            logger.error('event=sync_cleanup outcome=failed exception_type=%s', type(error).__name__)
        raise
