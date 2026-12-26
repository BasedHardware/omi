"""Authenticated, bounded repair of missing pendant frames."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from database import redis_db
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.legal_holds import DestructiveOperationInProgress
from utils import omi_flags
from utils.batch_pipeline import pendant_journal_gaps as gaps
from utils.other import endpoints as auth

PENDANT_JOURNAL_FLAG_KEY = 'pendant_journal'
router = APIRouter()


class JournalGapSource(BaseModel, extra='allow'):
    capture_root: str
    clock_epoch: int
    source_frame: int


class JournalGapFrame(BaseModel, extra='allow'):
    sequence: int
    byte_offset: int
    bytes: int
    start: float
    samples: int
    gap_before: bool
    sha256: str
    source: JournalGapSource | None = None


class JournalGapReceipt(BaseModel, extra='allow'):
    bucket: str
    path: str
    generation: str
    sha256: str
    manifest_path: str
    manifest_generation: str
    manifest_sha256: str
    pcm_sha256: str | None = None
    conversation_id: str
    start: float
    samples: int
    sample_rate: int


class JournalGapResponse(BaseModel, extra='allow'):
    type: Literal['audio_custody']
    recording_session_id: str
    capture_root: str
    channel: Literal['0']
    frames: list[JournalGapFrame]
    receipt: JournalGapReceipt


# Replays return the original Listen rows. Preserve explicit nulls without adding absent optional keys.
@router.post('/v1/sync/audio/journal-gaps', response_model=JournalGapResponse, response_model_exclude_unset=True)
def journal_gaps(body: gaps.Gap, uid: str = Depends(auth.get_current_user_uid)):
    for policy, limit, window in (('journal_gaps:minute', 60, 60), ('journal_gaps:day', 500, 86400)):
        try:
            allowed, _, retry = redis_db.check_rate_limit(uid, policy, limit, window)
        except Exception as exc:
            raise HTTPException(503, 'rate_limit_unavailable') from exc
        if not allowed:
            raise HTTPException(429, 'rate_limited', headers={'Retry-After': str(retry)})
    flag = omi_flags.resolve(PENDANT_JOURNAL_FLAG_KEY, uid)
    if not flag or not flag.enabled:
        raise HTTPException(403, 'disabled')
    try:
        return gaps.accept(uid, body)
    except gaps.Pending:
        return JSONResponse({'status': 'pending'}, status_code=409)
    except gaps.Closed:
        return JSONResponse({'status': 'closed'}, status_code=409)
    except (BatchPrivacyBlocked, DestructiveOperationInProgress) as exc:
        raise HTTPException(403, 'privacy_blocked') from exc
