"""Retired Episodes API (SCA-5535) and the Home feed routes that share this router.

Episodes are deleted. Released beta apps still call these routes, so each keeps its
path, parameters and response model: reads answer ``enabled: false`` (the answer
the app treats as "keep the per-conversation UI") and by-id or write routes
answer 404. No route reads or writes episode state.

Every beta-channel call still refreshes the beta client marker
(``utils/conversations/beta_client_marker.py``), which v3 beta-stage admission
and the speaker evidence cohort read.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional, cast

from models.recording_speakers import (
    RecordingSpeakerRequest,
    RecordingSpeakerResponse,
    RecordingSpeakerConflict,
    RecordingSpeakerLimit,
)

from fastapi import BackgroundTasks, APIRouter, Depends, Header, HTTPException, Query, Request

from config.app_channel import APP_CHANNEL_HEADER, app_channel
from config.home_feed import home_feed_enabled
from database import home_feed as compact_home
from models.home_feed import HomeFeedResponse, HomeFeedPreparationResponse
from models.episode import (
    EpisodeListResponse,
    Episode,
    EpisodeLiveResponse,
    EpisodeLookupResponse,
    EpisodeWrapUpRequest,
)
from utils.conversations import beta_client_marker, history_gate
from utils.other import endpoints as auth

from config.conversations_v3 import conversations_v3_enabled, episode_build_bucket

from utils.conversations.v3 import metrics as v3_metrics


def _v3_request_admission(
    uid: str = Depends(auth.get_current_user_uid),
    channel: Optional[str] = Header(None, alias=APP_CHANNEL_HEADER),
) -> bool:
    if app_channel(channel) == 'beta':
        beta_client_marker.note_client_seen(uid)
    return conversations_v3_enabled(uid)


def _record_episode_request(
    request: Request,
    uid: str = Depends(auth.get_current_user_uid),
    channel: Optional[str] = Header(None, alias=APP_CHANNEL_HEADER),
    v3_enabled: bool = Depends(_v3_request_admission),
):
    if not request.url.path.startswith('/v1/episodes'):
        return
    label = app_channel(channel)
    version = episode_build_bucket(request.headers.get('X-App-Build', '').strip())
    endpoint = getattr(request.scope.get('route'), 'path', 'unknown')
    v3_metrics.EPISODE_CALLS.labels(
        endpoint,
        label,
        version,
        str(v3_enabled).lower(),
    ).inc()


router = APIRouter(tags=['episodes'], dependencies=[Depends(_record_episode_request)])


def _not_available() -> HTTPException:
    return HTTPException(status_code=404, detail='Episodes are not available')


@router.get('/v1/episodes', response_model=EpisodeListResponse)
def list_episodes(
    start: datetime = Query(..., alias='from'),
    end: datetime = Query(..., alias='to'),
    limit: int = Query(50, ge=1, le=100),
    cursor: Optional[str] = Query(None, max_length=200, pattern=r'^[A-Za-z0-9_-]+$'),
    uid: str = Depends(auth.get_current_user_uid),
    channel: Optional[str] = Header(None, alias=APP_CHANNEL_HEADER),
    v3_enabled: bool = Depends(_v3_request_admission),
):
    return {'enabled': False}


@router.get('/v1/episodes/live', response_model=EpisodeLiveResponse, response_model_exclude_unset=True)
def get_live_episode(
    uid: str = Depends(auth.get_current_user_uid),
    channel: Optional[str] = Header(None, alias=APP_CHANNEL_HEADER),
    v3_enabled: bool = Depends(_v3_request_admission),
):
    return {'enabled': False, 'episode': None}


@router.get('/v1/episodes/by-conversation/{conversation_id}', response_model=EpisodeLookupResponse)
def get_episode_for_conversation(
    conversation_id: str,
    uid: str = Depends(auth.get_current_user_uid),
    channel: Optional[str] = Header(None, alias=APP_CHANNEL_HEADER),
    v3_enabled: bool = Depends(_v3_request_admission),
):
    return {'enabled': False, 'episode': None}


@router.get('/v1/episodes/{episode_id}', response_model=Episode)
def get_episode(
    episode_id: str,
    uid: str = Depends(auth.get_current_user_uid),
    channel: Optional[str] = Header(None, alias=APP_CHANNEL_HEADER),
    v3_enabled: bool = Depends(_v3_request_admission),
):
    raise _not_available()


@router.post('/v1/episodes/{episode_id}/wrap-up', response_model=Episode)
def wrap_up_episode(
    episode_id: str,
    body: Optional[EpisodeWrapUpRequest] = None,
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, 'episodes:write')),
    channel: Optional[str] = Header(None, alias=APP_CHANNEL_HEADER),
    v3_enabled: bool = Depends(_v3_request_admission),
):
    raise _not_available()


@router.post('/v1/episodes/{episode_id}/items/{item_id}/dismiss', response_model=Episode)
def dismiss_episode_item(
    episode_id: str,
    item_id: str,
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, 'episodes:write')),
    channel: Optional[str] = Header(None, alias=APP_CHANNEL_HEADER),
    v3_enabled: bool = Depends(_v3_request_admission),
):
    raise _not_available()


@router.patch(
    '/v1/episodes/{episode_id}/assign-speaker',
    response_model=RecordingSpeakerResponse,
    responses={
        409: {'model': RecordingSpeakerConflict, 'description': 'Recording rename disabled or speaker selection stale'},
        413: {'model': RecordingSpeakerLimit, 'description': 'Recording exceeds the member or segment limit'},
    },
)
def assign_episode_speaker(
    episode_id: str,
    body: RecordingSpeakerRequest,
    background_tasks: BackgroundTasks,
    uid: str = Depends(auth.get_current_user_uid),
    channel: Optional[str] = Header(None, alias=APP_CHANNEL_HEADER),
    v3_enabled: bool = Depends(_v3_request_admission),
):
    raise _not_available()


@router.get('/v1/home/feed', response_model=HomeFeedResponse, tags=['home'])
def get_home_feed(
    limit: int = Query(50, ge=1, le=100),
    cursor: Optional[str] = Query(None, max_length=4096),
    uid: str = Depends(auth.get_current_user_uid),
    channel: Optional[str] = Header(None, alias=APP_CHANNEL_HEADER),
    v3_enabled: bool = Depends(_v3_request_admission),
):
    if not home_feed_enabled():
        raise HTTPException(status_code=404, detail='Home feed is unavailable')
    try:
        # Episodes are retired (SCA-5535): Home is a conversation-only feed.
        page = compact_home.feed(uid, limit=limit, cursor=cursor)
        return {**page, 'items': history_gate.home_cards(uid, cast(list[dict[str, Any]], page['items']))}
    except compact_home.AccountUnavailable as error:
        compact_home.FEED_OUTCOME.labels(outcome='denied').inc()
        raise HTTPException(status_code=403, detail='Home feed account unavailable') from error
    except compact_home.PreparationRequired as error:
        compact_home.FEED_OUTCOME.labels(outcome='preparation_required').inc()
        raise HTTPException(status_code=409, detail='home_feed_preparation_required') from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail='Invalid Home feed cursor') from error


@router.post('/v1/home/feed/prepare', response_model=HomeFeedPreparationResponse, tags=['home'])
def prepare_home_feed(
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, 'home:prepare')),
):
    if not home_feed_enabled():
        raise HTTPException(status_code=404, detail='Home feed is unavailable')
    try:
        return compact_home.prepare(uid)
    except compact_home.AccountUnavailable as error:
        raise HTTPException(status_code=403, detail='Home feed account unavailable') from error
    except compact_home.PreparationTooLarge as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except compact_home.PreparationRequired as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
