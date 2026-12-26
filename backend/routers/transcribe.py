"""Public WebSocket routes for the listen transcription pipeline.

The long-lived implementation lives in :mod:`routers.listen`.  This module is
deliberately kept as the stable route and monkeypatch facade for app and test
callers that have historically imported ``routers.transcribe._stream_handler``.
"""

from __future__ import annotations

import asyncio
import logging

from config.rollout_cohorts import warm_rollout_cohorts
from typing import Any, Dict, Optional, cast

from fastapi import APIRouter, Depends, WebSocketException
from fastapi.websockets import WebSocket, WebSocketDisconnect
from firebase_admin.auth import InvalidIdTokenError

from models.geolocation import Geolocation, geolocation_from_private_header
from starlette.responses import Response
from routers.listen.edge import admits_audio, trusted_peer
from routers.listen.contracts import CustomSttMode, ListenRequest
from routers.listen.live_words import run_live_words
from routers.listen.runtime import run_listen_session
from utils.client_device import (
    ClientDeviceContext,
    resolve_client_device_from_websocket_auth_message,
)
from utils.other import endpoints as auth
from utils.executors import db_executor, run_blocking
from utils.ws_drain import listen_read_out

logger = logging.getLogger(__name__)

router = APIRouter()
_ACCOUNT_DELETION_RECHECK_SECONDS = 30
_READ_OUT_SECONDS = 5


async def _wait_for_account_deletion_recheck() -> None:
    await asyncio.sleep(_ACCOUNT_DELETION_RECHECK_SECONDS)


async def _close_after_check(request: ListenRequest, code: int, reason: str | None) -> None:
    read_out = listen_read_out(request.websocket)
    try:
        if code == 1013 and read_out is not None:
            await read_out.close(reason or '')
        else:
            await request.websocket.close(code=code, reason=reason)
    except Exception:
        pass


async def _watch_account_deletion(request: ListenRequest) -> None:
    """Close an accepted listen socket when its durable owner fence changes."""
    while True:
        await _wait_for_account_deletion_recheck()
        try:
            await run_blocking(db_executor, auth.enforce_account_deletion_ws_access, request.uid)
        except WebSocketException as error:
            if error.code != 1013:  # 1013: the check is unavailable, which is no refusal.
                request.owner_access_refused.set()
            else:
                request.owner_check_unavailable.set()
            request.owner_persistence_blocked.set()
            await _close_after_check(request, error.code, error.reason)
            return
        except Exception:
            request.owner_check_unavailable.set()
            request.owner_persistence_blocked.set()
            logger.error('listen deletion fence unavailable uid=%s', request.uid, exc_info=True)
            await _close_after_check(request, 1013, 'Account deletion state unavailable; retry later')
            return


async def _run_listen_session_with_deletion_fence(request: ListenRequest) -> None:
    await warm_rollout_cohorts(request.uid)
    session = asyncio.create_task(run_listen_session(request), name=f'listen:{request.uid}:session')
    deletion_watcher = asyncio.create_task(
        _watch_account_deletion(request),
        name=f'listen:{request.uid}:deletion-fence',
    )
    done, pending = await asyncio.wait((session, deletion_watcher), return_when=asyncio.FIRST_COMPLETED)
    read_out = listen_read_out(request.websocket)
    if session in pending and read_out is not None and read_out.started:
        # The account was not refused: store what the phone had sent, then end like an ordinary hang-up.
        if await read_out.wait(session, timeout=_READ_OUT_SECONDS):
            await asyncio.gather(session, return_exceptions=True)
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
    if deletion_watcher in done:
        await asyncio.gather(deletion_watcher, return_exceptions=True)
    if session in done:
        await session


