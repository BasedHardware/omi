"""Velma batch transcription: the async client the provider stage awaits.

Velma batch has no job/poll/webhook mode (docs.modulate.ai: the transcript is the HTTP response),
so ``modulate_batch_async`` holds a socket for the transcription, never an executor thread. The
2xx body is parsed by ``utils.stt.pre_recorded.modulate_batch_words``, as the sync client does.
"""

import asyncio
from io import BytesIO
import logging
import os
import wave
from typing import Any, Dict, List, Optional, Sequence, Tuple, cast

import httpx

from config.prerecorded_stt import PrerecordedSTTService, require_provider_environment
from config.prerecorded_vendor import vendor_fail_fast_enabled
from config.stt_provider_policy import modulate_language_hint
from utils.observability.fallback import record_fallback
from utils.observability.reasons import FallbackReason
from utils.stt import server_text_send
from utils.stt.connect_timing import ConnectTimer
from utils.stt.modulate_terms import modulate_config
from utils.stt.stream_close import MODULATE_BUDGET_MARKERS
from utils.stt.vendor_guard import (
    ENDPOINT_STT,
    breaker_allows,
    breaker_budget_exhausted,
    record_breaker_other_failure,
    record_breaker_quota_error,
    record_breaker_success,
    record_vendor_burn,
    release_breaker_trial,
)

logger = logging.getLogger(__name__)

MODULATE_TIMEOUT = httpx.Timeout(connect=10.0, read=300.0, write=30.0, pool=10.0)
# Modulate Velma-2 batch rejects uploads over 100 MB with HTTP 429 ("The uploaded file is too large").
MODULATE_BATCH_MAX_BYTES = 100_000_000
MODULATE_PAYLOAD_TOO_LARGE_MARKERS = (
    'file is too large',
    'payload too large',
)


def wav_duration_seconds(audio_bytes: bytes) -> float:
    """Header duration for WAV or recovery FLAC; unparseable audio is 0 seconds."""
    try:
        if audio_bytes.startswith(b'fLaC'):
            import soundfile as sf

            return sf.info(BytesIO(audio_bytes)).duration
        with wave.open(BytesIO(audio_bytes)) as source:
            rate = source.getframerate()
            return source.getnframes() / rate if rate > 0 else 0.0
    except Exception:
        return 0.0


def log_prerecorded_error(log: logging.Logger, error: BaseException, attempt: int) -> None:
    """Log Modulate prerecorded failure with closed exception type and HTTP status (never body/key)."""
    http_status = getattr(error.response, 'status_code', None) if isinstance(error, httpx.HTTPStatusError) else None
    log.error(
        'Modulate prerecorded error exception_type=%s http_status=%s attempt=%s',
        type(error).__name__,
        http_status,
        attempt,
    )


def modulate_budget_refusal(status_code: int, body: str) -> bool:
    """True when Velma's batch answer is account-budget, not a transient error.

    402 is credits regardless of wording; 429 is budget only when the body
    carries a budget marker such as "insufficient credits" — the answer
    Velma-2 gives when the account is out of credits (2026-10-22 outage: sync
    jobs recorded it as a retryable upstream_error under provider=unknown).
    The body is matched, never logged or labeled.
    """

    if status_code == 402:
        return True
    return status_code == 429 and any(marker in (body or '').lower() for marker in MODULATE_BUDGET_MARKERS)


def modulate_payload_too_large(status_code: int, body: str) -> bool:
    """True when Velma's batch answer rejects an oversize upload.

    Velma-2 batch rejects files over 100 MB with HTTP 429 and body
    "The uploaded file is too large" (confirmed by Modulate support, 2026-12-02)
    as well as standard 413 responses. Deterministic and non-retryable; the
    body is matched, never logged or labeled.
    """

    if status_code == 413:
        return True
    return status_code == 429 and any(marker in (body or '').lower() for marker in MODULATE_PAYLOAD_TOO_LARGE_MARKERS)


MODULATE_BATCH_URL = 'https://modulate-developer-apis.com/api/velma-2-stt-batch'
MODULATE_BATCH_ERROR_KINDS = frozenset(
    {
        'admission_refused',
        'error',
        'breaker_open',
        'credit_refusal',
        'rate_limited',
        'payload_too_large',
        'error_5xx',
        'timeout',
        'invalid_response',
    }
)


class ModulateBatchError(RuntimeError):
    """Fixed message; ``kind`` is closed and ``posted`` says the POST left this process.

    Bodies, audio and keys never reach either field (the provider stage types attempts from them).
    """

    def __init__(self, kind: str = 'error', *, posted: bool = False, status_code: Optional[int] = None):
        self.kind = kind if kind in MODULATE_BATCH_ERROR_KINDS else 'error'
        self.posted = posted
        self.status_code = status_code if type(status_code) is int and 100 <= status_code <= 599 else None
        super().__init__('modulate_batch_failed')


