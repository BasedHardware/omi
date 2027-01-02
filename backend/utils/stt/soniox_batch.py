"""Single-submit Soniox async adapter for bounded, independent held recovery.

Serving awaits async HTTP/polling outside the shared sync executor. The private
operator CLI retains a synchronous entrypoint in its own process.
No SDK retries, public audio URLs, user identifiers, or disk audio copies.
"""

import logging
import asyncio
import math
import os
import time
from collections import deque
from uuid import UUID

import httpx

from utils.batch_pipeline.vendor_admission import (
    AdmissionRefused,
    AudioDispatch,
    before_post,
    before_post_async,
    recognition_ended,
)
from config.batch_language_recovery import MAX_AUDIO_SECONDS, allowed
from config.batch_pipeline import second_multilingual_enabled
from config.prerecorded_stt import SONIOX_HELD_RECOVERY_MODEL, require_provider_environment
from database import soniox_leftovers
from utils.executors import db_executor, run_blocking
from utils.http_client import get_stt_client, get_stt_semaphore
from utils.stt import long_finish_metrics, server_text_send

from config.stt_provider_policy import (
    normalized_stt_language,
    soniox_accepts_language_hint,
    provider_is_enabled,
    STTServingSurface,
)

logger = logging.getLogger(__name__)
BASE_URL = 'https://api.soniox.com/v1'
MODEL = SONIOX_HELD_RECOVERY_MODEL
DEADLINE_SECONDS = 120
MAX_HTTP_ATTEMPTS = 3
MAX_BOUNDED_UNIT_SECONDS = 7200
# What Soniox accepted is written to Redis at once and leaves it after a confirmed
# DELETE, so a refused one (429, or still processing at the deadline) and one that
# a shutdown prevented are retried by later calls on any server. A leaked
# transcription counts toward Soniox's 2,000 stored-transcription cap; at the cap
# every create is refused with 429 (2026-11-13). This queue is for a Redis failure.
DEFERRED_CLEANUP_PER_CALL = 3
_DEFERRED_CLEANUP: deque[str] = deque(maxlen=2000)
DELETED = frozenset({200, 204, 404})


ERROR_KINDS = frozenset(
    {
        'admission_refused',
        'error',
        'refused',
        'credit_refusal',
        'rate_limited',
        'error_5xx',
        'timeout',
        'invalid_response',
    }
)


class SonioxBatchError(ValueError):
    """Fixed message; ``kind`` is a closed class and ``submitted`` says a paid transcription exists.

    The provider-STT failover stage reads both to type the attempt (unbilled refusals do not spend
    the vendor). Bodies, audio and tokens never reach either field.
    """

    def __init__(self, kind: str = 'error', *, submitted: bool = False, status_code: int | None = None):
        self.kind = kind if kind in ERROR_KINDS else 'error'
        self.submitted = submitted
        self.status_code = status_code if type(status_code) is int and 100 <= status_code <= 599 else None
        super().__init__('soniox_batch_failed')


def _status_kind(status_code: int) -> str:
    if status_code == 402:
        return 'credit_refusal'  # organization_balance_exhausted (09-19, 09-28)
    if status_code == 429:
        return 'rate_limited'
    if 500 <= status_code <= 599:
        return 'error_5xx'
    return 'error'


def _typed(error: BaseException, submitted: bool) -> SonioxBatchError:
    if isinstance(error, SonioxBatchError):
        return SonioxBatchError(error.kind, submitted=submitted, status_code=error.status_code)
    if isinstance(error, (httpx.TimeoutException, TimeoutError)):
        return SonioxBatchError('timeout', submitted=submitted)
    if isinstance(error, (KeyError, TypeError, ValueError)):
        return SonioxBatchError('invalid_response', submitted=submitted)
    return SonioxBatchError('error', submitted=submitted)


def _remember(path: str, *seconds: int) -> bool:
    try:
        soniox_leftovers.remember(path, *seconds)
        return True
    except Exception as error:
        logger.warning('event=soniox_batch_cleanup outcome=not_recorded type=%s', type(error).__name__)
        return False


async def _off_loop(work, *args):
    """The words of a call never depend on this bookkeeping, nor on a free thread for it."""
    try:
        return await run_blocking(db_executor, work, *args)
    except Exception as error:
        logger.warning('event=soniox_batch_cleanup outcome=not_run type=%s', type(error).__name__)
        return None


