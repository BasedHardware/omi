"""The upload door for a time the account's owner deleted: hold the sound on the phone.

A held upload gets the ``record_capture_conflict`` 409. Every released app keeps its file on that answer, and the
current ones ask again each day, so the sound arrives by itself once the time is taken back. An upload that is part
deleted and part kept goes on: the send check judges each piece by its measured length.
"""

from collections.abc import Sequence
import logging
import time

from fastapi.responses import JSONResponse

from config import deleted_time
from config.deleted_time import DeletedSpan, Mode, Verdict
from database.deleted_time import read_spans
from utils import deleted_time_counts
from utils.batch_pipeline import live_upload
from utils.batch_pipeline.intake_support import sync_unavailable_response
from utils.executors import db_executor, run_blocking
from utils.observability.deleted_time import Site, observe
from utils.request_validation import parse_sync_filename_timestamp
from utils.sync.capture_clock import is_early_capture_time, is_implausible_future_capture_time
from utils.sync.clock_run import capture_clock_run_from_path

logger = logging.getLogger(__name__)


def _capture(name: str, now: float) -> float | None:
    """The start this file's name claims, or None when the recorder itself doubted or lost its clock."""
    try:
        start = float(parse_sync_filename_timestamp(name))
    except (IndexError, ValueError):
        return None
    if capture_clock_run_from_path(name) or is_early_capture_time(start):
        return None
    return None if is_implausible_future_capture_time(start, now=now) else start


def _judge(names: Sequence[str], spans: Sequence[DeletedSpan], now: float) -> list[Verdict]:
    starts = [_capture(name, now) for name in names]
    return [deleted_time.judge_file(spans, start, trusted=start is not None, now=now) for start in starts]


async def answer(uid: str, names: Sequence[str]) -> JSONResponse | None:
    """The response that keeps this upload on the phone, or None to go on."""
    mode = deleted_time.mode()
    if mode is Mode.OFF or not names:
        return None
    if mode is Mode.COUNT:
        deleted_time_counts.later(uid, lambda spans, now: _judge(names, spans, now), site=Site.UPLOAD)
        return None
    try:
        spans = await run_blocking(db_executor, read_spans, uid)
    except Exception as error:
        logger.warning('event=sync_deleted_time_unread exception_type=%s', type(error).__name__)
        observe(Site.UPLOAD, mode, None)
        return sync_unavailable_response('deleted_time_unread')
    if not spans:
        return None
    verdicts = _judge(names, spans, time.time())
    for verdict in verdicts:
        observe(Site.UPLOAD, mode, verdict)
    return None if Verdict.KEEP in verdicts else live_upload.deleted_time_conflict()