async def modulate_batch_async(
    audio_bytes: bytes,
    *,
    language: Optional[str] = None,
    language_hint: Optional[str] = None,
    diarize: bool = True,
    client: Any = None,
    mark_fallback: bool = False,
    filename: str = 'audio.wav',
    content_type: str = 'audio/wav',
    custom_terms: Optional[Sequence[str]] = None,
) -> Tuple[List[Dict[str, Any]], str]:
    """One Velma batch POST awaited on the event loop: no executor thread held, no client retry.

    Velma batch has no job/poll/webhook mode (docs.modulate.ai: the transcript is the HTTP
    response), so a call necessarily stays open for the transcription; awaiting it costs a socket,
    not a thread, and instance time is shared by every concurrent call on the instance. Breaker
    and burn accounting match ``modulate_prerecorded_from_bytes`` with ``attempts=2`` exactly.
    """
    from utils.http_client import get_batch_vendor_client
    from utils.stt.pre_recorded import modulate_batch_words

    try:
        await server_text_send.require_async('modulate')
    except server_text_send.ServerTextOff:
        raise ModulateBatchError('admission_refused') from None
    require_provider_environment(PrerecordedSTTService.MODULATE)
    if len(audio_bytes) > MODULATE_BATCH_MAX_BYTES:
        raise ModulateBatchError('payload_too_large', posted=False)
    api_key = os.environ['MODULATE_API_KEY']
    fail_fast = vendor_fail_fast_enabled()
    if fail_fast and not breaker_allows(ENDPOINT_STT):
        raise ModulateBatchError('credit_refusal' if breaker_budget_exhausted(ENDPOINT_STT) else 'breaker_open')
    client = get_batch_vendor_client() if client is None else client
    burn_seconds = wav_duration_seconds(audio_bytes)
    from utils.stt.allowance_watch import observe_async
    from utils.byok import get_byok_uid

    from utils.batch_pipeline.vendor_admission import AdmissionRefused, before_post_async, AudioDispatch

    try:
        await before_post_async('modulate', burn_seconds)
    except AdmissionRefused:
        raise ModulateBatchError('admission_refused') from None
    await observe_async(get_byok_uid(), 'prerecorded', 'modulate', burn_seconds)
    data = {'speaker_diarization': str(diarize).lower()}
    hint = modulate_language_hint(language_hint)
    if hint:
        data['language'] = hint
    config = modulate_config(custom_terms)
    if config:
        data['config'] = config
    guard = AudioDispatch()
    try:
        response = await client.post(
            MODULATE_BATCH_URL,
            headers={'X-API-Key': api_key},
            files={'upload_file': (filename, BytesIO(audio_bytes), content_type)},
            data=data,
            timeout=MODULATE_TIMEOUT,
            extensions={'trace': ConnectTimer('modulate').awaited},
            **guard.options(),
        )
    except Exception as error:
        if guard.refused(error):
            raise ModulateBatchError('admission_refused') from None
        record_vendor_burn(ENDPOINT_STT, 'error', burn_seconds)
        if fail_fast:
            record_breaker_other_failure(ENDPOINT_STT)
        kind = 'timeout' if isinstance(error, (httpx.TimeoutException, TimeoutError)) else 'error'
        raise ModulateBatchError(kind, posted=True) from None
    status = response.status_code
    if not 200 <= status < 300:
        record_vendor_burn(ENDPOINT_STT, 'error', burn_seconds)
        budget = modulate_budget_refusal(status, response.text)
        if budget:
            # Explicit budget refusal (402 or credit-marked 429): trips fleet-wide funds_refusal.
            logger.warning('event=modulate_batch_failure kind=credit_refusal http_status=%s', status)
            if fail_fast:
                record_breaker_quota_error(ENDPOINT_STT, budget=True)
            raise ModulateBatchError('credit_refusal', posted=True, status_code=status)
        if status in (401, 403):
            # Auth/WAF refusal (e.g. a single Cloud Run egress IP blocked by edge WAF): open only
            # this instance's process-local breaker so it fast-fails over without poisoning the
            # shared fleet-wide funds_refusal breaker (funds_open_count=3). A true fleet-wide
            # 401/403 still opens the shared breaker via error_open_rate / all_failed_open_count.
            logger.warning('event=modulate_batch_failure kind=error http_status=%s', status)
            if fail_fast:
                record_breaker_quota_error(ENDPOINT_STT, budget=False)
            raise ModulateBatchError('error', posted=True, status_code=status)
        if modulate_payload_too_large(status, response.text):
            # Deterministic payload-size rejection: not rate limiting and never trips the breaker;
            # release any acquired half-open trial so recovery probes are not wedged.
            logger.warning('event=modulate_batch_failure kind=payload_too_large http_status=%s', status)
            if fail_fast:
                release_breaker_trial(ENDPOINT_STT)
            raise ModulateBatchError('payload_too_large', posted=True, status_code=status)
        if fail_fast:
            record_breaker_other_failure(ENDPOINT_STT)
        if status == 429:
            logger.warning('event=modulate_batch_failure kind=rate_limited http_status=%s', status)
            raise ModulateBatchError('rate_limited', posted=True, status_code=status)
        kind = 'error_5xx' if status >= 500 else 'error'
        logger.warning('event=modulate_batch_failure kind=%s http_status=%s', kind, status)
        raise ModulateBatchError(kind, posted=True, status_code=status)
    if fail_fast:
        record_breaker_success(ENDPOINT_STT)
    record_vendor_burn(ENDPOINT_STT, 'ok', burn_seconds)
    try:
        body = response.json()
        words, detected = cast(Tuple[List[Dict[str, Any]], str], modulate_batch_words(body, True, language))
        if mark_fallback:
            # The shared parser keeps exactly the utterances with text, in order.
            spoken = [utt for utt in body['utterances'] if str(utt.get('text') or '').strip()]
            # ``detected`` falls back to the requested language; only this says what Velma reported.
            words = [{**word, 'language': utt.get('language')} for word, utt in zip(words, spoken, strict=True)]
            if any(not (type(utt.get('speaker')) is int and utt['speaker'] >= 1) for utt in spoken):
                # The shared parser defaults a missing speaker to SPEAKER_00; that is not diarization.
                words = [{**word, 'speaker_fallback': True} for word in words]
        return words, detected
    except Exception:
        raise ModulateBatchError('invalid_response', posted=True) from None


