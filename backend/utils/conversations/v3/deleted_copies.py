"""Deleted speech that another recording of the same device still holds.

One pendant can have two recordings of the same minutes: two connections at once, or a live one and its own copy that
was uploaded later. A deletion cuts only the recordings its conversation was built from (``recording_cuts``), so the
builder made the deleted conversation again from the other one. Here the builder's loads compare the other one with
what the person deleted.

Only time that is surely deleted is left out, and only from the same sound. When a stored value is missing, the speech
is shown. A line that a conversation already shows stays there: its span is among the recording's ``claims``. One that is
said wholly during a line that stays, stays too: its sound plays there, and a cut could not take it alone. What one pass
has hidden stays hidden until an operator opens the deletion: a mark that is gone, or a later pass that cannot compare
the recording or read what is stored about it, never brings deleted speech back. It comes back only in two cases. A line
arrives later, stays, and covers it: what is left of it in one piece is then no longer than a second, or its middle is
not in deleted time. Or a pass hid it that could not read what is stored, so it could not say which deletion that was,
and nothing proves that deletion any more when somebody has repaired what is stored.

``omi-support-ops late-sound show`` brings the speech back at the person's request for ``TERM`` from the deletion, and
never less than ``LEAST`` from when it was hidden. Then a sweep cuts it out of the recording
(``database/conversations_v3_hidden_speech.py``). It goes earlier only with its recording, which is erased as any other
when its owner deletes the last conversation it shows.
While a recording has such lines it says so in ``v3_hides_speech``. The field stays, false, afterwards: conversations
made without them keep the hole.
"""

from __future__ import annotations

import logging
import re
import zlib
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Iterator, Mapping
from datetime import datetime, timedelta, timezone
from operator import itemgetter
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
# Deleted time and the mark of its deletion.
Deletion = tuple[float, float, dict]
# What was deleted in the time of a recording, and what other recordings still show of that.
Found = tuple[list[Deletion], list[Seconds]]
# Set on a loaded recording for one pass, never stored: the deleted time in it, the same by deletion, and the lines that
# are left out. And that what an earlier pass stored about its hidden lines could not be read.
DELETED = '_v3_deleted_time'
DELETIONS = '_v3_deletions'
HIDDEN = '_v3_hidden'
UNREAD = '_v3_hidden_unread'
# Set on a recording that this pass compared with the deletions. Without it nobody knows that nothing is hidden.
COMPARED = '_v3_deletions_compared'
# Stored on a recording by the builder's commit: that it has hidden lines, when they were said, a code for each of them,
# when the first of them was hidden, and when somebody has to look at them again: at the end of the first, or earlier.
HIDES_SPEECH = 'v3_hides_speech'
HIDDEN_SPANS = 'v3_hidden_spans'
HIDDEN_LINES = 'v3_hidden_lines'
HIDDEN_SINCE = 'v3_hidden_since'
HIDDEN_UNTIL = 'v3_hidden_until'
# The last pass could not read the others and hid what it could not judge. So another one has to come before a term ends.
HIDDEN_UNREAD = 'v3_hidden_unread'
# No hidden speech waits, or not any more.
NOTHING_HIDDEN = {HIDDEN_SPANS: [], HIDDEN_LINES: '', HIDDEN_SINCE: None, HIDDEN_UNTIL: None, HIDDEN_UNREAD: False}
# Go has the same two terms (``backend-go/internal/adapters/sessionstore/hidden_speech.go``). Hidden speech is gone 30 days
# after it was hidden: the four days in between are for whatever delays its end, and for somebody to look at that.
TERM = timedelta(days=26)
LEAST = timedelta(days=14)
# When what stops the end, or the erasure after it, is asked about again.
LATER = timedelta(days=1)
# In a stored hidden span and in its cut: the deletions that hid it.
DELETED_BY = 'deleted_by'
# There, a deletion that nobody can name. It was not opened, as far as anybody knows.
UNKNOWN = ''
# In a stored hidden span and in its cut: when its lines can no longer be brought back.
UNTIL = 'until'
# In ``deleted_spans``, where a deletion has its conversation: hidden time that nobody asked for before its term ended.
TERM_CUT = 'hidden_speech_term'
# Hidden lines with a shorter pause between them, and no line that stays in it, are one stored span.
PAUSE_SECONDS = 60
# A line may begin or end this much outside the lines around it and is still said during them.
EDGE_SECONDS = 1
# Stored times are rounded, and a line can have no length.
TICK_SECONDS = 0.001
MALFORMED = (AttributeError, KeyError, TypeError, ValueError)
CODES = re.compile('(?:[0-9a-f]{8})*')


