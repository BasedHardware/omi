"""Soniox first for the v3 fast first transcript (``fast_finish``).

Owns one thing: for an admitted owner, one chunk of a chunked pass goes to the Soniox file API
before the default prerecorded provider, because it answers a five-minute chunk in about 9 s where
the default takes 17 s or more (measured 2026-11-30).

Constraints it upholds:
- ``CONVERSATIONS_V3_FAST_FINISH_SONIOX_PERCENT`` (default 0, a salted uid bucket) admits owners;
  0 or an invalid value sends nothing to Soniox.
- Only where the pass's default route is Modulate and Soniox accepts the row's language as a hint
  (or there is none).
- A pass's first Soniox failure moves the rest of that pass to the default provider, the failed
  chunk's one retry included. A spend gate refusal instead stops the pass.
- The request ends with the pass's deadline. The caller keeps privacy, budget and the retry.
"""

import io
import math
import os
import threading
import wave

from prometheus_client import Counter

from config.policy.batch import cohort_bucket
from utils.stt import long_finish_metrics, pre_recorded

PERCENT_ENV = 'CONVERSATIONS_V3_FAST_FINISH_SONIOX_PERCENT'
SALT = 'v3-fast-finish-soniox'
# Soniox's file API is asynchronous: the pass reads the transcription's status this often.
POLL_SECONDS = 0.5
# Fixed labels only.
OUTCOMES = ('ok', 'refused', 'rate_limited', 'credit_refusal', 'error_5xx', 'timeout', 'invalid_response', 'error')
REQUESTS = Counter(
    'omi_conversations_v3_fast_finish_provider_requests_total',
    'Chunk requests sent to the Soniox file API by fast first transcripts, by outcome',
    ['provider', 'outcome'],
)
for _outcome in OUTCOMES:
    REQUESTS.labels('soniox', _outcome)


class AdmissionDeferred(Exception):
    """The shared spend gate declined this pass. Leave transcription to batch."""


def first(uid: str) -> bool:
    """Whether this owner's chunks go to Soniox first: a salted uid bucket below the percent."""
    try:
        percent = float(os.getenv(PERCENT_ENV, '').strip() or 0)
    except ValueError:
        return False
    if not math.isfinite(percent) or percent <= 0:
        return False
    return bool(uid) and cohort_bucket(uid, SALT) < min(percent, 100.0)


def _wav(pcm: bytes, sample_rate: int) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, 'wb') as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(sample_rate)
        out.writeframes(pcm)
    return buffer.getvalue()


def words(
    pcm: bytes,
    language: str | None,
    route,
    deadline: float,
    failed: threading.Event,
    deferred: threading.Event,
    sample_rate: int,
):
    """One chunk through Soniox's file API, or None when this chunk must use the default provider.

    A route refusal answers None. A spend refusal raises AdmissionDeferred. Any other failure marks the pass (``failed``)
    and raises: the chunk's one retry, and every later chunk, use the default provider.
    """
    from config.stt_provider_policy import normalized_stt_language, soniox_accepts_language_hint
    from utils.stt import soniox_batch
    from utils.stt.vendor_guard import ENDPOINT_STT, record_vendor_burn

    if route is None or route[0][0] != pre_recorded.PrerecordedSTTService.MODULATE:
        return None
    hint = normalized_stt_language(language)
    if hint not in {'', 'multi'} and not soniox_accepts_language_hint(hint):
        return None
    duration = len(pcm) / 2 / sample_rate
    try:
        result, _ = soniox_batch.transcribe(
            _wav(pcm, sample_rate),
            duration,
            language=language,
            failover=True,
            retry_rate_limits=False,
            until=deadline,
            poll_seconds=POLL_SECONDS,
            on_admission_refused=deferred.set,
        )
    except soniox_batch.SonioxBatchError as error:
        if error.kind == 'admission_refused':
            raise AdmissionDeferred() from error
        failed.set()
        REQUESTS.labels('soniox', error.kind if error.kind in OUTCOMES else 'error').inc()
        if error.kind == 'refused':
            return None  # Not authorized here: nothing was posted.
        record_vendor_burn(ENDPOINT_STT, 'error', duration, provider='soniox')
        raise
    except Exception:
        # Raised before any request (the provider's environment check): nothing was posted.
        failed.set()
        REQUESTS.labels('soniox', 'error').inc()
        return None
    record_vendor_burn(ENDPOINT_STT, 'ok', duration, provider='soniox')
    REQUESTS.labels('soniox', 'ok').inc()
    return result


def first_then(default, route, deadline: float, sample_rate: int):
    """A pass's chunk call: Soniox until its first failure in this pass, then ``default(pcm, language)``."""
    failed = threading.Event()
    deferred = threading.Event()

    def call(pcm: bytes, language: str | None):
        if deferred.is_set():
            raise AdmissionDeferred()
        if not failed.is_set():
            try:
                result = words(pcm, language, route, deadline, failed, deferred, sample_rate)
            except AdmissionDeferred:
                deferred.set()
                raise
            if result is not None:
                return result
        # Another chunk may have hit the spend gate during this request.
        if deferred.is_set():
            raise AdmissionDeferred()
        if failed.is_set():
            with long_finish_metrics.fallback_scope():
                return default(pcm, language)
        return default(pcm, language)

    return call
