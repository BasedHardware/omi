"""The upload door for a time the account's owner deleted: the sound stays on the phone and is listed for a person.

A held file gets the ``record_capture_conflict`` 409, before the age limit, so it is never refused for good. Every
released app keeps its file on that answer, and the current ones ask again each day. So the sound arrives by itself once
a person lets it through or the deleted time is taken back, at any age: a file that was listed keeps this right.

An account that ever had a deleted time never gets the final refusal for age, for no file: the phone would give up older
ones with it, also those that wait here or were let through and are still on their way. Such a file is listed too
(``too_old``), without that right, and asking again does not give it one.

A time is only proven (``config.deleted_time``) if the app would have marked a clock that it guessed. The phone app does
since 1.0.571. The Mac app dates what it loads from a recorder's storage with the time of the load, without a mark, so none
of its files is proven.

One request can carry held and other files. The phone then gets a 413, which makes it send them one by one
(``isolateBatchAfterRefusal``), and each gets its own answer. Older apps would give the files up on a 413: they get the
409 for all of them.
"""

from collections.abc import Sequence
from dataclasses import dataclass
import hashlib
import logging
import os
import time
from typing import Any

from fastapi import UploadFile
from fastapi.responses import JSONResponse

from config.app_version import parse_app_version
from config.deleted_time import Account, Verdict, item_id, judge, let_through
from config.recorded_time_tolerances import CLOCK_SKEW_SECONDS
from database.deleted_time import account_async, list_held, waited_before
from utils.batch_pipeline import live_upload
from utils.executors import run_blocking, sync_executor
from utils.observability.deleted_time import Site, observe
from utils.request_validation import parse_sync_filename_timestamp
from utils.sync.capture_clock import is_early_capture_time
from utils.sync.clock_run import capture_clock_run_from_path
from utils.sync.files import MAX_SYNC_FRAME_BYTES
from utils.sync.lanes import classify_sync_lane
from utils.sync.input_limits import opus_frame_samples, sync_pcm_format

logger = logging.getLogger(__name__)

# The first apps that send the files of a refused batch one by one.
SPLITS_BATCHES_FROM = (1, 0, 573, 0)
# The first apps that mark a file whose time they guessed.
MARKS_GUESSED_CLOCKS_FROM = (1, 0, 571, 0)


_Row = tuple[str, dict[str, Any]]


@dataclass(frozen=True)
class Door:
    """``answer`` keeps the upload on the phone. The rest is for one that the ordinary age limit refuses (``past_limit``):
    the key and the row of each file, whether a person let it through, and whether this app can send the files one by one.
    """

    answer: JSONResponse | None = None
    files: Sequence[_Row] = ()
    names: Sequence[str] = ()
    opened: Sequence[bool] = ()
    splits: bool = False


@dataclass(frozen=True)
class _File:
    name: str
    start: float | None
    seconds: float | None
    trusted: bool
    digest: str | None = None


def _read(file: UploadFile, now: float, marks_guesses: bool) -> _File:
    """What the name and the length say. Not trusted if the recorder doubted or lost its clock, or if it runs ahead."""
    name = os.path.basename(file.filename or '')
    try:
        start = float(parse_sync_filename_timestamp(name, enforce_window=False))
    except (IndexError, ValueError):
        start = None
    if start is not None and is_early_capture_time(start):
        start = None
    seconds = _seconds(file, name)
    if start is None or seconds is None:
        # Support can approve an item without a complete interval. Its name alone can be reused.
        digest = hashlib.sha256()
        try:
            while block := file.file.read(256 * 1024):
                digest.update(block)
        finally:
            file.file.seek(0)
        return _File(name, start, seconds, False, digest.hexdigest())
    ahead = start + seconds > now + CLOCK_SKEW_SECONDS
    return _File(name, start, seconds, marks_guesses and not ahead and not capture_clock_run_from_path(name))


def _seconds(file: UploadFile, name: str) -> float | None:
    """The length from the frames, without decoding. None: not a whole recording."""
    stream, total, pcm = file.file, 0, sync_pcm_format(name)
    stream.seek(0)
    try:
        while header := stream.read(4):
            size = int.from_bytes(header, 'little')
            if len(header) < 4 or not 0 < size <= MAX_SYNC_FRAME_BYTES or len(stream.read(size)) != size:
                return None
            total += size // pcm[1] if pcm else opus_frame_samples(name)
    finally:
        stream.seek(0)
    return total / (pcm[0] if pcm else 16000) or None