def find(client: Any, uid: str, recordings: Iterable[dict]) -> None:
    """Note on each recording the deleted time in it. Usually one query without a row."""
    waiting = []
    for row in recordings:
        row[COMPARED] = True
        try:
            if lines := _not_shown_yet(row):
                waiting.append((row, lines, (min(low for low, _ in lines), max(high for _, high in lines))))
        except MALFORMED as error:
            _left_as_it_was(error)
            if _hid_before(row):
                row[UNREAD] = True
    if not waiting:
        return
    marks = marks_around(client, uid, min(span[0] for *_, span in waiting), max(span[1] for *_, span in waiting))
    for row, lines, span in waiting:
        # A full page may lack the older deletions of a long load. The time of one recording rarely fills it.
        page = marks if len(marks) < reads.MARK_PAGE else marks_around(client, uid, *span)
        looks: list[Found] = []
        try:
            looks.append(_deleted(client, uid, row, lines, hiding(page, *span)))
        except MALFORMED as error:
            _left_as_it_was(error)
        try:
            looks.append(_hidden_before(client, uid, row, page))
        except MALFORMED as error:
            looks.append(_stays_hidden(row, lines, error))
        claimed = _claimed(row) or []
        deletions = [
            (*part, mark)
            for found, kept in looks
            for low, high, mark in found
            for part in without([(low, high)], [*kept, *claimed])
        ]
        if deletions:
            row[DELETIONS] = deletions
            row[DELETED] = _times((low, high) for low, high, _ in deletions)
            row[HIDDEN] = _hidden(row, lines, claimed, looks)
            metrics.DELETED_COPIES.inc()


def _hidden(row: Mapping[str, Any], lines: list[Seconds], claimed: list[Seconds], looks: list[Found]) -> set[Seconds]:
    """The lines that are left out: those with the middle in deleted time, and with it the rest that nothing else shows.

    Two people can speak at once. A line that stays then covers a part of a deleted one, and the next pass finds that
    part among the claims, so it must not count. Of a line that an earlier pass hid only the rest is asked about: its
    stored span is no more than that.
    """
    codes = _codes(row)
    deleted = [([(low, high) for low, high, _ in found], kept) for found, kept in looks]
    hidden = {
        line
        for line in lines
        if any(_within(sum(line) / 2, times) for times, _ in deleted) or codes and _code(*line) in codes
    }
    while hidden:
        staying = [*claimed, *(line for line in _lines(row) if line not in hidden)]
        shown = [(times, _union([*staying, *kept])) for times, kept in deleted]
        covered = {line for line in hidden if not any(_rest_is_within(line, around, times) for times, around in shown)}
        if not covered:
            break
        # They stay too, and another line can be said during them.
        hidden -= covered
    return hidden


def _within(moment: float, times: Iterable[Seconds]) -> bool:
    return any(low <= moment < high for low, high in times)


def _union(spans: Iterable[Seconds]) -> list[Seconds]:
    whole: list[Seconds] = []
    for low, high in sorted(spans):
        if whole and low <= whole[-1][1]:
            whole[-1] = (whole[-1][0], max(whole[-1][1], high))
        else:
            whole.append((low, high))
    return whole


