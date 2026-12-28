"""Closed raw-read outcomes; never include capture identity or exception text."""

import logging

from google.api_core.exceptions import GatewayTimeout, GoogleAPICallError, PreconditionFailed, RetryError
from google.cloud.exceptions import NotFound
from prometheus_client import Counter
from requests.exceptions import Timeout as RequestsTimeout
from utils.observability.reasons import RawPackExclusionReason, ReasonFamily, reason_label

logger = logging.getLogger(__name__)
RESULTS = frozenset(
    {
        'ok',
        'coverage_mismatch',
        'checksum_mismatch',
        'decode_error',
        'decrypt_error',
        'identity_mismatch',
        'no_pack',
        'other',
    }
)
CODECS = frozenset({'opus', 'flac', 'pcm16', 'pcm8'})
RAW_READ = Counter('omi_audio_raw_read_total', 'Raw audio read outcomes', ['result'])
for _result in RESULTS:
    RAW_READ.labels(result=_result)
EXCLUSIONS = Counter('omi_audio_raw_pack_exclusions_total', 'Raw inventory exclusions', ['reason'])
for _reason in RawPackExclusionReason:
    EXCLUSIONS.labels(reason=reason_label(ReasonFamily.AUDIO_RAW, _reason, RawPackExclusionReason))


def exclude(reason: str) -> None:
    try:
        value = RawPackExclusionReason(reason)
    except ValueError:
        value = RawPackExclusionReason.INVALID
    EXCLUSIONS.labels(reason=reason_label(ReasonFamily.AUDIO_RAW, value, RawPackExclusionReason)).inc()


class CoverageMismatch(ValueError):
    pass


class RouteMismatch(ValueError):
    """No committed route leads to this capture, or it names another one."""


class GenerationMismatch(ValueError):
    """The committed route names another version of this capture."""


class ChecksumMismatch(ValueError):
    pass


class DecodeError(ValueError):
    pass


class DecryptError(ValueError):
    pass


def error_result(error: Exception) -> str:
    results: dict[type[Exception], str] = {
        CoverageMismatch: 'coverage_mismatch',
        ChecksumMismatch: 'checksum_mismatch',
        DecodeError: 'decode_error',
        DecryptError: 'decrypt_error',
        RouteMismatch: 'identity_mismatch',
        NotFound: 'no_pack',
    }
    return results.get(type(error), 'other')


def read_cause(error: Exception) -> str:
    """Why a read of stored audio failed, as one of a closed list of words. The text of the error can hold a path."""
    causes: list[tuple[type[Exception] | tuple[type[Exception], ...], str]] = [
        (NotFound, 'not_found'),
        ((PreconditionFailed, GenerationMismatch), 'generation_changed'),
        ((GatewayTimeout, RetryError, TimeoutError, RequestsTimeout), 'timeout'),
        ((GoogleAPICallError, OSError), 'storage_error'),
    ]
    return next((cause for kinds, cause in causes if isinstance(error, kinds)), error_result(error))


def record(result: str, codec: str | None = None) -> None:
    result = result if result in RESULTS else 'other'
    RAW_READ.labels(result=result).inc()
    if result != 'ok':
        log_failure(result, codec)


def log_failure(result: str, codec: str | None = None) -> None:
    logger.warning(
        'event=audio_raw_read result=%s codec=%s',
        result if result in RESULTS else 'other',
        codec if codec in CODECS else 'other',
    )
