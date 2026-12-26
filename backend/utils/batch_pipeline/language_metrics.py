"""Bounded routing evidence, independent of transcript/nonempty success."""

import logging

from prometheus_client import Counter

from config.prerecorded_language import language_class
from config.stt_provider_policy import MODULATE_SUPPORTED_LANGUAGES, modulate_language_hint, reported_language
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)
ROUTES = Counter(
    'omi_batch_pipeline_language_route_total',
    'Batch speech routing by declared language capability, never transcript content',
    ['surface', 'language_class', 'route'],
)
SAMPLE_WINDOWS = Counter(
    'omi_batch_admission_sample_window_total',
    "Speech after a vendor-admitted sample, by the self gate's top-1 capability (unavailable: no verdict)",
    ['language_class'],
)
# Pre-initialise every class so an idle sample window reads 0, not an absent series.
for _capability in ('supported', 'unsupported', 'unknown', 'unavailable'):
    SAMPLE_WINDOWS.labels(_capability).inc(0)

VENDOR_LANGUAGES = Counter(
    'omi_batch_pipeline_vendor_language_total',
    'Vendor replies with words, by requested language and whether most of the text came back in it',
    ['provider', 'language', 'outcome'],
)
# Requested languages batch Parakeet cannot serve; workerd counts the same closed set.
COUNTED_LANGUAGES = frozenset(filter(None, map(modulate_language_hint, MODULATE_SUPPORTED_LANGUAGES)))
# The exporter drops a series' first sample, so a count that starts at 1 would be lost.
for _provider in ('modulate', 'soniox'):
    for _language in COUNTED_LANGUAGES:
        for _outcome in ('same', 'other', 'unknown'):
            VENDOR_LANGUAGES.labels(_provider, _language, _outcome).inc(0)


def vendor_language_outcome(requested: str, words) -> str:
    """``words`` carry the ``language`` the vendor reported; the one with the most text decides."""
    spoken: dict[str, int] = {}
    for word in words:
        if reported := reported_language(word.get('language')):
            spoken[reported] = spoken.get(reported, 0) + len(word['text'])
    if not spoken:
        return 'unknown'
    return 'same' if max(spoken, key=lambda code: spoken[code]) == requested else 'other'


def record_vendor_language(provider: str, language: str | None, words) -> None:
    """One reply. A language outside the closed set, including automatic, asks for nothing to compare."""
    try:
        requested = modulate_language_hint(language)
        if requested:
            VENDOR_LANGUAGES.labels(provider, requested, vendor_language_outcome(requested, words)).inc()
    except Exception:
        pass  # A paid reply must not depend on the telemetry exporter.


def record_sample_window(capability: str) -> None:
    if capability not in {'supported', 'unsupported', 'unknown', 'unavailable'}:
        raise ValueError('closed sample window capability required')
    try:
        SAMPLE_WINDOWS.labels(capability).inc()
    except Exception:
        pass  # Admission must not depend on the telemetry exporter.


def record_route(surface: str, language: str | None, route: str, *, segment_id: str | None = None) -> None:
    if surface not in {'prerecorded', 'intake', 'worker'} or route not in {'parakeet', 'multilingual', 'blocked'}:
        raise ValueError('closed language route required')
    classification = language_class(language)
    try:
        ROUTES.labels(surface, classification, route).inc()
        if surface == 'worker':
            logger.info(
                'event=batch_language_route surface=worker language_class=%s route=%s segment_id=%s',
                classification,
                route,
                segment_id,
            )
    except Exception:
        pass  # Routing quality must not depend on the telemetry exporter.


def record_admission_exclusion(language, reason, *, legacy_available: bool) -> None:
    """One bounded decision, whether intake or the earlier owner claim excludes it."""
    record_route('intake', language, 'multilingual' if legacy_available else 'blocked')
    if legacy_available:
        record_fallback(
            component='sync_dispatch', from_mode='batch', to_mode='legacy', reason='other', outcome='degraded'
        )
    logger.info('event=batch_admission_language outcome=excluded reason=%s', reason)