def _rest_is_within(line: Seconds, shown: list[Seconds], deleted: list[Seconds]) -> bool:
    """Whether the longest part of a line that ``shown`` leaves is in deleted time."""
    low, high = line
    near = shown[bisect_left(shown, low, key=itemgetter(1)) : bisect_right(shown, high, key=itemgetter(0))]
    if low == high:
        return not near and _within(low, deleted)
    first, last = max(without([line], near), key=lambda part: part[1] - part[0], default=(low, low))
    return last - first > min(EDGE_SECONDS, (high - low) / 2) and _within((first + last) / 2, deleted)


def _hidden_before(client: Any, uid: str, row: dict, marks: list[dict]) -> Found:
    """The time that an earlier pass hid, by each deletion that nobody has opened since. One whose mark is gone was not
    opened, as far as anybody knows. What other recordings show of that time since then changes nothing."""
    spans = row.get(HIDDEN_SPANS) or []
    known = {mark['id']: mark for mark in marks}
    known.update(reads.marks_named(client, uid, [mark_id for mark_id in hidden_by(row) if mark_id not in known]))
    if _hid_before(row) and not (spans and _whole_codes(row)):
        raise ValueError('hidden speech without its parts or its lines')
    before = []
    for span in spans:
        first, last = _part(span)
        for mark in (known.get(mark_id, {'id': mark_id}) for mark_id in _named(span) or [UNKNOWN]):
            # A stored span can be of several deletions, each with a time of its own.
            low, high = first, last
            if (start := start_of(mark)) is not None:
                low = max(low, start - RECORDING_START_SKEW_SECONDS)
            if (end := seconds(mark.get('finished_at'))) is not None:
                high = min(high, end + RECORDING_START_SKEW_SECONDS)
            if mark.get('late_sound_shown_at') is None and low < high:
                before.append((low, high, mark))
    return before, []


def _part(span: Mapping[str, Any]) -> Seconds:
    """The time of a stored hidden span. An error when that or the end of its wait is not known."""
    first, last = _moment(span['start']), _moment(span['end'])
    if first >= last or utc(span[UNTIL]) is None:
        raise ValueError('hidden speech without its time')
    return first, last


def _named(span: Mapping[str, Any]) -> list[str]:
    """The deletions of a stored hidden span. An error when one of them is no name."""
    names = span[DELETED_BY] or []
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        raise ValueError('hidden speech of an unknown deletion')
    return names


def _hid_before(row: Mapping[str, Any]) -> bool:
    return bool(row.get(HIDES_SPEECH) or row.get(HIDDEN_SPANS))


def _stays_hidden(row: dict, lines: list[Seconds], error: Exception) -> Found:
    """What an earlier pass hid when that cannot be read: the lines that have a code, or all that nothing shows when no
    line has one."""
    if not _hid_before(row):
        _left_as_it_was(error)
        return [], []
    _left_as_it_was(error, 'speech_hidden')
    row[UNREAD] = True
    codes = _whole_codes(row)
    hidden = [line for line in lines if _code(*line) in codes] or lines
    return [(low - TICK_SECONDS, high + TICK_SECONDS, {'id': UNKNOWN}) for low, high in hidden], []


def hides(row: Mapping[str, Any], start: datetime, end: datetime) -> bool:
    """Whether this line is left out (``_hidden``).

    Not a line that a deletion cut from this very recording. It is gone already, and still has to cover its copies.
    """
    return (start.timestamp(), end.timestamp()) in row.get(HIDDEN, ())


def left_out(row: Mapping[str, Any], start: datetime, end: datetime) -> bool:
    """A hidden line, or one that the end of its term cut. The copy that another recording has of it is judged alone."""
    return hides(row, start, end) or any(
        start.timestamp() < _moment(cut['end']) and end.timestamp() > _moment(cut['start'])
        for cut in term_cut_already(row)
    )


def cut_by_owner(row: Mapping[str, Any]) -> list[Any]:
    """Its cuts, but not the end of a term: that says nothing about the same words in another recording."""
    return [
        cut
        for cut in row.get('deleted_spans') or ()
        if not (isinstance(cut, Mapping) and cut.get('conversation_id') == TERM_CUT)
    ]


