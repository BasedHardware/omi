"""A phone sends the sound of recordings whose text is already stored. Mounted by ``routers.sync``.

``GET /v2/sync-local-files/audio-resend`` names stretches of time, ``POST .../audio-resend/{window_id}`` takes the
files of one, ``POST .../audio-resend/{page}/held`` how many of a page's stretches the phone still has. Their own path,
so a server without it answers 404 and can never take the files for a new recording. No answer says that a phone may
delete its copy. The app calls them by hand, so they are not in the client schema.
"""

import logging
import os
import shutil
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, Field
from starlette.datastructures import FormData, UploadFile
from starlette.requests import ClientDisconnect

from config.reliability_experiments import AUDIO_RESEND_FLAG_KEY, enabled
from utils.executors import db_executor, run_blocking, sync_executor
from utils.multipart import MB, MultipartLimits, parse_multipart_form
from utils.other import endpoints as auth
from utils.other.owned_paths import is_sync_path_segment
from utils.sync.files import get_timestamp_from_path

logger = logging.getLogger(__name__)
router = APIRouter()

# A stretch is at most five minutes, but files are only ever sent whole: many of ten seconds, or two of fifteen minutes.
MAX_FILES = 80
# Cloud Run takes 32 MiB in one request, and what it refuses never gets here to be counted. Raw sound at 16 kHz fits for
# a quarter of an hour, Opus for far longer than ``resent_audio`` decodes at once.
MAX_BODY = 30 * MB
MAX_NAME = 200  # Bytes. Longer than any recorder's, with room for the names decoding makes of it.
LIMITS = MultipartLimits(max_files=MAX_FILES, max_fields=0, max_body_size=MAX_BODY)
MAX_PAGE = 99


def _pipeline():
    # Loads on first use: routers.sync imports this module, and its import-isolated test harnesses stub the storage and
    # Firestore packages the save pulls in (as in ``owner_cancel_endpoint``).
    from utils.batch_pipeline import resent_audio

    return resent_audio


Result = Literal['stored', 'not_needed', 'unproven', 'later']
_owner = auth.with_rate_limit(auth.get_current_user_uid, 'sync:audio_resend')


class AudioResendWindow(BaseModel):
    id: str
    start: float
    end: float


class AudioResendWindows(BaseModel):
    windows: list[AudioResendWindow]
    next_page: int | None = None


class AudioResendResult(BaseModel):
    result: Result


class AudioResendHeld(BaseModel, extra='forbid'):
    """Two numbers and nothing else: no names, no times."""

    windows: int = Field(ge=0, le=1000)
    seconds: float = Field(ge=0, le=1_000_000, allow_inf_nan=False)


async def admitted(uid: str = Depends(_owner)) -> str:
    if not await run_blocking(db_executor, enabled, AUDIO_RESEND_FLAG_KEY, uid):
        raise HTTPException(status_code=404, detail='Not found')
    return uid


@router.get('/v2/sync-local-files/audio-resend', response_model=AudioResendWindows, include_in_schema=False)
async def list_audio_resend_windows(
    page: Annotated[int, Query(ge=0, le=MAX_PAGE)] = 0, uid: str = Depends(admitted)
) -> AudioResendWindows:
    windows, following = await run_blocking(db_executor, lambda: _pipeline().wanted(uid, page))
    return AudioResendWindows(windows=[AudioResendWindow(**window) for window in windows], next_page=following)


@router.post('/v2/sync-local-files/audio-resend/{page}/held', status_code=204, include_in_schema=False)
async def report_audio_resend_held(
    page: Annotated[int, Path(ge=0, le=MAX_PAGE)], held: AudioResendHeld, uid: str = Depends(admitted)
) -> None:
    await run_blocking(db_executor, lambda: _pipeline().report(uid, page, held.windows, held.seconds))


async def _form(request: Request) -> FormData:
    """The files, read by hand and not by the route: after the account is known, so that a refusal counts for it too."""
    if not request.headers.get('content-type', '').lower().startswith('multipart/form-data'):
        raise HTTPException(status_code=415, detail='Upload the files as multipart/form-data.')
    try:
        form = await parse_multipart_form(request, max_part_size=MAX_BODY, limits=LIMITS)
    except ClientDisconnect:  # Nobody reads the answer, but a phone on slow Wi-Fi would break off every day for good.
        raise HTTPException(status_code=400, detail='The upload broke off.') from None
    names = [file.filename or '' for file in _files(form)]
    if not names or len(set(names)) != len(names) or not all(map(_valid_name, names)):
        await form.close()
        raise HTTPException(status_code=400, detail='Invalid sync file')
    return form


def _files(form: FormData) -> list[UploadFile]:
    return [part for part in form.getlist('files') if isinstance(part, UploadFile)]


def _receive(uid: str, window_id: str, files: list[UploadFile]) -> Result:
    with TemporaryDirectory() as scratch:
        paths = [os.path.join(scratch, file.filename or '') for file in files]
        for path, file in zip(paths, files):
            with open(path, 'wb') as out:
                shutil.copyfileobj(file.file, out)
        return _pipeline().receive(uid, window_id, paths, lambda: enabled(AUDIO_RESEND_FLAG_KEY, uid))


def _valid_name(name: str) -> bool:
    if len(name.encode()) > MAX_NAME:
        return False
    try:
        return is_sync_path_segment(name) and name.endswith('.bin') and get_timestamp_from_path(name) > 0
    except (IndexError, ValueError):
        return False


@router.post('/v2/sync-local-files/audio-resend/{window_id}', response_model=AudioResendResult, include_in_schema=False)
async def receive_audio_resend(
    window_id: Annotated[str, Path(pattern=r'^[0-9]{1,2}\.w[0-9a-f]{15}$')],
    request: Request,
    uid: str = Depends(admitted),
) -> AudioResendResult:
    try:
        try:
            form = await _form(request)
        except HTTPException:
            await run_blocking(db_executor, lambda: _pipeline().turned_away(uid, window_id))
            raise
        try:
            return AudioResendResult(result=await run_blocking(sync_executor, _receive, uid, window_id, _files(form)))
        finally:
            await form.close()
    except HTTPException:
        raise
    except Exception as error:
        if not _pipeline().go_session_audio.transient(error):
            raise
        logger.warning('event=audio_resend result=error exception_type=%s', type(error).__name__)
        raise HTTPException(status_code=503, detail='Retry later', headers={'Retry-After': '300'}) from None
