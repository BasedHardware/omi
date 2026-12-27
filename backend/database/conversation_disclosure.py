"""Readable transcript intervals at the boundary between internal recordings and people."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
import math
from typing import Any

from google.api_core.exceptions import GoogleAPICallError, RetryError

from database import conversation_tombstones
from models.pre_pairing_quarantine import is_pre_pairing_quarantined

# The title of the row a Finish without speech leaves (utils/conversations/v3/silent_finish.py).
NO_SPEECH_TITLE = 'No speech detected'
TRANSCRIPT_UNAVAILABLE_TITLE = 'Transcript unavailable'
TRANSCRIPT_UNAVAILABLE_OVERVIEW = 'We couldn’t transcribe this recording.'


@dataclass(frozen=True)
class Disclosure:
    row: dict[str, Any] | None
    incomplete: bool = False


def _instant(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if not isinstance(value, datetime):
        raise ValueError('Missing recording clock')
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _offset(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError('Invalid offset')
    return float(value)


def _interval(segment, *, point_limit: float | None = None) -> tuple[float, float]:
    if not isinstance(segment, Mapping):
        raise ValueError('Missing segment')
    start, end = _offset(segment.get('start')), _offset(segment.get('end'))
    if point_limit is not None and 0 < start == end < point_limit:
        return start, end
    if not 0 <= start < end:
        raise ValueError('Invalid segment range')
    return start, end


def transcript_fits_card(segments: object, duration: float) -> bool:
    """Only for a fully authorized card. STT can timestamp a word at a single interior instant."""
    if not isinstance(segments, list) or not segments:
        return False
    try:
        return all(_interval(segment, point_limit=duration)[1] <= duration for segment in segments)
    except (ValueError, OverflowError):
        return False


def recorded_no_speech(row: Mapping[str, Any]) -> bool:
    """The untouched row of a Finish without speech: no lines, that title and no other notes.

    Any other card with no lines has lost them, to a repeat of deleted speech or to a transcript that
    could not be read, and its notes may still retell them.
    """
    notes = row.get('structured')
    return (
        row.get('transcript_segments') == []
        and isinstance(notes, Mapping)
        and notes.get('title') == NO_SPEECH_TITLE
        and not any(value for key, value in notes.items() if key not in ('title', 'emoji', 'category'))
        and not row.get('apps_results')
    )


def is_unavailable_notice(row: Mapping[str, Any]) -> bool:
    """A source also carries the receipt. Its ordinary capture view stays unchanged."""
    if 'v3_transcript_unavailable' not in row and 'v3_transcript_unavailable_revision' not in row:
        return False
    return not (
        row.get('recording') is True
        and not row.get('v3_derived')
        and not row.get('v3_recording_ids')
        and not row.get('terminal_no_derived_effects')
    )


def unavailable_card(row: Mapping[str, Any], source: Mapping[str, Any]) -> bool:
    """Only a fixed explanation of a still-current upload can stand in for missing lines.

    The caller checks the live source, deletion markers and exact reciprocal claim.
    Never let the explanation carry generated or user-provided notes.
    """
    revision = row.get('v3_transcript_unavailable_revision')
    seal = source.get('record_sealed_at')
    notes = row.get('structured')
    return (
        row.get('v3_derived') is True
        and not row.get('recording')
        and row.get('manual_end') is True
        and 'v3_native_manual_binding' not in row
        and row.get('terminal_no_derived_effects') is True
        and row.get('transcript_segments') == []
        and isinstance(notes, Mapping)
        and notes.get('title') == TRANSCRIPT_UNAVAILABLE_TITLE
        and notes.get('overview') == TRANSCRIPT_UNAVAILABLE_OVERVIEW
        and not any(value for key, value in notes.items() if key not in ('title', 'overview'))
        and not any(
            row.get(key)
            for key in (
                'apps_results',
                'user_title',
                'user_overview',
                'live_summary',
                'v3_live_summary',
                'v3_unopened',
                'deferred',
                'processing_deferred',
                'v3_notes_written',
                'summary_completed_at',
            )
        )
        and type(revision) is int
        and revision > 0
        and all(
            type(source.get(key)) is int and source[key] == revision
            for key in ('record_upload_revision', 'v3_transcript_unavailable_revision')
        )
        and all(
            item.get('v3_transcript_unavailable') is True
            and item.get('status') == 'completed'
            and not is_pre_pairing_quarantined(item)
            and not any(
                item.get(key)
                for key in (
                    'is_locked',
                    'discarded',
                    'deleted',
                    'deleted_spans',
                    'v3_audio_erased',
                    'v3_audio_purge_pending',
                    'pre_pairing_quarantine_hold',
                    'sync_merged_into',
                    'sync_merged_from',
                )
            )
            for item in (source, row)
        )
        and source.get('recording') is True
        and 'v3_native_manual_ready_revision' not in source
        and source.get('record_lane_owner') == 'batch_live_v1'
        and source.get('record_audio_closed') is True
        and (type(seal) is int or type(seal) is float)
        and math.isfinite(seal)
        and seal > 0
        and not any(
            source.get(key)
            for key in (
                'v3_manual_end',
                'has_content',
                'record_audio_partial',
                'record_upload_failed',
                'record_upload_sessions',
            )
        )
    )


def disclose(uid: str, row: dict[str, Any] | None, *, capture: bool = False, strict: bool = False) -> Disclosure:
    """Only for output. Never feed a reduced recording back into a writer or projection.

    ``strict`` raises a failed read instead of hiding the row.
    """
    if not row or row.get('deleted') or row.get('v3_audio_erased') or is_pre_pairing_quarantined(row):
        return Disclosure(None)
    spans = row.get('deleted_spans', [])
    # Pending alone is normal at End. A capture still checks deletion intent,
    # purge state and deleted intervals before admitting a late projection.
    pending = bool(row.get('v3_pending')) and not capture
    claims = []
    if row.get('recording') or pending:
        if row.get('v3_audio_purge_pending'):
            return Disclosure(None, True)
        # Delete intent precedes removal of the claim and publication of deleted_spans.
        claims = row.get('claims', [])
        if not isinstance(claims, list):
            return Disclosure(None, True)
        for claim in claims:
            cid = claim.get('conversation_id') if isinstance(claim, Mapping) else None
            if not isinstance(cid, str) or not cid or '/' in cid:
                return Disclosure(None, True)
            try:
                deleted = conversation_tombstones.is_deleted(uid, cid)
            except (GoogleAPICallError, RetryError, TimeoutError):
                if strict:
                    raise
                return Disclosure(None, True)
            if deleted:
                return Disclosure(None, True)
        # A pending projection without stable ownership cannot certify a surviving interval.
        if pending and not claims:
            return Disclosure(None, True)
    if spans == [] and not pending:
        return Disclosure(row)
    return project_intervals(row, spans, claims=claims if pending else None)


def project_intervals(row: dict[str, Any], spans: object, *, claims: list[dict[str, Any]] | None = None) -> Disclosure:
    """Filter a decoded transcript after the reader has verified deletion intent on every claim."""
    pending = claims is not None
    if not isinstance(spans, list) or not isinstance(row.get('transcript_segments'), list):
        return Disclosure(None, True)
    try:
        origin = _instant(row.get('started_at') or row.get('recorded_start'))

        def bounds(interval):
            return tuple((_instant(interval[key]) - origin).total_seconds() for key in ('start', 'end'))

        active = [bounds(c) for c in claims] if claims is not None else []
        removed = [bounds(s) for s in spans]
    except (TypeError, KeyError, ValueError, OverflowError):
        return Disclosure(None, True)
    if any(end <= start for start, end in removed + active):
        return Disclosure(None, True)

    # A segment spanning the cut has no trustworthy word boundary. The same is true
    # for summaries, alternate transcripts, corrections, media and other unscoped data.
    kept = []
    incomplete = False
    for segment in row['transcript_segments']:
        try:
            start, end = _interval(segment)
        except (ValueError, OverflowError):
            incomplete = True
            continue
        if any(start < right and end > left for left, right in removed):
            continue
        if pending and not any(left <= start < end <= right for left, right in active):
            incomplete = True
            continue
        kept.append({k: segment[k] for k in ('id', 'start', 'end', 'text', 'speaker', 'is_user') if k in segment})
    if not kept:
        return Disclosure(None, incomplete)
    safe = {k: row[k] for k in ('id', 'recording', 'started_at', 'created_at', 'finished_at', 'status') if k in row}
    return Disclosure({**safe, 'transcript_segments': kept}, incomplete)
