"""Mobile read-aloud TTS route, served by Gemini.

Provides the mobile TTS contract so mobile clients can play
Omi's spoken responses in background / lock-screen scenarios without shipping
provider credentials to the client.

Rate limits per user (Redis-backed sliding-window + daily counter):
  - 50 requests per rolling 60 seconds → 429
  - 10,000 characters per UTC day → 429
  - 5,000 characters per single request (hard cap, 400)
"""

from utils.generated_compute import require_generated_compute, generated_compute_configured

import logging
from typing import Any, Callable, cast

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from config.assistant_voices import ASSISTANT_VOICES, DEFAULT_ASSISTANT_VOICE
from database import redis_db, voice_preferences
from models.tts import (
    AssistantVoicePreference,
    AssistantVoicePreferenceUpdate,
    TtsSynthesizeRequest,
    TtsVoice,
    TtsVoiceCatalog,
)
from utils.other import endpoints as auth
from utils.executors import db_executor, run_blocking, critical_executor
from utils.tts import (
    TtsConfigurationError,
    TtsResponseError,
    TtsUnavailableError,
    TtsUpstreamError,
    open_gemini_mp3_stream,
)

logger = logging.getLogger(__name__)

router = APIRouter()

# `utils.other.endpoints.with_rate_limit` has an untyped `auth_dependency`
# parameter; route access through a cast so this strict-checked file sees a
# concrete callable type instead of `Unknown`.
_auth_module = cast(Any, auth)

_TTS_BURST_PER_MINUTE = 50
_TTS_DAILY_CHAR_LIMIT = 10_000
_TTS_BURST_WINDOW_SECS = 60
_TTS_REQUEST_CHAR_LIMIT = 5_000


@router.get('/v1/tts/voices', tags=['tts'], response_model=TtsVoiceCatalog)
def list_tts_voices(uid: str = Depends(auth.get_current_user_uid)) -> TtsVoiceCatalog:
    return TtsVoiceCatalog(
        voices=[TtsVoice(id=voice_id, name=voice_id) for voice_id in ASSISTANT_VOICES],
        default_voice_id=DEFAULT_ASSISTANT_VOICE,
    )


@router.get('/v1/users/voice', tags=['tts'], response_model=AssistantVoicePreference)
def get_user_voice(uid: str = Depends(auth.get_current_user_uid)) -> AssistantVoicePreference:
    return AssistantVoicePreference(voice_id=voice_preferences.get_assistant_voice(uid))


@router.patch('/v1/users/voice', tags=['tts'], response_model=AssistantVoicePreference)
def update_user_voice(
    req: AssistantVoicePreferenceUpdate, uid: str = Depends(auth.get_current_user_uid)
) -> AssistantVoicePreference:
    return AssistantVoicePreference(voice_id=voice_preferences.set_assistant_voice(uid, req.voice_id))


def _is_valid_voice_id(voice_id: str) -> bool:
    """Alphanumeric only, 1-128 chars. Released clients send an opaque provider voice id."""
    return 1 <= len(voice_id) <= 128 and voice_id.isalnum()


@router.post(
    '/v2/tts/synthesize',
    tags=['tts'],
    response_class=StreamingResponse,
    responses={
        200: {
            "description": "MP3 audio stream.",
            "content": {"audio/mpeg": {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
async def tts_synthesize(
    req: TtsSynthesizeRequest,
    uid: str = Depends(
        cast(
            Callable[..., str],
            _auth_module.with_rate_limit(auth.get_current_user_uid, "tts:synthesize", fail_closed=True),
        )
    ),
):
    """Synthesize MP3 speech through Gemini."""
    if generated_compute_configured():
        await run_blocking(db_executor, require_generated_compute, uid, 'desktop_tts', allow_byok=False)
    if 'voice_id' in req.model_fields_set:
        voice_id = req.voice_id
    else:
        voice_id = await run_blocking(db_executor, voice_preferences.get_assistant_voice, uid)
    if not _is_valid_voice_id(voice_id):
        raise HTTPException(status_code=400, detail="invalid voice_id")

    text = req.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="text must not be empty")

    char_count = len(text)
    if char_count > _TTS_REQUEST_CHAR_LIMIT:
        raise HTTPException(
            status_code=400,
            detail=f"text exceeds maximum length of {_TTS_REQUEST_CHAR_LIMIT} characters",
        )

    status, retry_after = await run_blocking(
        critical_executor,
        redis_db.check_tts_rate_limit_for_user,
        uid,
        char_count=char_count,
        burst_limit=_TTS_BURST_PER_MINUTE,
        burst_window_secs=_TTS_BURST_WINDOW_SECS,
        daily_char_limit=_TTS_DAILY_CHAR_LIMIT,
    )
    if status == -1:
        raise HTTPException(status_code=503, detail="TTS rate limiting is unavailable")
    if status == 1:
        logger.warning(f"tts_synthesize: burst rate limit exceeded uid={uid}")
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded: too many TTS requests. Try again in 60 seconds.",
            headers={"Retry-After": str(retry_after or _TTS_BURST_WINDOW_SECS)},
        )
    if status == 2:
        logger.warning(f"tts_synthesize: daily character limit exceeded uid={uid}")
        raise HTTPException(
            status_code=429,
            detail="Daily TTS character limit exceeded. Resets at midnight in your time zone.",
            headers={"Retry-After": str(retry_after or 3600)},
        )

    try:
        audio_stream = await open_gemini_mp3_stream(
            text=text,
            voice_id=voice_id,
            client='mobile',
        )
    except TtsConfigurationError as exc:
        raise HTTPException(status_code=503, detail="TTS service not configured") from exc
    except TtsUpstreamError as exc:
        raise HTTPException(status_code=exc.status_code, detail="TTS upstream error") from exc
    except (TtsUnavailableError, TtsResponseError) as exc:
        raise HTTPException(status_code=502, detail="TTS upstream unavailable") from exc
    return StreamingResponse(audio_stream, media_type="audio/mpeg")
