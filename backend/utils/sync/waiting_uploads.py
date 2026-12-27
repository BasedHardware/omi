"""The upload age limit waits for a recording that only the server's own refusals kept on the phone.

``backfill_lookback_exceeded`` is final on the phone, so a recording the server kept refusing for another
reason would be lost at the ordinary limit. Each refusal for a reason in ``KEEPS`` ("Retain local audio") of a
file from ``RECORD_FROM`` on is recorded, and a recorded file passes the age check until ``MAXIMUM_AGE``;
every later check still applies. The record is the only proof: without it the ordinary limit decides.

Owners in the ``no-upload-age-limit`` cohort have no limit: their sound waited because the server took none
(``no-server-text``), which leaves no record here.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from typing import Any

from fastapi.responses import JSONResponse

from config.rollout_cohorts import NO_UPLOAD_AGE_LIMIT_COHORT, in_rollout_cohort
from database import waiting_uploads as store
from database.sync_content_documents import LEDGER_RETENTION_DAYS
from utils.request_validation import parse_sync_filename_timestamp
from utils.sync import capture_receipt_telemetry, upload_retry_mark
from utils.sync.capture_clock import is_early_capture_time
from utils.sync.lanes import SyncLaneDecision, maximum_backfill_age_seconds
from utils.sync.upload_names import canonical_sync_upload_filenames
from utils.sync.upload_response_attribution import attribute

logger = logging.getLogger(__name__)

DAY = 86400
RECORD_FROM = 45 * DAY
MAXIMUM_AGE = RECORD_FROM + LEDGER_RETENTION_DAYS * DAY
CONFLICT = 'record_capture_conflict'  # A 409. Its branch is the reason; a 503 names the reason itself.
# ``live_upload``'s waits and conflicts, without ``content_receipt_conflict`` and ``alias_conflict``: there the
# server has these very bytes, or the person cancelled them, so the file is not merely delayed. Nor
# ``deleted_time_too_old``: a refusal for age must not lift the age limit.
KEEPS = frozenset("""
    session_invalid session_mismatch recovery_invalid recovery_not_ready handoff_conflict replay_not_ready
    target_unresolved reservation_pending owner_claim_raced owner_context_mismatch receipt_status_missing
    record_jobs_missing audio_coverage_unproven artifact_lookup_failed coverage_check_failed alias_write_failed
    receipt_status_read_failed deleted_time
""".split())
WAITS, ACCEPTED = 'waits', 'accepted'


def _captured(names: Iterable[str], minimum_age: float, now: float) -> dict[str, float]:
    """Capture time by staged name, of the files older than ``minimum_age``. A reset clock proves no age."""
    found: dict[str, float] = {}
    for raw in names:
        [name] = canonical_sync_upload_filenames([os.path.basename(raw)])
        try:
            capture = float(parse_sync_filename_timestamp(name))
        except (IndexError, ValueError):
            continue
        if now - capture > minimum_age and not is_early_capture_time(capture):
            found[name] = capture
    return found


def proves_waiting(answer: Any) -> bool:
    _status, reason, branch, _memo = attribute(answer)
    return (branch if reason == CONFLICT else reason) in KEEPS


def observe(uid: str, names: Iterable[str], outcome: str) -> None:
    """Record a refusal, or that the file was taken. Best effort: the phone offers a kept file again every day."""
    if outcome not in (WAITS, ACCEPTED):
        return
    now = time.time()
    try:
        captured = _captured(names, RECORD_FROM, now)
        if captured and outcome == ACCEPTED:
            store.accept(uid, captured)
        elif captured:
            store.remember(uid, captured, oldest=now - MAXIMUM_AGE, keep_seconds=MAXIMUM_AGE - RECORD_FROM)
    except Exception as error:
        logger.warning('event=waiting_upload_record outcome=error exception_type=%s', type(error).__name__)


def _keep() -> JSONResponse:
    """Hold this recording only.

    Released apps pause every upload of the account on a 5xx with an integer ``Retry-After``, unless the body has
    this code (``sync_upload_gate.dart``).
    """
    response = JSONResponse(
        status_code=503,
        headers={
            'Retry-After': format_datetime(
                datetime.now(timezone.utc) + timedelta(seconds=upload_retry_mark.MIN_WAIT_SECONDS), usegmt=True
            )
        },
        content={
            'code': upload_retry_mark.CODE,
            'detail': 'Sync is temporarily unavailable; retain local audio',
            'retry_after_seconds': upload_retry_mark.MIN_WAIT_SECONDS,
        },
    )
    # Names our own answer, so that it is never taken for a refusal worth recording.
    capture_receipt_telemetry.mark(response, reason='sync_batch_unavailable', branch='waiting_upload_unproven')
    return response


def past_limit(uid: str, names: Iterable[str], decision: SyncLaneDecision) -> JSONResponse | None:
    """The answer to an upload past the ordinary age limit. None: every file past it is on record, or no limit."""
    verdict = 'refuse'
    captured = _captured(names, maximum_backfill_age_seconds(), time.time())
    try:
        if in_rollout_cohort(uid, NO_UPLOAD_AGE_LIMIT_COHORT):
            verdict = 'admit'
        elif captured and decision.maximum_age_seconds is not None and decision.maximum_age_seconds <= MAXIMUM_AGE:
            recorded, others = store.lookup(uid, captured)
            # The final refusal would make the phone give up this owner's older recorded files too.
            verdict = 'admit' if recorded else 'keep' if others else 'refuse'
    except Exception as error:
        logger.warning('event=waiting_upload_lookup outcome=error exception_type=%s', type(error).__name__)
        verdict = 'keep'
    logger.info('event=waiting_upload_past_limit verdict=%s', verdict)
    if verdict == 'admit':
        return None
    if verdict == 'keep':
        return _keep()
    return JSONResponse(
        status_code=422,
        content={
            'code': 'backfill_lookback_exceeded',
            'detail': 'Recording is older than the automatic recovery window; local audio was not consumed',
            'lane': decision.lane.value,
        },
    )
