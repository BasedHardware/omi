"""Readable transcript intervals at the boundary between internal recordings and people."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
import math
from typing import Any

from google.api_core.exceptions import GoogleAPICallError, RetryError

from database import conversation_tombstones
from models.pre_pairing_quarantine import is_pre_pairing_quarantined, utc_datetime
from utils.observability.fallback import record_fallback

# The title of the row a Finish without speech leaves (utils/conversations/v3/silent_finish.py).
NO_SPEECH_TITLE = 'No speech detected'
# On a conversation: the deletions whose words are proven to be in none of its text (conversations_v3_beside_deletion).
CLEAN_OF = 'v3_clean_of_deletions'
# On a conversation: when it last became clean of one. What was written about it until then can quote the words
# (backend-go/internal/adapters/reviewstore/beside_deletion.go).
CLEANED_AT = 'v3_cleaned_at'
# On a conversation: when its repeated deleted lines were said that the recording has no room to mark. A builder pass can
# bring those back, so the reader cuts them and withholds title and summary.
UNMARKED = 'v3_beside_unmarked'
MARKS_BESIDE = (CLEAN_OF, CLEANED_AT, UNMARKED)  # what the reader needs of a conversation beside a deletion
# On another recording of that conversation: what it heard in the deleted time. No builder pass reads it again.
UNREAD = 'v3_beside_deleted_spans'
# On a recording: deleted lines inside time another conversation owns, which no deleted span covers
# (conversations_v3_unread_lines).
UNREAD_LINES = 'v3_deleted_lines'
# On a deletion marker: the conversations whose notes wait until that deletion has erased everything.
WAITING_NOTES = 'v3_notes_beside'
# On a deletion marker: the conversations beside the deleted one still have to be looked at, all or those ``left``.
UNCHECKED = 'v3_beside_unchecked'


class UndecodedLines(list[Any]):
    """The empty transcript of a row whose stored lines could not be decoded. Which lines it holds is not known."""


def unmarked_lines(row: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The entries of ``UNMARKED`` that say which lines they mean: by id, by a time of a named deletion, or both.

    One that says neither hides nothing. The living words of the conversation must not go with it. A time is a stored
    timestamp, as the writer puts it there. Text is none, so that this reader and Go's cannot read it differently.
    """
    stored = row.get(UNMARKED)
    if stored is None:
        return []
    marks = stored if isinstance(stored, list) else [None]
    found = []
    for mark in marks:
        if not isinstance(mark, dict):
            continue
        ids = mark['ids'] if isinstance(mark.get('ids'), list) else []
        named = (
            {'ids': known} if (known := [one for one in ids if isinstance(one, str) and one and '/' not in one]) else {}
        )
        gone = mark.get('conversation_id')
        whose = {'conversation_id': str(gone)}
        start, end = (
            utc_datetime(at) if isinstance(at := mark.get(key), datetime) else None for key in ('start', 'end')
        )
        known = bool(named) or isinstance(gone, str) and bool(gone) and '/' not in gone
        if known and start is not None and end is not None and start < end:
            said = {'text': mark['text']} if named and mark.get('text') else {}
            found.append({**whose, **named, 'start': start, 'end': end, **said})
        elif named:
            found.append({**whose, **named})
    if len(found) < len(marks):
        record_fallback(component='other', from_mode='mark', to_mode='shown', reason='other', outcome='degraded')
    return found


@dataclass(frozen=True)
class Disclosure:
    row: dict[str, Any] | None
    incomplete: bool = False


def instant(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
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


# What is left of a line once the card it lies on was reduced.
LINE_FIELDS = ('id', 'start', 'end', 'text', 'speaker', 'is_user')


def project_intervals(
    row: dict[str, Any], spans: object, *, claims: list[dict[str, Any]] | None = None, points: bool = False
) -> Disclosure:
    """Filter a decoded transcript after the reader has verified deletion intent on every claim.

    With ``points`` a word at a single instant stays, too, if that lies inside a claim and outside every cut.
    """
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
            start, end = _interval(segment, point_limit=math.inf if points else None)
        except (ValueError, OverflowError):
            incomplete = True
            continue
        point = start == end
        if any(start < right and end > left or point and start in (left, right) for left, right in removed):
            continue
        held = (left < start < right if point else left <= start and end <= right for left, right in active)
        if pending and not any(held):
            incomplete = True
            continue
        kept.append({k: segment[k] for k in LINE_FIELDS if k in segment})
    if not kept:
        return Disclosure(None, incomplete)
    safe = {k: row[k] for k in ('id', 'recording', 'started_at', 'created_at', 'finished_at', 'status') if k in row}
    return Disclosure({**safe, 'transcript_segments': kept}, incomplete)
