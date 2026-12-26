"""The upload door for a time the account's owner deleted: hold the sound on the phone.

A held file gets the ``record_capture_conflict`` 409, before the age limit, so it is never refused for good. Every
released app keeps its file on that answer, and the current ones ask again each day, so the sound arrives by itself
once the time is taken back. A file from a time that was taken back passes the age limit: the hold made it wait.

One request can carry deleted and kept files. The phone then gets a 413, which makes it send them one by one
(``isolateBatchAfterRefusal``), and each gets its own answer. Older apps would give the files up on a 413: they get
the 409 for all of them.
"""

from collections.abc import Sequence
from dataclasses import dataclass
import logging
import time

from fastapi.responses import JSONResponse

from config import deleted_time
from config.app_version import parse_app_version
from config.deleted_time import Mode, Verdict
from database.deleted_time import scoped_times
from utils.batch_pipeline import live_upload
from utils.batch_pipeline.intake_support import sync_unavailable_response
from utils.executors import db_executor, run_blocking
from utils.observability.deleted_time import Site, observe
from utils.request_validation import parse_sync_filename_timestamp
from utils.sync.capture_clock import is_early_capture_time, is_implausible_future_capture_time
from utils.sync.clock_run import capture_clock_run_from_path

logger = logging.getLogger(__name__)

# The first apps that send the files of a refused batch one by one.
SPLITS_BATCHES_FROM = (1, 0, 573, 0)


@dataclass(frozen=True)
class Door:
    """``answer`` keeps the upload on the phone. The rest is for an upload that the ordinary age limit would refuse:
    with ``passes_age`` every file only grew old while it was held, and ``if_too_old`` is the answer if some did."""

    answer: JSONResponse | None = None
    passes_age: bool = False
    if_too_old: JSONResponse | None = None


def _capture(name: str, now: float) -> float | None:
    """The start this file's name claims, or None when the recorder itself doubted or lost its clock."""
    try:
        start = float(parse_sync_filename_timestamp(name))
    except (IndexError, ValueError):
        return None
    if capture_clock_run_from_path(name) or is_early_capture_time(start):
        return None
    return None if is_implausible_future_capture_time(start, now=now) else start


def _splits_batches(platform: str | None, app_version: str | None) -> bool:
    version = parse_app_version(app_version)
    return platform in ('ios', 'android') and version is not None and version >= SPLITS_BATCHES_FROM


def _one_by_one() -> JSONResponse:
    return JSONResponse(
        status_code=413,
        content={'code': 'deleted_time_mixed', 'detail': 'Send these files one by one', 'retryable': True},
    )


def _keep(uneven: bool, platform: str | None, app_version: str | None) -> JSONResponse:
    """``uneven``: the files of this request need different answers."""
    if uneven and _splits_batches(platform, app_version):
        return _one_by_one()
    return live_upload.deleted_time_conflict()


async def judge(uid: str, names: Sequence[str], *, platform: str | None, app_version: str | None) -> Door:
    if deleted_time.mode() is Mode.OFF or not names:
        return Door()
    try:
        times = await run_blocking(db_executor, scoped_times, uid)
    except Exception as error:
        logger.warning('event=sync_deleted_time_unread exception_type=%s', type(error).__name__)
        observe(Site.UPLOAD, None)
        return Door(sync_unavailable_response('deleted_time_unread'))
    now = time.time()
    starts = [_capture(name, now) for name in names]
    verdicts = [deleted_time.judge_file(times.spans, at, trusted=at is not None) for at in starts]
    for verdict in verdicts if times.spans else ():
        observe(Site.UPLOAD, verdict)
    if Verdict.HOLD in verdicts:
        return Door(_keep(Verdict.KEEP in verdicts, platform, app_version))
    waited = [at is not None and deleted_time.may_touch(times.lifted, at) for at in starts]
    if all(waited) or not any(waited):
        return Door(passes_age=all(waited))
    return Door(if_too_old=_keep(True, platform, app_version))