def _own_paths(transcription_id, file_id) -> list[str]:
    return [
        path
        for path in (
            f'/transcriptions/{transcription_id}' if transcription_id else None,
            f'/files/{file_id}' if file_id else None,
        )
        if path
    ]


def _older_paths() -> list[str]:
    older: list[str] = []
    while _DEFERRED_CLEANUP and len(older) < DEFERRED_CLEANUP_PER_CALL:
        try:
            older.append(_DEFERRED_CLEANUP.popleft())
        except IndexError:
            break
    try:
        older += soniox_leftovers.take(DEFERRED_CLEANUP_PER_CALL - len(older))
    except Exception as error:
        logger.warning('event=soniox_batch_cleanup outcome=not_read type=%s', type(error).__name__)
    return older


def _cleanup_ended(answers: dict[str, int | None]) -> None:
    """``answers`` holds the status of each DELETE, or None without one."""
    for path, status_code in answers.items():
        if status_code not in DELETED:
            logger.warning('event=soniox_batch_cleanup outcome=failed http_status=%s', status_code)
            if not _remember(path, soniox_leftovers.RETRY_SECONDS):
                _DEFERRED_CLEANUP.append(path)
    try:
        soniox_leftovers.forget(path for path, status_code in answers.items() if status_code in DELETED)
    except Exception as error:  # The next DELETE of these answers 404.
        logger.warning('event=soniox_batch_cleanup outcome=not_forgotten type=%s', type(error).__name__)


def request_retry_delay(error, method, path, attempt, remaining):
    """Retry explicit transient refusals or safe reads, never an uncertain paid POST."""
    transient = (
        isinstance(error, SonioxBatchError)
        and (
            error.kind == 'rate_limited' or error.kind == 'error_5xx' and (method, path) != ('POST', '/transcriptions')
        )
        or isinstance(error, (httpx.TransportError, TimeoutError))
        and (method, path) != ('POST', '/transcriptions')
    )
    delay = min(2 ** (attempt - 1), remaining) if transient and attempt < MAX_HTTP_ATTEMPTS and remaining > 0 else None
    operation = (
        'upload'
        if path == '/files'
        else 'create' if method == 'POST' else 'transcript' if path.endswith('/transcript') else 'poll'
    )
    failure = _typed(error, False)
    try:
        logger.warning(
            'event=soniox_batch_request_failure operation=%s kind=%s http_status=%s attempt=%s retry=%s',
            operation,
            failure.kind,
            failure.status_code,
            attempt,
            delay is not None,
        )
    except Exception:
        pass
    return delay


def final_failure(error, submitted):
    failure = _typed(error, submitted)
    try:
        logger.warning(
            'event=soniox_batch_failure kind=%s http_status=%s submitted=%s',
            failure.kind,
            failure.status_code,
            failure.submitted,
        )
    except Exception:
        pass
    return failure


def resource_id(value):
    # Never interpolate provider-controlled paths or URLs into an authed request.
    return str(UUID(value))


def transcription_body(file_id, language, *, diarize=True):
    body: dict[str, object] = {
        'model': MODEL,
        'file_id': file_id,
        'enable_speaker_diarization': diarize,
        'enable_language_identification': True,
    }
    hint = normalized_stt_language(language)
    if hint and soniox_accepts_language_hint(hint):
        body['language_hints'] = [hint]
        body['language_hints_strict'] = False
    return body


def _bounded_unit(duration):
    return type(duration) in (int, float) and math.isfinite(duration) and 0 < duration <= MAX_BOUNDED_UNIT_SECONDS


def takeover_admitted(duration, max_seconds):
    """A sealed operator take-over: above the runtime one-minute bound, up to the plan's scoped bound."""
    return (
        _bounded_unit(duration)
        and type(max_seconds) in (int, float)
        and math.isfinite(max_seconds)
        and MAX_AUDIO_SECONDS < duration <= max_seconds
        and provider_is_enabled('soniox', STTServingSurface.HELD_RECOVERY)
    )