def _unreadable() -> JSONResponse:
    """Every released app keeps its files on this answer and pauses all uploads of the account for the time it names.

    A 503 without this reason starts a wait for each file instead, which some of them end after three days.
    """
    return JSONResponse(
        status_code=429,
        headers={'Retry-After': '60', 'X-Omi-Rate-Limit-Reason': 'backfill_capacity'},
        content={'code': 'backfill_capacity', 'detail': 'Try again soon; local audio was not consumed'},
    )


def _phone_since(first: tuple[int, ...], platform: str | None, app_version: str | None) -> bool:
    version = parse_app_version(app_version)
    return platform in ('ios', 'android') and version is not None and version >= first


def _one_by_one() -> JSONResponse:
    return JSONResponse(
        status_code=413,
        content={'code': 'deleted_time_mixed', 'detail': 'Send these files one by one', 'retryable': True},
    )


def _judge(
    uid: str, account: Account, files: Sequence[UploadFile], device: str | None, marks_guesses: bool
) -> tuple[list[Verdict], list[_Row], list[bool]]:
    now = time.time()
    rows: list[_Row] = []
    verdicts, opened = [], []
    for file in (_read(file, now, marks_guesses) for file in files):
        key = f'file:{device}:{file.name}' if file.digest is None else f'file:{device}:{file.name}:{file.digest}'
        verdict = judge(account, file.start, file.seconds, trusted=file.trusted, item=item_id(key))
        observe(Site.UPLOAD, verdict)
        reason = 'deleted_time' if file.trusted and file.seconds else 'no_sure_date'
        row = {'what': 'file', 'start': file.start, 'seconds': file.seconds, 'device': device, 'reason': reason}
        rows.append((key, row))
        verdicts.append(verdict)
        opened.append(let_through(account, file.start, file.seconds or 0.0, item_id(key)))
    list_held(uid, {key: row for (key, row), verdict in zip(rows, verdicts) if verdict is Verdict.HOLD})
    return verdicts, rows, opened


async def check(
    uid: str, files: Sequence[UploadFile], *, device: str | None, platform: str | None, app_version: str | None
) -> Door:
    try:
        account = await account_async(uid)
        if not account.listed or not files:
            return Door()
        marks = _phone_since(MARKS_GUESSED_CLOCKS_FROM, platform, app_version)
        verdicts, rows, opened = await run_blocking(
            sync_executor, _judge, uid, account, files, device or platform, marks
        )
    except Exception as error:
        return Door(_unread(error))
    splits = _phone_since(SPLITS_BATCHES_FROM, platform, app_version)
    if Verdict.HOLD in verdicts:
        return Door(_one_by_one() if splits and Verdict.KEEP in verdicts else live_upload.deleted_time_conflict())
    return Door(files=rows, names=[f.filename or '' for f in files], opened=opened, splits=splits)


async def past_limit(uid: str, door: Door, ordinary: JSONResponse, *, now: float | None = None) -> JSONResponse | None:
    """The answer to an upload that is too old and has none of the ordinary exceptions. None: it goes on."""
    if not door.files:
        return ordinary
    try:
        waited = await run_blocking(sync_executor, waited_before, uid, [key for key, _ in door.files])
        eligible = [opened or before for opened, before in zip(door.opened, waited)]
        # The oldest file decided the batch. Apply the same rule and clock to each sibling.
        if len(eligible) > 1:
            for i, name in enumerate(door.names):
                if classify_sync_lane([name], client_device_id=None, now=now).automatic_recovery_allowed:
                    eligible[i] = True
        if all(eligible):
            return None
        if any(eligible) and door.splits:
            return _one_by_one()
        rows = {key: {**row, 'reason': 'too_old'} for (key, row), may in zip(door.files, eligible) if not may}
        await run_blocking(sync_executor, list_held, uid, rows)
    except Exception as error:
        return _unread(error)
    return live_upload.deleted_time_conflict(too_old=True)


def _unread(error: Exception) -> JSONResponse:
    logger.warning('event=sync_deleted_time_unread exception_type=%s', type(error).__name__)
    observe(Site.UPLOAD, None)
    return _unreadable()
