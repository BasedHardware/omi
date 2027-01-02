"""Readable transcript intervals at the boundary between internal recordings and people."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
from typing import Any

from prometheus_client import Counter
from google.api_core.exceptions import GoogleAPICallError, RetryError

from database import conversation_tombstones
from database.recording_cuts import SEND_BLOCKED
from models.pre_pairing_quarantine import is_pre_pairing_quarantined

# The title of the row a Finish without speech leaves (utils/conversations/v3/silent_finish.py).
NO_SPEECH_TITLE = 'No speech detected'


ERASURE_FIELDS = ('is_deleted', 'v3_owner_deleted', 'v3_recording_text_erased', 'v3_text_erased')
WITHDRAWAL_FIELDS = (*ERASURE_FIELDS, 'v3_audio_erased', 'v3_audio_purge_pending')


def withdrawn(row: Mapping[str, Any]) -> bool:
    return any(row.get(field) for field in WITHDRAWAL_FIELDS)


@dataclass(frozen=True)
class Disclosure:
    row: dict[str, Any] | None
    incomplete: bool = False
    ranges: tuple = ()


def instant(value):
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


def cut_windows(row, *, playback=False):
    """Both range lists use the absolute recording clock. Invalid input is never an empty selection."""
    result = []
    for name in ('deleted_spans', SEND_BLOCKED):
        spans = row.get(name, [])
        if not isinstance(spans, list):
            raise ValueError('Invalid recording intervals')
        for span in spans:
            if not isinstance(span, Mapping):
                raise ValueError('Invalid recording interval')
            start, end = instant(span.get('start')), instant(span.get('end'))
            if start > end or (playback and name == 'deleted_spans' and start == end):
                raise ValueError('Invalid recording interval bounds')
            # A single-instant claim is one tick of the Firestore clock.
            result.append((start, end if end > start else start + timedelta(microseconds=1)))
    return result


DECISIONS = Counter('omi_recording_interval_decisions_total', 'Recording interval decisions', ['result'])


def subtract(ranges, protected):
    """Half-open subtraction, on the absolute recording clock."""
    for start, end in protected:
        if start > end:
            raise ValueError('Invalid claim')
        if start < end:
            ranges = [(x, y) for a, b in ranges for x, y in ((a, min(b, start)), (max(a, end), b)) if x < y]
    return ranges


def _bounded(claim):
    return claim.get('start') is not None and claim.get('end') is not None


def own_windows(row, cid):
    if not row.get('claims') or not (row.get('deleted_spans') or row.get(SEND_BLOCKED)):
        return cut_windows(row)
    protected = [
        (instant(c.get('start')), instant(c.get('end')))
        for c in row['claims']
        if isinstance(c, Mapping) and c.get('conversation_id') == cid and _bounded(c)
    ]
    return protected_windows(row, protected, applied=True)


def protected_windows(row, protected, *, applied=False):
    ranges = cut_windows(row)
    n = len(row.get('deleted_spans', [])) if applied else 0
    if subtract(ranges[:n], protected) != ranges[:n]:
        DECISIONS.labels('applied_overlap').inc()
    remaining = subtract(ranges[n:], protected)
    if remaining != ranges[n:]:
        DECISIONS.labels('claim_overlap').inc()
    return ranges[:n] + remaining


def disclose(uid: str, row: dict[str, Any] | None, *, capture: bool = False, strict: bool = False) -> Disclosure:
    """Only for output. Never feed a reduced recording back into a writer or projection.

    ``strict`` raises a failed read instead of hiding the row.
    """
    if not row or row.get('deleted') or withdrawn(row) or is_pre_pairing_quarantined(row):
        return Disclosure(None)
    try:
        spans = cut_windows(row)
        protected, marked = [], []
    except (ValueError, OverflowError):
        return Disclosure(None, True)
    # Pending alone is normal at End. A capture still checks deletion intent,
    # purge state and deleted intervals before admitting a late projection.
    pending = bool(row.get('v3_pending')) and not capture
    claims = []
    if row.get('recording') or pending or row.get('claims'):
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
                if row.get('recording') or pending:
                    return Disclosure(None, True)
                marked.append(claim)
            elif spans and not pending and _bounded(claim):
                protected.append(claim)
        # A pending projection without stable ownership cannot certify a surviving interval.
        if pending and not claims:
            return Disclosure(None, True)
    try:
        if protected:
            spans = protected_windows(
                row, [(instant(c.get('start')), instant(c.get('end'))) for c in protected], applied=True
            )
        spans.extend((instant(c.get('start')), instant(c.get('end'))) for c in marked)
    except (ValueError, OverflowError):
        return Disclosure(None, True)
    if not spans and not pending:
        return Disclosure(row)
    visible = project_intervals(row, [dict(start=a, end=b) for a, b in spans], claims=claims if pending else None)
    return Disclosure(visible.row, visible.incomplete, tuple(spans))


def project_intervals(
    row: dict[str, Any], spans: object, *, claims: list[dict[str, Any]] | None = None, translations=False
) -> Disclosure:
    """Filter a decoded transcript after the reader has verified deletion intent on every claim."""
    pending = claims is not None
    if not isinstance(spans, list) or not isinstance(row.get('transcript_segments'), list):
        return Disclosure(None, True)
    try:
        origin = instant(row.get('started_at') or row.get('recorded_start'))

        def bounds(interval):
            return tuple((instant(interval[key]) - origin).total_seconds() for key in ('start', 'end'))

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
            if segment.get('audio_alignment') == 'unplaced':
                raise ValueError('Unplaced segment')
        except (ValueError, OverflowError):
            incomplete = True
            continue
        if any(start < right and end > left for left, right in removed):
            continue
        if pending and not any(left <= start < end <= right for left, right in active):
            incomplete = True
            continue
        fields = ('id', 'start', 'end', 'text', 'speaker', 'is_user') + (('translations',) if translations else ())
        kept.append({k: segment[k] for k in fields if k in segment})
    if not kept:
        return Disclosure(None, incomplete)
    safe = {k: row[k] for k in ('id', 'recording', 'started_at', 'created_at', 'finished_at', 'status') if k in row}
    return Disclosure({**safe, 'transcript_segments': kept}, incomplete)
