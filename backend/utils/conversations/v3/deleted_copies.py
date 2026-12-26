"""Deleted speech that another recording of the same device still holds.

One pendant can have two recordings of the same minutes: two connections at once, or a live one and its own copy that
was uploaded later. A deletion cuts only the recordings its conversation was built from (``recording_cuts``), so the
builder made the deleted conversation again from the other one. Here the builder's loads compare the other one with
what the person deleted.

Only time that is surely deleted is left out, and only from the same sound. When a stored value is missing, the speech
is shown. A line that a conversation already shows stays there: its span is among the recording's ``claims``.
``omi-support-ops late-sound show`` brings the speech back at the person's request. It goes with its recording, which is
erased as any other when its owner deletes the last conversation it shows. While a recording has such lines it says so in
``v3_hides_speech``. The field stays, false, when they are shown again: conversations made without them keep the hole.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Iterator, Mapping
from datetime import datetime, timezone
from typing import Any

from config.recorded_time_tolerances import RECORDING_START_SKEW_SECONDS
from database import deleted_intervals as reads
from utils.batch_pipeline.deleted_speech import hiding, marks_around, seconds, start_of, without
from utils.conversations.lifecycle_clocks import utc
from utils.conversations.v3 import metrics
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

Span = tuple[datetime, datetime]
Seconds = tuple[float, float]
# Set on a loaded recording for one pass, never stored.
DELETED = '_v3_deleted_time'
# Stored on a recording by the builder's commit.
HIDES_SPEECH = 'v3_hides_speech'
MALFORMED = (AttributeError, KeyError, TypeError, ValueError)


def find(client: Any, uid: str, recordings: Iterable[dict]) -> None:
    """Note on each recording the deleted time in it. Usually one query without a row."""
    waiting = []
    for row in recordings:
        try:
            if lines := _not_shown_yet(row):
                waiting.append((row, lines, (min(low for low, _ in lines), max(high for _, high in lines))))
        except MALFORMED as error:
            _left_as_it_was(error)
    if not waiting:
        return
    marks = marks_around(client, uid, min(span[0] for *_, span in waiting), max(span[1] for *_, span in waiting))
    for row, lines, span in waiting:
        # A full page may lack the older deletions of a long load. The time of one recording rarely fills it.
        page = marks if len(marks) < reads.MARK_PAGE else marks_around(client, uid, *span)
        try:
            deleted = without(_deleted(client, uid, row, lines, hiding(page, *span)), _claimed(row) or [])
        except MALFORMED as error:
            _left_as_it_was(error)
            continue
        if deleted:
            row[DELETED] = _times(deleted)
            metrics.DELETED_COPIES.inc()


def hides(row: Mapping[str, Any], start: datetime, end: datetime) -> bool:
    """Whether this line is left out: its middle is in deleted time, and no conversation shows it.

    Not a line that a deletion cut from this very recording. It is gone already, and still has to cover its copies.
    """
    if not row.get(DELETED) or _cut(row, start.timestamp(), end.timestamp()):
        return False
    middle = start + (end - start) / 2
    return any(low <= middle < high for low, high in row[DELETED]) and not _shown(
        middle.timestamp(), _claimed(row) or []
    )


def hides_speech(row: Mapping[str, Any]) -> bool:
    return bool(row.get(DELETED)) and any(hides(row, *_times([line])[0]) for line in _lines(row))


def unheard(row: Mapping[str, Any], shown: Iterable[Span]) -> list[Span]:
    """Deleted time that a conversation of this recording does not play: all of it but the lines it shows."""
    deleted = [(low.timestamp(), high.timestamp()) for low, high in row.get(DELETED) or ()]
    return _times(without(deleted, [(low.timestamp(), high.timestamp()) for low, high in shown]))


def planned_claims(card: Mapping[str, Any], rid: str, recordings: Mapping[str, dict]) -> list[dict[str, datetime]]:
    """What a planned conversation claims of this recording.

    A recording that it names without a line of it repeats the others, and is claimed for the whole conversation. But
    not where one of them has deleted time: the next pass would take that for shown and let the deleted words in.
    """
    planned = card.get('_v3_claims', {})
    if rid in planned:
        return planned[rid]
    start, end = card['started_at'], card['finished_at']
    deleted = [
        (low.timestamp(), high.timestamp())
        for rid in card.get('v3_recording_ids') or []
        for low, high in recordings.get(rid, {}).get(DELETED) or ()
    ]
    spans = _times(without([(start.timestamp(), end.timestamp())], deleted)) if deleted else [(start, end)]
    return [{'start': low, 'end': high} for low, high in spans]


def _left_as_it_was(error: Exception) -> None:
    """One odd stored row must not stop everything else of this owner. Its speech is shown, as it was before."""
    logger.warning('event=deleted_copies outcome=unreadable exception_type=%s', type(error).__name__)
    record_fallback(
        component='conversations_v3',
        from_mode='deleted_time_check',
        to_mode='speech_shown',
        reason='malformed_doc',
        outcome='degraded',
        log=logger,
    )


def _not_shown_yet(row: Mapping[str, Any]) -> list[Seconds]:
    """The lines that no conversation shows yet, when they can be compared with a deletion."""
    claimed = _claimed(row)
    # Without a device or a source it may be other sound, and an untrusted clock does not say when it was made.
    if claimed is None or not _known_sound(row):
        return []
    return [(low, high) for low, high in _lines(row) if not _shown((low + high) / 2, claimed)]


def _deleted(client: Any, uid: str, row: dict, lines: list[Seconds], marks: list[dict]) -> list[Seconds]:
    """The time these deletions took away, as far as it surely is the sound of ``row``."""
    if not marks:
        return []
    before = min(start for mark in marks if (start := start_of(mark)) is not None) - RECORDING_START_SKEW_SECONDS
    rows = reads.rows_between(client, uid, *_times([(before, max(before, *(high for _, high in lines)))])[0])
    if len(rows) >= reads.ROW_PAGE:
        # A conversation that still exists may be missing here. Never take its words away.
        return []
    deleted = []
    for mark in marks:
        cuts = list(_cuts(mark, rows))
        if mark.get('has_merged_sources') or mark.get('legal_hold_deferred') or not _of_this_sound(row, mark, cuts):
            continue
        spans = [(start_of(mark), seconds(mark.get('finished_at')))]
        spans += [(seconds(part.get('start')), seconds(part.get('end'))) for _, part in cuts]
        times = [(low, high) for low, high in spans if low is not None and high is not None and low <= high]
        if not any(low < end and high > start for low, high in lines for start, end in times):
            # Only the margin touches it: this is the recording after or before the deleted one.
            continue
        # The deletion took its own lines from a recording it cut, so there is nothing to allow for there.
        margin = 0 if any(cut['id'] == row['id'] for cut, _ in cuts) else RECORDING_START_SKEW_SECONDS
        # Sound recorded after the deletion was not deleted.
        until = seconds(mark.get('deleted_at')) or float('inf')
        deleted += [(low - margin, min(high + margin, until)) for low, high in times]
    gone = {mark['id'] for mark in marks}
    return without(deleted, _kept(client, uid, row, [r for r in rows if r['id'] not in gone])) if deleted else []


def _of_this_sound(row: dict, mark: dict, cuts: list[tuple[dict, dict]]) -> bool:
    """Whether the deletion cut a recording of the same microphone, and no clock in it is in doubt.

    A phone's own microphone has the pendant's device id and records something else: the source tells them apart.
    """
    device = mark.get('client_device_id')
    return (
        (not device or device == row['client_device_id'])
        and any(
            _known_sound(cut) and (cut['source'], cut['client_device_id']) == (row['source'], row['client_device_id'])
            for cut, _ in cuts
        )
        and not any(cut.get('capture_time_trust') == 'untrusted' for cut, _ in cuts)
    )


def _known_sound(recording: Mapping[str, Any]) -> bool:
    return bool(
        recording.get('client_device_id')
        and recording.get('source')
        and recording.get('capture_time_trust') != 'untrusted'
    )


def _cuts(mark: dict, rows: list[dict]) -> Iterator[tuple[dict, dict]]:
    """What the deletion cut, each with its recording. It leaves the mark first: until the cut there is the claim."""
    for recording in rows:
        for parts in (recording.get('deleted_spans'), recording.get('claims')):
            for part in parts if isinstance(parts, list) else ():
                if isinstance(part, dict) and part.get('conversation_id') == mark['id']:
                    yield recording, part


def _kept(client: Any, uid: str, row: dict, rows: list[dict]) -> list[Seconds]:
    """Time that conversations which still exist show from other recordings of this microphone.

    Not their whole time: a conversation around deleted time would let that time back in at the next pass. What they
    show of ``row`` itself is in its own claims.
    """
    cards = [
        (card, low, high)
        for card in rows
        if not card.get('recording')
        and not any(card.get(key) for key in ('deleted', 'discarded', 'sync_merged_into'))
        and (low := seconds(card.get('started_at'))) is not None
        and (high := seconds(card.get('finished_at'))) is not None
    ]
    recordings = {other['id']: other for other in rows if other.get('recording')}
    beyond = [
        (low, high)
        for card, low, high in cards
        if not {row['id'], *recordings}.issuperset(card.get('v3_recording_ids') or [])
    ]
    if beyond:
        # A long conversation can also have a recording from before or after the time read so far.
        time = min(low for low, _ in beyond), max(high for _, high in beyond)
        found = reads.rows_between(client, uid, *_times([time])[0])
        recordings.update({other['id']: other for other in found if other.get('recording')})
    return [part for card, low, high in cards for part in _shown_from_others(card, (low, high), row, recordings)]


def _shown_from_others(card: dict, whole: Seconds, row: dict, recordings: dict[str, dict]) -> list[Seconds]:
    """What this conversation shows from recordings that may be of the same sound as ``row``. Unreadable: all of it."""
    if not card.get('v3_recording_ids'):
        return [whole] if _may_be_same(card, row, 'client_device_id') else []
    parts = []
    for rid in card['v3_recording_ids']:
        if rid == row['id']:
            continue
        other = recordings.get(rid)
        if other is None:
            return [whole]
        if not _may_be_same(other, row, 'client_device_id', 'source'):
            continue
        shown = [
            (seconds(claim.get('start')), seconds(claim.get('end')))
            for claim in other.get('claims') or []
            if claim.get('conversation_id') == card['id']
        ]
        if any(None in part for part in shown):
            return [whole]
        parts += shown
    return parts


def _may_be_same(item: dict, row: dict, *keys: str) -> bool:
    return all(not item.get(key) or item[key] == row[key] for key in keys)


def _claimed(row: Mapping[str, Any]) -> list[Seconds] | None:
    """The time of this recording that conversations show. None when a claim does not say its time."""
    claims = [(utc(claim.get('start')), utc(claim.get('end'))) for claim in row.get('claims') or []]
    known = [(low.timestamp(), high.timestamp()) for low, high in claims if low and high]
    return known if len(known) == len(claims) else None


def _shown(moment: float, claimed: list[Seconds]) -> bool:
    return any(start <= moment <= end for start, end in claimed)


def _lines(row: Mapping[str, Any]) -> Iterator[Seconds]:
    """The recording's lines, but not those a deletion took from this very recording: they are cut already."""
    origin = utc(row.get('started_at')) or utc(row.get('recorded_start'))
    if origin is None:
        return
    for segment in row.get('transcript_segments') or []:
        low = origin.timestamp() + float(segment.get('start') or 0)
        high = max(low, origin.timestamp() + float(segment.get('end') or 0))
        if str(segment.get('text') or '').strip() and not _cut(row, low, high):
            yield low, high


def _cut(row: Mapping[str, Any], low: float, high: float) -> bool:
    return any(low < _moment(cut['end']) and high > _moment(cut['start']) for cut in row.get('deleted_spans') or [])


def _moment(value: Any) -> float:
    moment = utc(value)
    if moment is None:
        raise ValueError('a stored cut without its time')
    return moment.timestamp()


def _times(spans: Iterable[Seconds]) -> list[Span]:
    return [
        (datetime.fromtimestamp(low, timezone.utc), datetime.fromtimestamp(high, timezone.utc))
        for low, high in sorted(spans)
    ]