def hides_speech(row: Mapping[str, Any]) -> bool:
    return bool(row.get(HIDDEN) or row.get(UNREAD))


def _code(low: float, high: float) -> str:
    return f'{zlib.crc32(f"{low:.3f} {high:.3f}".encode()):08x}'


def _codes(row: Mapping[str, Any]) -> set[str]:
    known = row.get(HIDDEN_LINES)
    return {known[at : at + 8] for at in range(0, len(known), 8)} if isinstance(known, str) else set()


def _whole_codes(row: Mapping[str, Any]) -> set[str]:
    """The same, or none when they are damaged."""
    known = row.get(HIDDEN_LINES)
    return _codes(row) if isinstance(known, str) and CODES.fullmatch(known) else set()


def _hidden_lines(row: Mapping[str, Any], now: datetime) -> list[tuple[float, float, datetime | None]]:
    """The recording's lines in order, each with the end of its wait, or None when it is not hidden.

    A line that an earlier pass hid keeps its end: it must not wait longer because other speech was hidden later. The
    codes tell it from a new line in a pause that a stored span has in it. Its own span is the first to end of those it
    touches: no span touches a line that stays longer (``_hidden_time``).
    """
    codes = _codes(row)
    before = [(_moment(span['start']), _moment(span['end']), utc(span[UNTIL])) for span in row.get(HIDDEN_SPANS) or []]

    def ends(low: float, high: float) -> datetime:
        touched = [end for first, last, end in before if end is not None and first < high and last > low]
        if touched and _code(low, high) in codes:
            return min(touched)
        times = [seconds(mark.get('deleted_at')) for *part, mark in row[DELETIONS] if part[0] < high and part[1] > low]
        last = max((at for at in times if at is not None), default=now.timestamp())
        return max(datetime.fromtimestamp(last, timezone.utc) + TERM, now + LEAST)

    return [(low, high, ends(low, high) if (low, high) in row[HIDDEN] else None) for low, high in sorted(_lines(row))]


def _hidden_time(
    row: Mapping[str, Any], lines: list[tuple[float, float, datetime | None]], until: datetime
) -> list[Seconds]:
    """The hidden lines whose wait ends at ``until``, as few spans.

    A cut takes every line that it touches, so no span touches a line that stays longer. Those that end earlier are gone
    by then. A pause between two lines is a part only when all of it is deleted: other speech can still arrive there.
    """
    spans: list[Seconds] = []
    staying: list[Seconds] = []
    deleted = [(low.timestamp(), high.timestamp()) for low, high in row.get(DELETED) or ()]
    apart, stays_until = True, float('-inf')
    for low, high, end in lines:
        if end is not None and end < until:
            continue
        if end != until:
            staying.append((low - TICK_SECONDS, high + TICK_SECONDS))
            apart, stays_until = True, max(stays_until, high)
            continue
        if high - low < TICK_SECONDS:
            low, high = low - TICK_SECONDS, high + TICK_SECONDS
        if (
            apart
            or stays_until > spans[-1][1]
            or low - spans[-1][1] >= PAUSE_SECONDS
            or low > spans[-1][1]
            and without([(spans[-1][1], low)], deleted)
        ):
            spans.append((low, high))
            apart = False
        else:
            spans[-1] = (spans[-1][0], max(spans[-1][1], high))
    return without(spans, staying)


def hidden_by(row: Mapping[str, Any]) -> list[str]:
    """The deletions that hid the stored hidden speech of a recording, as far as they have a name."""
    return sorted({mark for span in row.get(HIDDEN_SPANS) or [] for mark in _named(span)} - {UNKNOWN})


def all_named(row: Mapping[str, Any]) -> bool:
    """Whether it is known which deletions hid each stored hidden span, and which lines it hides. When the builder cannot
    tell that, it hides new speech too, and the end of the term must not take it."""
    spans = row.get(HIDDEN_SPANS) or []
    named = all(_named(span) and UNKNOWN not in _named(span) for span in spans)
    return named and bool(_whole_codes(row) if spans else not row.get(HIDES_SPEECH))