def authorization(duration, *, second_chance=False, failover=False, takeover_max_seconds=None):
    # The ordinary second chance is bounded by the admitted unit (max two
    # hours), independently of the guarded path's opt-in one-minute budget.
    # Batch provider-STT failover is bounded the same way, but is admitted by
    # the prerecorded surface and the stage's paid-once attempt record instead.
    if failover:
        admitted = _bounded_unit(duration) and provider_is_enabled('soniox', STTServingSurface.PRERECORDED)
    elif takeover_max_seconds is not None:
        admitted = takeover_admitted(duration, takeover_max_seconds)
    else:
        admitted = (
            _bounded_unit(duration) and second_multilingual_enabled() if second_chance else allowed(duration)
        ) and provider_is_enabled('soniox', STTServingSurface.HELD_RECOVERY)
    if not admitted:
        raise SonioxBatchError('refused')
    require_provider_environment('soniox')
    return {'Authorization': 'Bearer ' + os.environ['SONIOX_API_KEY']}


def transcript_words(payload, duration, *, mark_fallback=False):
    """Join subword tokens, retaining their original capture-axis timestamps.

    ``mark_fallback`` flags every word ``speaker_fallback`` when any token lacked a
    real vendor speaker, so a caller never treats the default label as diarization, and
    gives each word the ``language`` Soniox reported for it, or None.
    """
    if not isinstance(payload, dict) or not isinstance(payload.get('tokens'), list):
        raise SonioxBatchError('invalid_response')
    words, language, previous, boundary, fallback = [], 'multi', -1.0, True, False
    for token in payload['tokens']:
        text = token['text']
        if not isinstance(text, str):
            raise SonioxBatchError('invalid_response')
        if token.get('is_final') is False or token.get('translation_status') == 'translation':
            raise SonioxBatchError('invalid_response')
        if text in {'<end>', '<fin>'} or not text.strip():
            boundary = True
            continue
        start, end = token['start_ms'], token['end_ms']
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in (start, end)):
            raise SonioxBatchError('invalid_response')
        start, end = start / 1000, end / 1000
        if not 0 <= start <= end <= duration + 0.01 or start < previous:
            raise SonioxBatchError('invalid_response')
        previous = start
        raw_speaker = token.get('speaker')
        if raw_speaker is not None and (not str(raw_speaker).isdigit() or len(str(raw_speaker)) > 4):
            raise SonioxBatchError('invalid_response')
        fallback = fallback or raw_speaker is None or int(raw_speaker) < 1
        speaker = f'SPEAKER_{max(int(raw_speaker) - 1, 0) if raw_speaker is not None else 0:02d}'
        detected = token.get('language')
        if isinstance(detected, str) and detected:
            language = detected
        if words and not boundary and not text[0].isspace() and words[-1]['speaker'] == speaker:
            words[-1]['text'] += text
            words[-1]['timestamp'][1] = max(end, words[-1]['timestamp'][1])
        else:
            words.append({'text': text.strip(), 'timestamp': [start, end], 'speaker': speaker})
            if mark_fallback:
                words[-1]['language'] = detected
        boundary = text[-1].isspace()
    # A nonempty transcript with missing tokens is malformed, never empty evidence.
    if not isinstance(payload.get('text'), str) or (payload['text'].strip() and not words):
        raise SonioxBatchError('invalid_response')
    if mark_fallback and fallback:
        words = [{**word, 'speaker_fallback': True} for word in words]
    return words, language


