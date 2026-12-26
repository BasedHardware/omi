"""Owner-authenticated HTTP routes for local replay of allowance-held batch audio.

Mounts ``GET /v2/sync-local-files/held-audio``, ``GET /v2/sync-local-files/held-audio/{segment_id}/audio``,
and ``POST /v2/sync-local-files/held-audio/commit``. All routes require Firebase owner authentication,
strictly enforce per-account isolation, preserve server bytes until transcript commit succeeds,
and offload all Firestore/GCS work to bounded executors.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from time import monotonic
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from prometheus_client import Counter
from pydantic import BaseModel, ConfigDict, Field

from database.batch_pipeline_shadow_hook import shadow_from_env
from database.batch_pipeline_store import FirestoreStore
from utils.batch_pipeline import leaf_timings
from utils.batch_pipeline.artifact_policy import artifacts_for
from utils.executors import db_executor, run_blocking, storage_executor
from utils.other import endpoints as auth
from utils.sync.held_local_replay import (
    HeldUnitConflict,
    HeldUnitNotFound,
    HeldUnitUnavailable,
    HeldUnitValidationError,
    MAX_COMMIT_SEGMENTS,
    MAX_COMMIT_UNITS,
    MAX_LIST_LIMIT,
    commit_held_local_transcript,
    fetch_held_unit_audio,
    list_held_units,
)
from utils.sync.stage import InvalidSyncStage, current_stage

router = APIRouter()
logger = logging.getLogger(__name__)

_HELD_FAILURES = Counter(
    'omi_held_replay_failures_total', 'Best-effort phone replay failures since the previous manifest', ['reason']
)

# Fixed wire order. Pre-bind every label so no incoming value can select a series.
_FAILURE_COUNTERS = (
    _HELD_FAILURES.labels(reason='empty'),
    _HELD_FAILURES.labels(reason='invalid'),
    _HELD_FAILURES.labels(reason='quarantined'),
    _HELD_FAILURES.labels(reason='interrupted'),
)


def _record_failures(raw: str | None) -> None:
    # Reject the entire malformed sample without failing the manifest request.
    if raw and re.fullmatch(r'[0-9]{1,4}(?:,[0-9]{1,4}){3}', raw):
        for counter, count in zip(_FAILURE_COUNTERS, raw.split(',')):
            if int(count):
                counter.inc(int(count))


held_replay_uid = auth.with_rate_limit(
    auth.get_current_user_uid_no_byok_validation, 'sync:held_local_replay', fail_closed=True
)


class HeldLocalUnit(BaseModel):
    segment_id: str
    capture_at: float
    duration_seconds: float
    source_role: str
    record_origin: bool
    target_conversation_id: str | None = None
    job_id: str | None = None
    language: str = 'en'


class HeldLocalListResponse(BaseModel):
    units: list[HeldLocalUnit]
    next_cursor: str | None = None


class HeldLocalSegmentInput(BaseModel):
    model_config = ConfigDict(extra='ignore')
    id: str | None = None
    text: str = Field(..., min_length=1)
    speaker: str = 'SPEAKER_00'
    speaker_id: int = 0
    is_user: bool = False
    person_id: str | None = None
    start: float = Field(..., ge=0.0)
    end: float = Field(..., ge=0.0)
    stt_provider: str = 'on_device:local'


class HeldLocalCommitRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    segment_ids: list[str] = Field(..., min_length=1, max_length=MAX_COMMIT_UNITS)
    segments: list[HeldLocalSegmentInput] = Field(..., min_length=1, max_length=MAX_COMMIT_SEGMENTS)
    client_session_id: str = Field(..., min_length=1, max_length=128)
    target_conversation_id: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    language: str = 'en'


class HeldLocalCommitResponse(BaseModel):
    conversation_id: str
    status: Literal['committed', 'already_committed']
    committed_segment_ids: list[str]
    rejoined_existing: bool
    home_visible: bool
    segment_count: int | None = None


def _namespace() -> str:
    try:
        stage = current_stage()
    except InvalidSyncStage as error:
        raise HTTPException(status_code=503, detail='held_replay_stage_unavailable') from error
    if stage not in {'prod', 'dev'}:
        raise HTTPException(status_code=503, detail='held_replay_stage_unavailable')
    return f'batch_pipeline_{stage}'


def _store(namespace: str) -> Any:
    return shadow_from_env(FirestoreStore(namespace))


def _artifacts(store: Any) -> Any:
    return artifacts_for(store)


def _unavailable(error: HeldUnitUnavailable) -> HTTPException:
    return HTTPException(status_code=503, detail=error.code, headers={'Retry-After': '30'})


def _run_list(uid: str, namespace: str, cursor: str | None, limit: int) -> dict[str, Any]:
    return list_held_units(uid, store=_store(namespace), cursor=cursor, limit=limit)


def _run_download(uid: str, namespace: str, segment_id: str) -> bytes:
    started = monotonic()
    store = _store(namespace)
    with leaf_timings.capture_downloads() as reads:
        wav = fetch_held_unit_audio(uid, segment_id, store=store, artifacts=_artifacts(store))
    elapsed = monotonic() - started
    # A running worker can finish after the HTTP deadline. This measures preparation, not delivery.
    if elapsed >= 60:
        logger.info(
            'event=held_audio_slow_preparation elapsed_ms=%d metadata_ms=%d download_ms=%d wav_bytes=%d',
            round(elapsed * 1000),
            round(reads['download_metadata'] * 1000),
            round(reads['download'] * 1000),
            len(wav),
        )
    return wav


def _run_commit(uid: str, namespace: str, body: HeldLocalCommitRequest) -> HeldLocalCommitResponse:
    res = commit_held_local_transcript(
        uid,
        segment_ids=body.segment_ids,
        segments=[seg.model_dump() for seg in body.segments],
        client_session_id=body.client_session_id,
        target_conversation_id=body.target_conversation_id,
        started_at=body.started_at,
        finished_at=body.finished_at,
        language=body.language,
        store=_store(namespace),
    )
    return HeldLocalCommitResponse(
        conversation_id=res.conversation_id,
        status=res.outcome,
        committed_segment_ids=res.committed_segment_ids,
        rejoined_existing=res.rejoined_existing,
        home_visible=res.home_visible,
        segment_count=res.segment_count,
    )


@router.get('/v2/sync-local-files/held-audio', response_model=HeldLocalListResponse, tags=['v2'])
async def list_held_audio_endpoint(
    request: Request,
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=MAX_LIST_LIMIT),
    uid: str = Depends(held_replay_uid),
):
    namespace = _namespace()
    if cursor is None:
        _record_failures(request.headers.get('X-Omi-Held-Failures'))
    try:
        return await run_blocking(db_executor, _run_list, uid, namespace, cursor, limit)
    except HeldUnitValidationError as error:
        raise HTTPException(status_code=400, detail=error.code) from error
    except HeldUnitUnavailable as error:
        raise _unavailable(error) from error


@router.get(
    '/v2/sync-local-files/held-audio/{segment_id}/audio',
    tags=['v2'],
    response_class=Response,
    responses={
        200: {
            'description': 'Owner-authenticated held audio WAV payload.',
            'content': {
                'audio/wav': {'schema': {'type': 'string', 'format': 'binary'}},
            },
        },
    },
)
async def download_held_audio_endpoint(
    segment_id: str,
    uid: str = Depends(held_replay_uid),
):
    namespace = _namespace()
    try:
        wav_bytes = await run_blocking(storage_executor, _run_download, uid, namespace, segment_id)
    except HeldUnitNotFound as error:
        raise HTTPException(status_code=404, detail=error.code) from error
    except HeldUnitUnavailable as error:
        raise _unavailable(error) from error
    return Response(content=wav_bytes, media_type='audio/wav')


@router.post('/v2/sync-local-files/held-audio/commit', response_model=HeldLocalCommitResponse, tags=['v2'])
async def commit_held_audio_endpoint(
    body: HeldLocalCommitRequest,
    uid: str = Depends(held_replay_uid),
):
    namespace = _namespace()
    try:
        return await run_blocking(db_executor, _run_commit, uid, namespace, body)
    except HeldUnitNotFound as error:
        raise HTTPException(status_code=404, detail=error.code) from error
    except HeldUnitUnavailable as error:
        raise _unavailable(error) from error
    except HeldUnitValidationError as error:
        raise HTTPException(status_code=400, detail=error.code) from error
    except HeldUnitConflict as error:
        detail: Any = {'code': error.code}
        if error.conversation_id:
            detail['conversation_id'] = error.conversation_id
        raise HTTPException(status_code=409, detail=detail) from error