def term_cut_already(row: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Its cuts that are the end of a term."""
    return [cut for cut in row.get('deleted_spans') or [] if cut.get('conversation_id') == TERM_CUT]


def ended_from_to(row: Mapping[str, Any]) -> Seconds:
    """From the start of the first hidden time to the end of the last, whether or not its term has cut it."""
    spans = [*(row.get(HIDDEN_SPANS) or []), *term_cut_already(row)]
    return min(_moment(span['start']) for span in spans), max(_moment(span['end']) for span in spans)


def term_cuts(row: Mapping[str, Any], now: datetime) -> tuple[list[dict[str, Any]], list[Mapping[str, Any]]]:
    """What the end of the term cuts out now, and the hidden spans that still wait for theirs.

    Not the time that a conversation shows: a builder without this rule may have shown it since.
    """
    claimed = _claimed(row)
    if claimed is None:
        raise ValueError('a claim without its time')
    spans = row.get(HIDDEN_SPANS) or []
    parts = [_part(span) for span in spans]
    left = [span for span in spans if _moment(span[UNTIL]) > now.timestamp()]
    cuts = [
        {'conversation_id': TERM_CUT, 'start': low, 'end': high, **{key: span[key] for key in (DELETED_BY, UNTIL)}}
        for span, part in zip(spans, parts)
        if span not in left
        for low, high in _times(without([part], claimed))
    ]
    return cuts, left


def look_at_empty(row: Mapping[str, Any], claims: list[Any], now: datetime | None = None) -> dict[str, Any]:
    """What a writer adds that changes only what a recording shows (``claims``). What a term cut is still stored, and a
    recording that shows nothing is erased for that. So somebody has to look, also when it showed something until now, or
    when another recording shows its last hidden part, which was opened."""
    if claims or not term_cut_already(row):
        return {}
    return _look_soon(row, now or datetime.now(timezone.utc))


def _look_soon(row: Mapping[str, Any], now: datetime) -> dict[str, Any]:
    return {HIDDEN_UNTIL: min(utc(row.get(HIDDEN_UNTIL)) or now + LATER, now + LATER)}


def stored(row: Mapping[str, Any], claims: list[Any], now: datetime, *, whole: bool = True) -> dict[str, Any]:
    """What the builder's commit writes on a recording about its hidden speech. ``claims`` is what it shows then.

    Without ``whole`` the pass showed one conversation only, as one that a person opened, or it is not at its end. Speech
    that was hidden because nobody could judge it still waits for a whole pass then.
    """

    def took(low: float, high: float) -> set[str]:
        return {mark['id'] for start, end, mark in row.get(DELETIONS) or () if start < high and end > low}

    def hid(start: datetime, end: datetime, until: datetime) -> list[str]:
        low, high = start.timestamp(), end.timestamp()
        # A line that stays can part a hidden line. The part after the deleted time has the deletion of its line.
        return sorted(
            took(low, high)
            or set[str]().union(
                *(
                    took(first - TICK_SECONDS, last + TICK_SECONDS)
                    for first, last, ends in lines
                    if ends == until and first - TICK_SECONDS < high and last + TICK_SECONDS > low
                )
            )
        )

    if row.get(UNREAD) or _hid_before(row) and COMPARED not in row:
        # Somebody can still repair what is stored. The sweep looks at it soon, and says so if it cannot read it either.
        known = _whole_codes(row)
        codes = {*known, *(_code(*line) for line in row.get(HIDDEN, ()))} if known else known
        return {
            HIDES_SPEECH: True,
            **({HIDDEN_LINES: ''.join(sorted(codes))} if codes else {}),
            **_look_soon(row, now),
            HIDDEN_UNREAD: True,
        }
    owed = bool(row.get(HIDDEN_UNREAD)) and not whole
    look = _look_soon(row, now) if owed else look_at_empty(row, claims, now)
    until = look.get(HIDDEN_UNTIL) or utc(row.get(HIDDEN_UNTIL))
    if not hides_speech(row):
        if HIDES_SPEECH not in row:
            return {}
        nothing: dict[str, Any] = {HIDES_SPEECH: False, **NOTHING_HIDDEN}
        if look:
            nothing.update({HIDDEN_SINCE: row.get(HIDDEN_SINCE), HIDDEN_UNREAD: owed, **look})
        elif not row[HIDES_SPEECH]:
            # A look that is due can have been set since this pass began.
            del nothing[HIDDEN_UNTIL], nothing[HIDDEN_SINCE]
        return nothing
    lines = _hidden_lines(row, now)
    ends = sorted({end for *_, end in lines if end is not None})
    spans = sorted((*_times([span])[0], end) for end in ends for span in _hidden_time(row, lines, end))
    return {
        HIDES_SPEECH: True,
        HIDDEN_SPANS: [
            {'start': low, 'end': high, DELETED_BY: hid(low, high, end), UNTIL: end} for low, high, end in spans
        ],
        HIDDEN_LINES: ''.join(sorted({_code(low, high) for low, high, end in lines if end is not None})),
        HIDDEN_SINCE: utc(row.get(HIDDEN_SINCE)) or now,
        HIDDEN_UNTIL: min(ends[0], until or ends[0]),
        HIDDEN_UNREAD: owed,
    }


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


def _left_as_it_was(error: Exception, speech: str = 'speech_shown') -> None:
    """One odd stored row must not stop everything else of this owner. Its speech is as it was before: shown, or hidden
    already."""
    logger.warning('event=deleted_copies outcome=unreadable exception_type=%s', type(error).__name__)
    record_fallback(
        component='conversations_v3',
        from_mode='deleted_time_check',
        to_mode=speech,
        reason='malformed_doc',
        outcome='degraded',
        log=logger,
    )


def _not_shown_yet(row: Mapping[str, Any]) -> list[Seconds]:
    """The lines that no conversation shows whole, when they can be compared with a deletion or were hidden before."""
    claimed = _claimed(row)
    if (claimed is None or not _known_sound(row)) and not _hid_before(row):
        return []
    if _hid_before(row) and _origin(row) is None:
        raise ValueError('hidden speech of a recording without its start')
    shown, always = _union(claimed or []), [(float('-inf'), float('inf'))]
    return [line for line in _lines(row) if _rest_is_within(line, shown, always)]


def _deleted(client: Any, uid: str, row: dict, lines: list[Seconds], marks: list[dict]) -> Found:
    """The time that each of these deletions took away, as far as it surely is the sound of ``row``."""
    if not marks or _claimed(row) is None or not _known_sound(row):
        # Without a device or a source it may be other sound, and an untrusted clock does not say when it was made.
        return [], []
    before = min(start for mark in marks if (start := start_of(mark)) is not None) - RECORDING_START_SKEW_SECONDS
    rows = reads.rows_between(client, uid, *_times([(before, max(before, *(high for _, high in lines)))])[0])
    if len(rows) >= reads.ROW_PAGE:
        # A conversation that still exists may be missing here. Never take its words away.
        return [], []
    deleted: list[Deletion] = []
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
        deleted += [(low - margin, min(high + margin, until), mark) for low, high in times]
    if not deleted:
        return [], []
    gone = {mark['id'] for mark in marks}
    return deleted, _kept(client, uid, row, [r for r in rows if r['id'] not in gone])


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


def _origin(row: Mapping[str, Any]) -> datetime | None:
    return utc(row.get('started_at')) or utc(row.get('recorded_start'))


def _lines(row: Mapping[str, Any]) -> Iterator[Seconds]:
    """The recording's lines, but not those a deletion took from this very recording: they are cut already. To the
    microsecond as the builder has them (``outline``)."""
    origin = _origin(row)
    if origin is None:
        return
    for segment in row.get('transcript_segments') or []:
        begin = float(segment.get('start') or 0)
        low = (origin + timedelta(seconds=begin)).timestamp()
        high = (origin + timedelta(seconds=max(begin, float(segment.get('end') or 0)))).timestamp()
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