def transcribe(
    audio,
    duration,
    *,
    language=None,
    second_chance=False,
    failover=False,
    diarize=True,
    retry_rate_limits=True,
    takeover_max_seconds=None,
    until=None,
    poll_seconds=2.0,
    on_admission_refused=None,
    client_factory=httpx.Client,
    clock=time.monotonic,
    sleep=time.sleep,
):
    """``until`` (a ``clock()`` value) ends the call earlier than DEADLINE_SECONDS; ``poll_seconds`` paces the status reads."""
    try:
        server_text_send.require('soniox')
    except server_text_send.ServerTextOff:
        raise SonioxBatchError('admission_refused') from None
    headers = authorization(
        duration,
        second_chance=second_chance,
        failover=failover,
        takeover_max_seconds=takeover_max_seconds,
    )
    file_id, transcription_id, submitted = None, None, False
    billing_resolved = False
    deadline = clock() + DEADLINE_SECONDS
    if until is not None:
        deadline = min(deadline, until)
    # The transport has no implicit retries; an accepted paid POST occurs once.
    with client_factory(headers=headers, timeout=20, follow_redirects=False) as client:

        def request(method, path, **kwargs):
            nonlocal submitted
            for attempt in range(1, MAX_HTTP_ATTEMPTS + 1):
                remaining = deadline - clock()
                if remaining <= 0:
                    raise SonioxBatchError('timeout')
                guard = AudioDispatch(billable=path == '/transcriptions') if method == 'POST' else None
                try:
                    try:
                        if (method, path) == ('POST', '/transcriptions'):
                            before_post('soniox', duration, attempt)
                        if guard is not None:
                            kwargs.update(guard.options())
                        response = client.request(method, BASE_URL + path, timeout=min(20, remaining), **kwargs)
                    except AdmissionRefused:
                        raise
                    except Exception as error:
                        if guard is not None and guard.refused(error):
                            raise SonioxBatchError('admission_refused') from None
                        if (method, path) == ('POST', '/transcriptions'):
                            submitted = True
                        raise
                    if not 200 <= response.status_code < 300:
                        if (method, path) == ('POST', '/transcriptions') and response.status_code >= 500:
                            submitted = True  # A server failure cannot prove the paid side effect did not happen.
                        raise SonioxBatchError(_status_kind(response.status_code), status_code=response.status_code)
                    if (method, path) == ('POST', '/transcriptions'):
                        submitted = True
                    return response.json()
                except AdmissionRefused:
                    # Other chunks must see the stop before the potentially slow file DELETE.
                    if on_admission_refused is not None:
                        on_admission_refused()
                    raise SonioxBatchError('admission_refused', submitted=False) from None
                except Exception as error:
                    if not retry_rate_limits and isinstance(error, SonioxBatchError) and error.kind == 'rate_limited':
                        raise
                    delay = request_retry_delay(error, method, path, attempt, deadline - clock())
                    if delay is None:
                        raise
                    sleep(delay)
            raise SonioxBatchError()

        try:
            file_id = resource_id(request('POST', '/files', files={'file': ('recovery.wav', audio, 'audio/wav')})['id'])
            _remember(f'/files/{file_id}')
            body = transcription_body(file_id, language, diarize=diarize)
            from utils.stt.allowance_watch import observe_request

            observe_request('prerecorded', 'soniox', duration)
            created = request('POST', '/transcriptions', json=body)
            transcription_id = resource_id(created['id'])
            _remember(f'/transcriptions/{transcription_id}')
            state = created
            for _ in range(60):
                status = state['status']
                if status == 'completed':
                    reported_ms = state.get('audio_duration_ms')
                    seconds = (
                        reported_ms / 1000
                        if type(reported_ms) is int and 0 < reported_ms <= MAX_BOUNDED_UNIT_SECONDS * 1000
                        else duration
                    )
                    long_finish_metrics.observe('soniox', seconds, 'billable')
                    billing_resolved = True
                    return transcript_words(request('GET', f'/transcriptions/{transcription_id}/transcript'), duration)
                if status not in {'queued', 'processing'}:
                    billing_resolved = status in {'error', 'failed'}
                    raise SonioxBatchError('error_5xx' if status == 'error' else 'invalid_response')
                remaining = deadline - clock()
                if remaining <= 0:
                    raise SonioxBatchError('timeout')
                sleep(min(poll_seconds, remaining))
                state = request('GET', f'/transcriptions/{transcription_id}')
            raise SonioxBatchError('timeout')
        except Exception as error:
            if submitted and not billing_resolved:
                long_finish_metrics.observe('soniox', duration, 'unknown')
            # Provider bodies, audio and tokens never become exception messages.
            raise final_failure(error, submitted) from None
        finally:
            # Remove only this call's temporary vendor resources. Original Omi
            # artifacts stay in custody. Cleanup cannot authorize another POST.
            recognition_ended()
            answers: dict[str, int | None] = {}
            for path in _own_paths(transcription_id, file_id) + _older_paths():
                try:
                    answers[path] = client.request('DELETE', BASE_URL + path, timeout=5).status_code
                except Exception:
                    answers[path] = None
            _cleanup_ended(answers)