async def _stream_handler(
    websocket: WebSocket,
    uid: str,
    language: str = 'en',
    sample_rate: int = 8000,
    codec: str = 'pcm8',
    channels: int = 1,
    include_speech_profile: bool = True,
    stt_service: Optional[str] = None,
    conversation_timeout: int = 120,
    source: Optional[str] = None,
    custom_stt_mode: CustomSttMode = CustomSttMode.disabled,
    onboarding_mode: bool = False,
    speaker_auto_assign_enabled: bool = False,
    create_speakers: bool = True,
    vad_gate_override: Optional[str] = None,
    call_id: Optional[str] = None,
    client_conversation_id: Optional[str] = None,
    client_device_context: Optional[ClientDeviceContext] = None,
    *,
    conversation_role: str = 'ambient',
    geolocation: Optional[Geolocation] = None,
    speech_profile_redo: bool = False,
    screen_evidence_pass: bool = False,
    local_preview: bool = False,
    listen_edge: bool = False,
) -> None:
    """Compatibility facade for the accepted-socket listen session."""
    await _run_listen_session_with_deletion_fence(
        ListenRequest(
            websocket=websocket,
            uid=uid,
            language=language,
            sample_rate=sample_rate,
            codec=codec,
            channels=channels,
            include_speech_profile=include_speech_profile,
            stt_service=stt_service,
            conversation_timeout=conversation_timeout,
            source=source,
            custom_stt_mode=custom_stt_mode,
            onboarding_mode=onboarding_mode,
            speaker_auto_assign_enabled=speaker_auto_assign_enabled,
            create_speakers=create_speakers,
            vad_gate_override=vad_gate_override,
            call_id=call_id,
            client_conversation_id=client_conversation_id,
            conversation_role='meeting' if conversation_role == 'meeting' else 'ambient',
            client_device_context=client_device_context,
            geolocation=geolocation,
            speech_profile_redo=speech_profile_redo,
            screen_evidence_pass=screen_evidence_pass and conversation_role == 'meeting',
            local_preview=local_preview,
            listen_edge=listen_edge,
        )
    )


async def _listen(
    websocket: WebSocket,
    uid: str,
    language: str = 'en',
    sample_rate: int = 8000,
    codec: str = 'pcm8',
    channels: int = 1,
    include_speech_profile: bool = True,
    stt_service: Optional[str] = None,
    conversation_timeout: int = 120,
    source: Optional[str] = None,
    custom_stt_mode: CustomSttMode = CustomSttMode.disabled,
    onboarding_mode: bool = False,
    speaker_auto_assign_enabled: bool = False,
    create_speakers: bool = True,
    vad_gate_override: Optional[str] = None,
    call_id: Optional[str] = None,
    client_conversation_id: Optional[str] = None,
    conversation_role: str = 'ambient',
    geolocation: Optional[Geolocation] = None,
    speech_profile_redo: bool = False,
    screen_evidence_pass: bool = False,
    local_preview: bool = False,
    listen_edge: bool = False,
) -> None:
    try:
        await websocket.accept()
    except RuntimeError as error:
        logger.error('listen accept failed uid=%s error_type=%s', uid, type(error).__name__)
        return
    await _stream_handler(
        websocket,
        uid,
        language,
        sample_rate,
        codec,
        channels,
        include_speech_profile,
        stt_service,
        conversation_timeout=conversation_timeout,
        source=source,
        custom_stt_mode=custom_stt_mode,
        onboarding_mode=onboarding_mode,
        speaker_auto_assign_enabled=speaker_auto_assign_enabled,
        create_speakers=create_speakers,
        vad_gate_override=vad_gate_override,
        call_id=call_id,
        client_conversation_id=client_conversation_id,
        conversation_role=conversation_role,
        geolocation=geolocation,
        speech_profile_redo=speech_profile_redo,
        screen_evidence_pass=screen_evidence_pass,
        local_preview=local_preview,
        listen_edge=listen_edge,
    )