SINGLE_LANGUAGE_PREFS_TIMEOUT_SECONDS = 0.75


def single_language_hint_for_user(
    uid: str | None,
    language: str | None,
    *,
    component: str,
    timeout: float | None = SINGLE_LANGUAGE_PREFS_TIMEOUT_SECONDS,
) -> str | None:
    """Gate a Modulate batch language hint on the owner's cached single_language_mode preference.

    Velma-2 treats ``language`` as a hard instruction (dropping other languages in mixed audio), so
    hints require both a non-Parakeet hintable code and explicit ``single_language_mode=True``.
    Reads the existing 120s-TTL preference cache with a bounded timeout and fails open to auto-detect.
    """
    hint = modulate_language_hint(language)
    if not uid or hint is None:
        return None
    try:
        from database.users import get_user_transcription_preferences
        from utils.executors import db_executor

        if timeout is not None and timeout <= 0:
            raise TimeoutError()
        future = db_executor.submit(get_user_transcription_preferences, uid)
        try:
            prefs = future.result(timeout=timeout)
        except TimeoutError:
            future.cancel()
            raise
        return hint if prefs.get('single_language_mode') is True else None
    except TimeoutError:
        record_fallback(
            component=component,
            from_mode='language_hint',
            to_mode='auto_detect',
            reason=FallbackReason.TIMEOUT.value,
            outcome='degraded',
        )
        return None
    except Exception:
        record_fallback(
            component=component,
            from_mode='language_hint',
            to_mode='auto_detect',
            reason=FallbackReason.UNAVAILABLE.value,
            outcome='degraded',
        )
        return None


async def single_language_hint_for_user_async(uid: str | None, language: str | None, *, component: str) -> str | None:
    """Async variant of ``single_language_hint_for_user`` off the event loop with a bounded timeout."""
    hint = modulate_language_hint(language)
    if not uid or hint is None:
        return None
    try:
        from database.users import get_user_transcription_preferences
        from utils.executors import db_executor, run_blocking

        prefs = await asyncio.wait_for(
            run_blocking(db_executor, get_user_transcription_preferences, uid),
            timeout=SINGLE_LANGUAGE_PREFS_TIMEOUT_SECONDS,
        )
        return hint if prefs.get('single_language_mode') is True else None
    except asyncio.TimeoutError:
        record_fallback(
            component=component,
            from_mode='language_hint',
            to_mode='auto_detect',
            reason=FallbackReason.TIMEOUT.value,
            outcome='degraded',
        )
        return None
    except Exception:
        record_fallback(
            component=component,
            from_mode='language_hint',
            to_mode='auto_detect',
            reason=FallbackReason.UNAVAILABLE.value,
            outcome='degraded',
        )
        return None
