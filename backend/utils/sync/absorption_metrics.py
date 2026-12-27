"""Id-free donor absorption and published-row counters, emitted after commit.

The transaction returns bounded labels from the *pre-redirect* stored donor.
Only its successful result is consumed. Retried intake sees the existing
tombstone, and cleanup/repointing of ancestry never creates another observation.
Like every process-local Prometheus counter, a crash after commit but before
emission/scrape can lose an observation; this is not a durable billing ledger.
"""

from collections.abc import Callable, Iterable, Mapping, Sized
import logging
from string import punctuation
from typing import Any

from prometheus_client import Counter

from config.merge_before_processing import already_processed
from utils.sync import intake_content_shadow
from utils.batch_pipeline.record_upload_lines import landed_units
from utils.sync.live_speech_dedupe import (
    MAX_CHARS,
    MAX_INCOMING_SEGMENTS,
    MAX_TOKENS,
    MIN_INCOMING_TOKENS,
    MIN_SUBSTANTIVE_TOKENS,
    WINDOW_MAX_SEGMENTS,
    FILLER_TOKENS,
    incoming_speech_span,
    live_speech_bounds,
)

logger = logging.getLogger(__name__)
SOURCE_KINDS = frozenset({'omi', 'phone', 'desktop', 'sdcard', 'other'})
BOOL_LABELS = ('true', 'false')
OBSERVATIONS_FIELD = '_sync_absorption_observations'
PUBLISHED_FIELD = '_sync_published_observations'

ABSORBED_TOTAL = Counter(
    'omi_sync_bridge_absorbed_total',
    'Committed sync donor absorptions by bounded source kind, intake bridge pending marker and prior enrichment',
    ['source_kind', 'pending', 'processed'],
)
PUBLISHED_TOTAL = Counter(
    'omi_sync_published_rows_total',
    'Committed created sync rows including size rollovers by bounded source kind and intake bridge pending marker',
    ['source_kind', 'pending'],
)


def _prime() -> None:
    for source_kind in SOURCE_KINDS:
        for pending in BOOL_LABELS:
            PUBLISHED_TOTAL.labels(source_kind=source_kind, pending=pending)
            for processed in BOOL_LABELS:
                ABSORBED_TOTAL.labels(source_kind=source_kind, pending=pending, processed=processed)


_prime()


def row_labels(row: Mapping[str, Any]) -> tuple[str, str]:
    source = row.get('source')
    source = getattr(source, 'value', source)
    source_kind = source if isinstance(source, str) and source in SOURCE_KINDS else 'other'
    return source_kind, str(bool(row.get('sync_bridge_pending'))).lower()


def donor_labels(row: Mapping[str, Any]) -> tuple[str, str, str]:
    """Use the metadata-only enrichment fence without changing processing policy."""
    processed = row.get('status') == 'completed' and already_processed(row)
    return *row_labels(row), str(bool(processed)).lower()


def absorption_observations(plans: Iterable[Any]) -> list[tuple[str, str, str]]:
    """Called after plan encoding; labels are transient and never written.

    Count direct donors once across all accepted size-rollover plans, excluding
    already redirected tombstones and ancestor redirect repairs.
    """
    observations = []
    seen = set()
    for plan in plans:
        for donor_id in plan.donor_updates:
            row = plan.matched[donor_id]
            if donor_id not in seen and not row.get('deleted') and not row.get('sync_merged_into'):
                observations.append(donor_labels(row))
                seen.add(donor_id)
    return observations


def capture_assignment_metrics(conversation: dict, plans: list[Any]) -> None:
    """Best-effort preparation must never abort the assignment transaction.

    Only accepted plans reach this seam, after all persistence payloads have
    been encoded. Neither observation field is written to Firestore.
    """
    try:
        intake_content_shadow.capture(conversation, plans)
    except Exception:
        logger.warning('event=sync_assignment_metrics phase=capture_content outcome=dropped')
    try:
        observations = absorption_observations(plans)
        if observations:
            conversation[OBSERVATIONS_FIELD] = observations
    except Exception:
        logger.warning('event=sync_assignment_metrics phase=capture_absorbed outcome=dropped')
    try:
        seen = set()
        published = []
        for plan in plans:
            if plan.created and plan.canonical not in seen:
                published.append(row_labels(plan.result))
                seen.add(plan.canonical)
        if published:
            conversation[PUBLISHED_FIELD] = published
    except Exception:
        logger.warning('event=sync_assignment_metrics phase=capture_published outcome=dropped')