@router.websocket('/v4/listen')
async def listen_handler(
    websocket: WebSocket,
    uid: str = Depends(auth.get_current_user_uid_ws_listen),
    language: str = 'en',
    sample_rate: int = 8000,
    codec: str = 'pcm8',
    channels: int = 1,
    include_speech_profile: bool = True,
    stt_service: Optional[str] = None,
    conversation_timeout: int = 120,
    source: Optional[str] = None,
    custom_stt: str = 'disabled',
    onboarding: str = 'disabled',
    speaker_auto_assign: str = 'disabled',
    create_speakers: bool = True,
    vad_gate: str = '',
    call_id: Optional[str] = None,
    client_conversation_id: Optional[str] = None,
    conversation_role: str = 'ambient',
    speech_profile_redo: str = 'disabled',
    screen_evidence: str = 'disabled',
    local_preview: str = 'disabled',
) -> None:
    listen_edge = 'x-omi-edge' in websocket.headers
    if listen_edge and (not trusted_peer(websocket) or not admits_audio(codec, sample_rate, channels, custom_stt)):
        if 'websocket.http.response' in websocket.scope.get('extensions', {}):
            await websocket.send_denial_response(Response(status_code=403, headers={'X-Omi-Edge-Refused': 'lep1'}))
        else:
            await websocket.close(code=1008)
        return
    geolocation = geolocation_from_private_header(websocket.headers.get('x-omi-conversation-geolocation'))
    await _listen(
        websocket,
        uid,
        language,
        sample_rate,
        codec,
        channels,
        include_speech_profile,
        stt_service,
        conversation_timeout=conversation_timeout,
        source=source,
        custom_stt_mode=CustomSttMode.enabled if custom_stt == 'enabled' else CustomSttMode.disabled,
        onboarding_mode=onboarding == 'enabled',
        speaker_auto_assign_enabled=speaker_auto_assign == 'enabled',
        create_speakers=create_speakers,
        vad_gate_override=vad_gate if vad_gate in ('enabled', 'disabled') else None,
        call_id=call_id,
        client_conversation_id=client_conversation_id,
        conversation_role=conversation_role,
        geolocation=geolocation,
        speech_profile_redo=speech_profile_redo == 'enabled',
        # The desktop runs a pre-notes screen-evidence pass for this meeting; the
        # finalizer may wait for it (utils/conversations/meeting_evidence_admission.py).
        screen_evidence_pass=screen_evidence == 'enabled',
        # The client renders its own on-device live transcript preview, so it
        # tolerates a session with no cloud streaming STT (CLOUD_LIVE_STT_MODE).
        local_preview=local_preview == 'enabled',
        listen_edge=listen_edge,
    )


@router.websocket('/v4/live-words')
async def live_words_handler(
    websocket: WebSocket,
    uid: str = Depends(auth.get_current_user_uid_ws_listen),
    language: str = 'multi',
    sample_rate: int = 16000,
    codec: str = 'opus',
) -> None:
    """Reliability experiment ``vendor_recognizer_on_opened_app``: display-only words, nothing stored."""
    await run_live_words(websocket, uid, language=language, sample_rate=sample_rate, codec=codec)


@router.websocket('/v4/web/listen')
async def web_listen_handler(
    websocket: WebSocket,
    language: str = 'en',
    sample_rate: int = 8000,
    codec: str = 'pcm8',
    channels: int = 1,
    include_speech_profile: bool = True,
    conversation_timeout: int = 120,
    source: Optional[str] = None,
    custom_stt: str = 'disabled',
    onboarding: str = 'disabled',
    call_id: Optional[str] = None,
    client_conversation_id: Optional[str] = None,
) -> None:
    try:
        await websocket.accept()
    except RuntimeError as error:
        logger.error('web listen accept failed error_type=%s', type(error).__name__)
        return
    try:
        first_message = await asyncio.wait_for(websocket.receive(), timeout=5.0)
    except asyncio.TimeoutError:
        await websocket.close(code=1008, reason='Auth timeout')
        return
    except WebSocketDisconnect:
        return
    try:
        uid = await auth.get_current_user_uid_from_ws_message(
            cast(Dict[str, Any], first_message),
            websocket=websocket,
        )
    except ValueError as error:
        await websocket.close(code=1008, reason=str(error))
        return
    except InvalidIdTokenError:
        await websocket.send_json({'type': 'auth_response', 'success': False})
        await websocket.close(code=1008, reason='Invalid token')
        return
    except WebSocketException as error:
        # Clients read a failed auth_response as a final sign-in refusal and drop held audio.
        # A retryable outage (1013) is only closed, so they reconnect and send it.
        if error.code != 1013:
            await websocket.send_json({'type': 'auth_response', 'success': False})
        await websocket.close(code=error.code, reason=error.reason)
        return
    except Exception as error:
        logger.error('web listen auth failed error_type=%s', type(error).__name__)
        await websocket.send_json({'type': 'auth_response', 'success': False})
        await websocket.close(code=1008, reason='Auth error')
        return
    context = resolve_client_device_from_websocket_auth_message(first_message)
    geolocation = geolocation_from_private_header(websocket.headers.get('x-omi-conversation-geolocation'))
    await websocket.send_json({'type': 'auth_response', 'success': True})
    await _stream_handler(
        websocket,
        uid,
        language,
        sample_rate,
        codec,
        channels,
        include_speech_profile,
        None,
        conversation_timeout=conversation_timeout,
        source=source,
        custom_stt_mode=CustomSttMode.enabled if custom_stt == 'enabled' else CustomSttMode.disabled,
        onboarding_mode=onboarding == 'enabled',
        call_id=call_id,
        client_conversation_id=client_conversation_id,
        client_device_context=context,
        geolocation=geolocation,
    )
