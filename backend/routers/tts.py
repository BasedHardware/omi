"""Mobile read-aloud TTS route with Gemini and legacy ElevenLabs providers.

Provides the mobile TTS contract so mobile clients can play
Omi's spoken responses in background / lock-screen scenarios without shipping
provider credentials to the client.

Rate limits per user (Redis-backed sliding-window + daily counter):
  - 50 requests per rolling 60 seconds → 429
  - 10,000 characters per UTC day → 429
  - 5,000 characters per single request (hard cap, 400)
"""

from utils.generated_compute import require_generated_compute, generated_compute_configured

import asyncio
import logging
import os
from typing import Any, Callable, Dict, cast

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from config.assistant_voices import ASSISTANT_VOICES, DEFAULT_ASSISTANT_VOICE
from database import redis_db, voice_preferences
from models.tts import (
    DEFAULT_MODEL_ID,
    DEFAULT_VOICE_ID,
    AssistantVoicePreference,
    AssistantVoicePreferenceUpdate,
    TtsSynthesizeRequest,
    TtsVoice,
    TtsVoiceCatalog,
)
from utils.http_client import get_tts_client, get_tts_semaphore
from utils.log_sanitizer import sanitize
from utils.other import endpoints as auth
from utils.executors import db_executor, run_blocking, critical_executor
from utils.tts import (
    TtsConfigurationError,
    TtsRequestLog,
    TtsResponseError,
    TtsUnavailableError,
    TtsUpstreamError,
    get_tts_provider,
    open_gemini_mp3_stream,
    open_gemini_pcm16_stream,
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

_ELEVENLABS_URL = "https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"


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
    """Alphanumeric only, 1-128 chars. Prevents path traversal against the
    ElevenLabs URL template (e.g. `../../history` retargeting `xi-api-key`).
    """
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
    """Synthesize MP3 speech through Gemini, with a legacy rollback path."""
    return await _synthesize(req, uid, pcm16=False)


@router.post(
    '/v2/tts/synthesize/pcm',
    tags=['tts'],
    response_class=StreamingResponse,
    responses={
        200: {
            "description": "Signed little-endian mono PCM at 16 kHz.",
            "content": {"audio/pcm": {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
async def tts_synthesize_pcm(
    req: TtsSynthesizeRequest,
    uid: str = Depends(
        cast(Callable[..., str], _auth_module.with_rate_limit(auth.get_current_user_uid, "tts:synthesize"))
    ),
):
    """Synthesize raw PCM for the DevKit speaker."""
    return await _synthesize(req, uid, pcm16=True)


async def _synthesize(req: TtsSynthesizeRequest, uid: str, *, pcm16: bool) -> StreamingResponse:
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
        provider = get_tts_provider()
    except TtsConfigurationError as exc:
        raise HTTPException(status_code=503, detail="TTS service not configured") from exc

    if provider == 'gemini':
        open_audio = open_gemini_pcm16_stream if pcm16 else open_gemini_mp3_stream
        try:
            audio_stream = await open_audio(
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
        return StreamingResponse(audio_stream, media_type="audio/pcm" if pcm16 else "audio/mpeg")

    if pcm16:
        raise HTTPException(status_code=503, detail="Wearable PCM is not available from the legacy TTS provider")

    api_key = os.getenv('ELEVENLABS_API_KEY')
    # model_id is client-controlled for released-client compatibility. Keep it
    # out of logs unless it is the known shipped default.
    model_label = DEFAULT_MODEL_ID if req.model_id == DEFAULT_MODEL_ID else 'client-selected'
    metrics = TtsRequestLog(provider='elevenlabs', model=model_label, chars=char_count)
    if not api_key:
        metrics.finish('not_configured')
        logger.error("tts_synthesize: ELEVENLABS_API_KEY not configured")
        raise HTTPException(status_code=503, detail="TTS service not configured")

    body: Dict[str, Any] = {
        "text": text,
        "model_id": req.model_id,
        "output_format": req.output_format,
    }
    if req.voice_settings is not None:
        body["voice_settings"] = req.voice_settings.model_dump(exclude_none=True)

    url = _ELEVENLABS_URL.format(voice_id=DEFAULT_VOICE_ID)
    headers = {
        "Content-Type": "application/json",
        "Accept": "audio/mpeg",
        "xi-api-key": api_key,
    }

    client = get_tts_client()
    semaphore = get_tts_semaphore()

    # Acquire the semaphore and open the upstream request OUTSIDE the generator
    # so we can raise a proper HTTPException before StreamingResponse starts
    # writing headers. The generator releases both on exit.
    try:
        await semaphore.acquire()
        try:
            upstream_cm = client.stream("POST", url, json=body, headers=headers, timeout=60.0)
            resp = await upstream_cm.__aenter__()
        except httpx.HTTPError as e:
            semaphore.release()
            metrics.finish('transport_error')
            logger.error(f"tts_synthesize: upstream request failed uid={uid}: {sanitize(str(e))}")
            raise HTTPException(status_code=502, detail="TTS upstream unavailable")

        if resp.status_code >= 400:
            err_body = await resp.aread()
            err_text = err_body.decode('utf-8', errors='replace')[:200]
            await upstream_cm.__aexit__(None, None, None)
            semaphore.release()
            metrics.finish(f'upstream_{resp.status_code}')
            logger.warning(
                f"tts_synthesize: ElevenLabs returned {resp.status_code} uid={uid}: " f"{sanitize(err_text)}"
            )
            raise HTTPException(status_code=resp.status_code, detail="TTS upstream error")
    except HTTPException:
        raise
    except Exception as e:
        # Defensive: never leak the semaphore on an unexpected failure above.
        try:
            semaphore.release()
        except Exception:
            pass
        metrics.finish('pre_stream_error')
        logger.error(f"tts_synthesize: pre-stream failure uid={uid}: {sanitize(str(e))}")
        raise HTTPException(status_code=502, detail="TTS upstream unavailable")

    async def legacy_audio_stream():
        outcome = 'success'
        try:
            async for chunk in resp.aiter_bytes():
                metrics.mark_first_byte()
                yield chunk
        except (asyncio.CancelledError, GeneratorExit):
            outcome = 'cancelled'
            raise
        except Exception:
            outcome = 'stream_error'
            raise
        finally:
            try:
                await upstream_cm.__aexit__(None, None, None)
            except Exception:
                pass
            try:
                semaphore.release()
            except Exception:
                pass
            metrics.finish(outcome)

    return StreamingResponse(legacy_audio_stream(), media_type="audio/mpeg")
