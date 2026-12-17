"""Wall-clock / speech / segment shape of a conversation at first completed persist.

Fail-open: a metric or log error must never fail a conversation. Labels are a
closed vocabulary — never uid, conversation id, device id, or free text.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from utils.capture_day_mark import mark_capture_day
from utils.conversation_shape_fields import payload_field as _field, bucket_le, segment_count, speech_seconds
from utils.metrics import (
    CONVERSATION_DURATION_BUCKETS,
    CONVERSATION_SEGMENT_BUCKETS,
    CONVERSATION_SHAPE_SOURCES,
    OMI_CONVERSATION_DURATION_SECONDS,
    OMI_CONVERSATION_SEGMENTS,
    OMI_CONVERSATION_SPEECH_SECONDS,
)
from utils.product_metrics import SOURCES, record_product_event

logger = logging.getLogger(__name__)

SHAPE_SOURCES = frozenset(CONVERSATION_SHAPE_SOURCES)
_INTEGRATION_SOURCES = frozenset({'workflow', 'external_integration'})
_DURATION_LE = tuple(str(edge) for edge in CONVERSATION_DURATION_BUCKETS) + ('+Inf',)
_SEGMENT_LE = tuple(str(edge) for edge in CONVERSATION_SEGMENT_BUCKETS) + ('+Inf',)


def _source_token(raw: object) -> str:
    value = getattr(raw, 'value', raw)
    return value if isinstance(value, str) else ''


def classify_conversation_source(payload: object) -> str:
    """Closed shape source. Bound: 6 values in SHAPE_SOURCES."""
    try:
        if _field(payload, 'imported') is True:
            return 'import'
        source = _source_token(_field(payload, 'source'))
        if source in _INTEGRATION_SOURCES:
            return 'integration'
        if source == 'desktop':
            return 'desktop'
        if _field(payload, 'sync_content_revision') is not None or _field(payload, 'sync_relevance') is not None:
            return 'sync'
        if source:
            return 'live'
        return 'unknown'
    except Exception:
        return 'unknown'


def _as_datetime(raw: object) -> datetime | None:
    """Parse a stored timestamp, reading a naive value as UTC.

    Payloads can mix naive and aware timestamps. Subtracting one from the other
    raises TypeError, which drops the whole shape observation.
    """
    value: datetime | None = None
    if isinstance(raw, datetime):
        value = raw
    elif isinstance(raw, str) and raw:
        try:
            value = datetime.fromisoformat(raw.replace('Z', '+00:00'))
        except ValueError:
            return None
    if value is not None and value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value


def wall_clock_seconds(payload: object) -> float | None:
    started = _as_datetime(_field(payload, 'started_at'))
    finished = _as_datetime(_field(payload, 'finished_at'))
    if started is None or finished is None:
        return None
    return max(0.0, (finished - started).total_seconds())


def observe_completed_conversation_shape(uid: str, payload: object) -> None:
    """Record shape + product events for one first completed persist. Never raises."""
    try:
        source = classify_conversation_source(payload)
        if source not in SHAPE_SOURCES:
            source = 'unknown'
        duration = wall_clock_seconds(payload)
        speech = speech_seconds(payload)
        segments = float(segment_count(payload))
        if duration is not None:
            OMI_CONVERSATION_DURATION_SECONDS.labels(source=source).observe(duration)
        OMI_CONVERSATION_SPEECH_SECONDS.labels(source=source).observe(max(0.0, speech))
        OMI_CONVERSATION_SEGMENTS.labels(source=source).observe(max(0.0, segments))
        event_source = source if source in SOURCES else 'none'
        # conversation_created is the dead event this seam revives and the one
        # that feeds per-user-daily. Do not also emit conversation_finalized:
        # request_finalization already records that on job admission
        # (lifecycle.request_finalization, intent.created). A second increment
        # here would give one counter two meanings.
        record_product_event('conversation_created', uid=uid, source=event_source, outcome='ok')
        mark_capture_day(
            uid,
            source=source,
            captured_at=_as_datetime(_field(payload, 'started_at')) or _as_datetime(_field(payload, 'finished_at')),
            discarded=_field(payload, 'discarded') is True,
        )
        if source == 'sync':
            duration_le = bucket_le(duration if duration is not None else 0.0, CONVERSATION_DURATION_BUCKETS)
            speech_le = bucket_le(max(0.0, speech), CONVERSATION_DURATION_BUCKETS)
            segments_le = bucket_le(max(0.0, segments), CONVERSATION_SEGMENT_BUCKETS)
            if duration_le not in _DURATION_LE:
                duration_le = '+Inf'
            if speech_le not in _DURATION_LE:
                speech_le = '+Inf'
            if segments_le not in _SEGMENT_LE:
                segments_le = '+Inf'
            logger.info(
                'omi_conversation_shape source=%s duration_le=%s speech_le=%s segments_le=%s',
                source,
                duration_le,
                speech_le,
                segments_le,
            )
    except Exception:
        return