async def transcribe_async(
    audio,
    duration,
    *,
    language=None,
    second_chance=False,
    failover=False,
    client=None,
    semaphore=None,
    clock=time.monotonic,
    sleep=asyncio.sleep,
    mark_fallback=False,
):
    """Serving path: individual requests borrow a shared async HTTP permit only.

    Failures are typed ``SonioxBatchError`` kinds; ``submitted`` is set once ``POST
    /transcriptions`` left this process without a non-2xx answer (the paid step).
    """
    try:
        await server_text_send.require_async('soniox')
    except server_text_send.ServerTextOff:
        raise SonioxBatchError('admission_refused') from None
    headers = authorization(duration, second_chance=second_chance, failover=failover)
    client = get_stt_client() if client is None else client
    semaphore = get_stt_semaphore() if semaphore is None else semaphore
    deadline, file_id, transcription_id, submitted = clock() + DEADLINE_SECONDS, None, None, False

    async def request(method, path, **kwargs):
        nonlocal submitted
        for attempt in range(1, MAX_HTTP_ATTEMPTS + 1):
            remaining = deadline - clock()
            if remaining <= 0:
                raise SonioxBatchError('timeout')
            try:
                # Only a request that reached client.request can have left the process:
                # a permit-wait timeout or exhausted budget never makes a paid POST.
                request_started = False
                guard = AudioDispatch(billable=path == '/transcriptions') if method == 'POST' else None
                try:
                    async with asyncio.timeout(remaining):
                        async with semaphore:
                            remaining = deadline - clock()
                            if remaining <= 0:
                                raise SonioxBatchError('timeout')
                            if (method, path) == ('POST', '/transcriptions'):
                                await before_post_async('soniox', duration, attempt)
                            if guard is not None:
                                kwargs.update(guard.options())
                            request_started = True
                            response = await client.request(
                                method,
                                BASE_URL + path,
                                headers=headers,
                                timeout=min(20, remaining),
                                follow_redirects=False,
                                **kwargs,
                            )
                except AdmissionRefused:
                    raise
                except Exception as error:
                    if guard is not None and guard.refused(error):
                        raise AdmissionRefused() from None
                    if request_started and (method, path) == ('POST', '/transcriptions'):
                        submitted = True
                    raise
                if not 200 <= response.status_code < 300:
                    if (method, path) == ('POST', '/transcriptions') and response.status_code >= 500:
                        submitted = True
                    raise SonioxBatchError(_status_kind(response.status_code), status_code=response.status_code)
                if (method, path) == ('POST', '/transcriptions'):
                    submitted = True
                return response.json()
            except AdmissionRefused:
                raise SonioxBatchError('admission_refused') from None
            except Exception as error:
                delay = request_retry_delay(error, method, path, attempt, deadline - clock())
                if delay is None:
                    raise
                await sleep(delay)
        raise SonioxBatchError()

    try:
        file_id = resource_id(
            (await request('POST', '/files', files={'file': ('recovery.wav', audio, 'audio/wav')}))['id']
        )
        await _off_loop(_remember, f'/files/{file_id}')
        body = transcription_body(file_id, language)
        from utils.stt.allowance_watch import observe_async
        from utils.byok import get_byok_uid

        await observe_async(get_byok_uid(), 'prerecorded', 'soniox', duration)
        # request() alone sets ``submitted``: on a 2xx, on a 5xx, or once the POST was started.
        state = await request('POST', '/transcriptions', json=body)
        transcription_id = resource_id(state['id'])
        await _off_loop(_remember, f'/transcriptions/{transcription_id}')
        while True:  # Bounded by the deadline, not an iteration cap.
            if state['status'] == 'completed':
                return transcript_words(
                    await request('GET', f'/transcriptions/{transcription_id}/transcript'),
                    duration,
                    mark_fallback=mark_fallback,
                )
            if state['status'] not in {'queued', 'processing'}:
                raise SonioxBatchError('error_5xx' if state['status'] == 'error' else 'invalid_response')
            remaining = deadline - clock()
            if remaining <= 0:
                raise SonioxBatchError('timeout')
            await sleep(min(2, remaining))
            state = await request('GET', f'/transcriptions/{transcription_id}')
    except Exception as error:
        raise final_failure(error, submitted) from None
    finally:
        answers: dict[str, int | None] = {}
        for path in _own_paths(transcription_id, file_id) + (await _off_loop(_older_paths) or []):
            try:
                async with asyncio.timeout(5):
                    async with semaphore:
                        response = await client.request(
                            'DELETE', BASE_URL + path, headers=headers, timeout=5, follow_redirects=False
                        )
                answers[path] = response.status_code
            except Exception:
                answers[path] = None
        await _off_loop(_cleanup_ended, answers)