def record_assignment_metrics(conversation: dict) -> None:
    """Consume each family once after commit; telemetry must not fail intake."""
    try:
        intake_content_shadow.emit(conversation)
    except Exception:
        logger.warning('event=sync_assignment_metrics phase=emit_content outcome=dropped')
    for field, counter in ((OBSERVATIONS_FIELD, ABSORBED_TOTAL), (PUBLISHED_FIELD, PUBLISHED_TOTAL)):
        try:
            for observation in conversation.pop(field, []):
                source_kind, pending, *processed = observation
                labels = dict(
                    source_kind=source_kind if source_kind in SOURCE_KINDS else 'other',
                    pending=pending if pending in BOOL_LABELS else 'false',
                )
                if field == OBSERVATIONS_FIELD:
                    labels['processed'] = processed[0] if processed[0] in BOOL_LABELS else 'false'
                counter.labels(**labels).inc()
        except Exception:
            logger.warning('event=sync_assignment_metrics phase=emit outcome=dropped')


LATE_UPLOADS = Counter(
    'omi_sync_late_upload_decisions_total',
    'Acknowledged late non-record batch decisions per worker. repeat means no speech survived filtering. '
    'kept_* requires an exact live token prefix or suffix. kept_no_link means neither bound nor stamp_overridden '
    'proved the chosen target. kept_no_proof means the fresh assignment frame check did not cover the line. '
    'Neither label explains retention. The groups cannot yield a repeat rate. '
    'This is not a census of finished recordings.',
    ['result'],
)
_LATE_RESULTS = {
    key: LATE_UPLOADS.labels(result=key)
    for key in (
        'repeat',
        'kept_clock',
        'kept_no_link',
        'kept_multiple_speakers',
        'kept_too_short',
        'kept_no_proof',
        'kept_other',
    )
}


def late_upload_assignment(assign: Callable, entry: dict, binding: Any, parts: Sized) -> Callable:
    if entry.get('late_capture') is not True or binding.record_origin or len(parts) != 1:
        return assign

    def marked(owner_id: str, incoming: dict, **options: Any) -> Any:
        incoming['_batch_late_upload'] = True
        try:
            return assign(owner_id, incoming, **options)
        finally:
            incoming.pop('_batch_late_upload', None)

    return marked


def record_late_upload(result: str | None) -> None:
    try:
        if result in _LATE_RESULTS:
            _LATE_RESULTS[result].inc()
    except Exception:
        logger.warning('event=sync_assignment_metrics phase=emit_late_upload outcome=dropped')


def late_upload_result(segment: dict, live: dict, *, kept: bool, bound: bool, covered: bool) -> str | None:
    """Observe the actual outcome. Never feed a text or timing match back into assignment."""
    if not kept:
        return 'repeat'
    try:
        raw = live['transcript_segments']
        raw_scopes = live['record_landed_units']['scopes']
        if len(raw) > MAX_INCOMING_SEGMENTS or len(raw_scopes) != 1 or len(raw_scopes[0]) > MAX_CHARS:
            return None
        if not landed_units(live) or len(segment['text']) > MAX_CHARS:
            return None
        # Skip earlier uploads. Stop as soon as the live window is too large.
        lines = []
        for line in raw:
            if line.get('speaker_id_scope') == raw_scopes[0]:
                lines.append(line)
                if len(lines) > WINDOW_MAX_SEGMENTS:
                    return None
        if not lines or sum(len(line['text']) for line in lines) > MAX_CHARS:
            return None
        words = segment['text'].split(maxsplit=MAX_TOKENS)
        size = len(words)
        if not 1 <= size <= MAX_TOKENS:
            return None
        reference = []
        for line in lines:
            reference.extend(line['text'].split(maxsplit=MAX_TOKENS - len(reference)))
            if len(reference) > MAX_TOKENS:
                return None
        if words not in (reference[:size], reference[-size:]):
            return None
        if not bound:
            return 'kept_no_link'
        if len({s.get('speaker_id') for s in lines} - {None}) > 1:
            return 'kept_multiple_speakers'
        # Normalize only for filler detection, never for comparing the two passages.
        tokens = {word.strip(punctuation).lower() for word in words}
        tokens.discard('')
        if size < MIN_INCOMING_TOKENS or len(tokens - FILLER_TOKENS) < MIN_SUBSTANTIVE_TOKENS:
            return 'kept_too_short'
        span = incoming_speech_span(segment)
        origin = live['started_at'].timestamp()
        first = live_speech_bounds(lines[0], origin, False)
        last = live_speech_bounds(lines[-1], origin, False)
        if (
            not span
            or not first
            or not last
            or not (
                words == reference[:size]
                and round(abs(span[0] - first[0]) * 1_000_000) <= 100_000
                or words == reference[-size:]
                and round(abs(span[1] - last[1]) * 1_000_000) <= 100_000
            )
        ):
            return 'kept_clock'
        return 'kept_other' if covered else 'kept_no_proof'
    except Exception:
        return None  # A malformed historical row must not prevent sync.
