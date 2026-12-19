"""Shared types, rejection classifiers, language tables, and pure helpers for live STT streaming.

Extracted from ``utils.stt.streaming`` so provider socket adapters
(``streaming_modulate``, ``streaming_parakeet``) and the fallback/selection
facade share core types without circular imports.
"""

import sys
from enum import Enum
from typing import Any, Callable, Dict, Final, List, Optional


def facade_attr(name: str, default: Any) -> Any:
    """Resolve an overridable collaborator through ``utils.stt.streaming`` when loaded.

    Preserves monkeypatch/patch compatibility for callers and tests that patch
    symbols on the ``utils.stt.streaming`` facade rather than an extracted
    provider submodule.
    """
    facade = sys.modules.get('utils.stt.streaming')
    return getattr(facade, name, default) if facade is not None else default


class STTService(str, Enum):
    deepgram = "deepgram"
    modulate = "modulate"
    parakeet = "parakeet"
    soniox = "soniox"

    @staticmethod
    def get_model_name(value: 'STTService') -> Optional[str]:
        if value == STTService.deepgram:
            return 'deepgram_streaming'
        if value == STTService.modulate:
            return 'modulate_streaming'
        if value == STTService.parakeet:
            return 'parakeet_streaming'
        if value == STTService.soniox:
            return 'soniox_streaming'


class ParakeetConnectionError(RuntimeError):
    def __init__(self, reason: str, detail: str = '', *, capacity_subtype: str | None = None) -> None:
        self.reason = reason
        self.capacity_subtype = capacity_subtype
        super().__init__(detail or reason)


class DeepgramConnectionRejection(RuntimeError):
    """Deepgram refused the WebSocket upgrade with a typed HTTP answer.

    ``status_code`` carries the refusal status (401 invalid key, 402
    billing/quota, 403 forbidden). The SDK's ``websockets`` transport raises
    ``websockets.exceptions.InvalidStatus`` for these; this wrapper keeps the
    answer typed instead of letting it collapse into a generic 'could not open
    socket' string or a ``start() returned False`` retry (2026-09-18 prod: a
    hosted key answered HTTP 402 for 12+h and every session logged the refusal
    three times under four signatures, none naming 402).
    """

    def __init__(self, detail: str, status_code: Optional[int] = None) -> None:
        self.status_code = status_code
        super().__init__(detail)


# Account-state answers: no retry of the same connect can change them. 429 is
# deliberately absent — a rate limit can clear between attempts.
TERMINAL_REJECTION_STATUSES: Final[frozenset[int]] = frozenset({401, 402, 403})
_TERMINAL_REJECTION_STATUSES = TERMINAL_REJECTION_STATUSES


def deepgram_rejection_status(error: BaseException) -> Optional[int]:
    """Return the HTTP status of a terminal Deepgram WebSocket-upgrade refusal.

    The Deepgram SDK (4.8.1) raises ``websockets.exceptions.InvalidStatus``
    (or the legacy ``InvalidStatusCode``) from ``start`` when the endpoint
    refuses the upgrade. Only account-state rejections are terminal:
    401/402/403 answer deterministically for every attempt, so retrying the
    same connect cannot succeed and only delays failover. Timeouts and
    transient statuses (429, 5xx) stay unclassified — those same-call retries
    have historically recovered.
    """

    status = getattr(getattr(error, 'response', None), 'status_code', None)
    if not isinstance(status, int):
        status = getattr(error, 'status_code', None)
    if isinstance(status, int) and status in TERMINAL_REJECTION_STATUSES:
        return status
    return None


class ProviderAccountRejection(RuntimeError):
    """A provider refused this session for account-level reasons, not per-connect health.

    HTTP 402 (payment required / balance exhausted) is deterministic for the whole
    credential: no amount of connect retries can converge, so an account cooldown
    (default 30m, vs the 30s connect cooldown) must hold the provider out of
    selection instead of re-dialing a rejected account every session (#11695
    recurrence 2026-09-14..18: a spent managed Deepgram key burned ~90k ERROR
    lines/hour for 4 days).
    """

    def __init__(self, provider: str, status: str) -> None:
        self.provider = provider
        self.status = status
        super().__init__(f'{provider} rejected the session at account level: {status}')


deepgram_nova3_multi_languages = {
    "multi",
    "en",
    "en-US",
    "en-AU",
    "en-GB",
    "en-IN",
    "en-NZ",
    "es",
    "es-419",
    "fr",
    "fr-CA",
    "de",
    "hi",
    "ru",
    "pt",
    "pt-BR",
    "pt-PT",
    "ja",
    "it",
    "nl",
}
deepgram_nova3_languages = {
    "ar",
    "ar-AE",
    "ar-SA",
    "ar-QA",
    "ar-KW",
    "ar-SY",
    "ar-LB",
    "ar-PS",
    "ar-JO",
    "ar-EG",
    "ar-SD",
    "ar-TD",
    "ar-MA",
    "ar-DZ",
    "ar-TN",
    "ar-IQ",
    "ar-IR",
    "be",
    "bg",
    "bn",
    "bs",
    "ca",
    "cs",
    "da",
    "da-DK",
    "de",
    "de-CH",
    "el",
    "en",
    "en-US",
    "en-AU",
    "en-GB",
    "en-IN",
    "en-NZ",
    "es",
    "es-419",
    "et",
    "fa",
    "fi",
    "fr",
    "fr-CA",
    "he",
    "hi",
    "hr",
    "hu",
    "id",
    "it",
    "ja",
    "kn",
    "ko",
    "ko-KR",
    "lt",
    "lv",
    "mk",
    "mr",
    "ms",
    "nl",
    "nl-BE",
    "no",
    "pl",
    "pt",
    "pt-BR",
    "pt-PT",
    "ro",
    "ru",
    "sk",
    "sl",
    "sr",
    "sv",
    "sv-SE",
    "ta",
    "te",
    "th",
    "th-TH",
    "tl",
    "tr",
    "uk",
    "ur",
    "vi",
    "zh",
    "zh-CN",
    "zh-Hans",
    "zh-HK",
    "zh-Hant",
    "zh-TW",
}


def should_preserve_filler_words(language: str) -> bool:
    """Keep non-English fillers: Portuguese "um" is a word (#6575)."""
    return not language.startswith('en')


def provider_speaker_tag(index: int, *, zero_pad: bool = False) -> str:
    """Format a provider-local diarization wire tag (e.g. ``SPEAKER_00`` or ``SPEAKER_0``).

    Wire-only protocol tag consumed by ``SpeakerProviderEpoch``; never user-facing
    display text (which belongs in ``utils.speakers.display``).
    """
    return f'SPEAKER_{index:02d}' if zero_pad else f'SPEAKER_{index}'


def sort_segments_by_start(segments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(segments, key=lambda s: s.get('start', 0))


def make_stream_callback(
    callback: Callable[[List[Dict[str, Any]]], None],
    vad_gate: Any,
    passthrough: bool,
) -> Callable[[List[Dict[str, Any]]], None]:
    if vad_gate is not None and not passthrough:

        def wrapped(segments: List[Dict[str, Any]]) -> None:
            vad_gate.remap_segments(segments)
            callback(segments)

        return wrapped
    return callback


def sort_transcript_segments_in_place(segments: List[Any]) -> None:
    segments.sort(key=lambda s: s.start)
