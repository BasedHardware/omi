"""A time limit for recognising what a person has just asked.

Constraint it upholds: a hanging recogniser costs a waiting person the limit plus one Soniox attempt, and
never the question itself. When both are late the recogniser runs again without a limit, as it always did.
"""

import logging
import time
from pathlib import Path
from typing import Any, Callable, Optional

import httpx

from config.prerecorded_stt import SONIOX_HELD_RECOVERY_MODEL
from config.prerecorded_vendor import soniox_failover_enabled
from config.stt_provider_policy import SONIOX_PROVIDER, normalized_stt_language, soniox_accepts_language_hint
from utils.observability.fallback import record_fallback
from utils.stt.modulate_batch import wav_duration_seconds
from utils.stt.prerecorded_deadline import verification_stt_deadline
from utils.stt.soniox_batch import SonioxBatchError, transcribe as soniox_transcribe
from utils.stt.vendor_guard import ENDPOINT_STT, record_vendor_burn

logger = logging.getLogger(__name__)

# The recogniser's limit: a base plus a share of the clip's own length.
BASE_SECONDS = 9.0
PER_AUDIO_SECOND = 0.15
SONIOX_SECONDS = 20.0


def _timed_out(error: Optional[BaseException]) -> bool:
    while error is not None:
        if isinstance(error, (httpx.TimeoutException, TimeoutError)):
            return True
        error = error.__cause__
    return False


def recognise_question(
    recognise: Callable[[], Any],
    path: str,
    *,
    provider: str,
    language: Optional[str],
    return_language: bool,
    return_provider: bool,
) -> Any:
    """``recognise()`` under a limit, then Soniox on the clip at ``path``. Both return the same shape."""
    if normalized_stt_language(language) not in {'', 'multi'} and not soniox_accepts_language_hint(language):
        return recognise()
    try:
        audio = Path(path).read_bytes()
    except OSError:
        return recognise()
    duration = wav_duration_seconds(audio)
    if duration <= 0 or not soniox_failover_enabled():
        return recognise()
    try:
        with verification_stt_deadline(time.monotonic() + BASE_SECONDS + PER_AUDIO_SECOND * duration):
            return recognise()
    except Exception as error:
        if not _timed_out(error):
            return recognise()  # Without the limit it has its own retries and refusal handling.
    outcome = 'exhausted'
    try:
        words, detected_language = soniox_transcribe(
            audio,
            duration,
            language=language,
            failover=True,
            diarize=False,
            retry_rate_limits=False,
            until=time.monotonic() + SONIOX_SECONDS,
            poll_seconds=0.5,
        )
        outcome = 'recovered'
    except Exception as error:
        if isinstance(error, SonioxBatchError) and (error.submitted or error.status_code is not None):
            record_vendor_burn(ENDPOINT_STT, 'error', duration, provider=SONIOX_PROVIDER)
        return recognise()
    finally:
        record_fallback(
            component='stt_prerecorded',
            from_mode=provider,
            to_mode=SONIOX_PROVIDER,
            reason='timeout',
            outcome=outcome,
            log=logger,
        )
    record_vendor_burn(ENDPOINT_STT, 'ok', duration, provider=SONIOX_PROVIDER)
    result = (words, detected_language) if return_language else words
    return (result, SONIOX_PROVIDER, SONIOX_HELD_RECOVERY_MODEL) if return_provider else result
