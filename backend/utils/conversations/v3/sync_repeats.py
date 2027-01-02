"""Hide the repeat of speech a device-sync line shares with the live transcript.

The v3 projection hides it when it builds a conversation. ``as_served`` hides it on a legacy read.

A pendant keeps a safety copy of what it streams. When the live session drops, the copy syncs in later and
is transcribed a second time with different line breaks, so its lines straddle, cut short or extend the live
lines that already hold the same words. Intake dedupe keeps nearly all of it: whole-batch targeting cuts audio
only on strong proof, merge dedupe needs an identical tokenisation of eight or more tokens, lineage dedupe needs
capture proof and a live window covering every word, and ``outline.stretches`` drops another recording's line
only when it is 0.92 similar as a whole. The copy then shows beside the live lines it repeats.

``hide`` compares each device-sync line (``sync:`` scopes, or ``final:batch:`` segments from a device-sync
upload identified by recording metadata so live ``batch_live_v1`` / ``batch_sync_v1`` captures are never
treated as sync copies) with the projection's other covering lines by multi-token phrases (weighted so
spaced words require 3 words and unspaced CJK/Thai/Hangul/Lao/Khmer/Myanmar scripts tokenize per character
cluster including combining marks ``\\p{M}`` and require 4 characters), in recorded time: a phrase counts only
against the same phrase of another line at most ``WINDOW`` away (word times are spread evenly over each
line's span). A repeat is a run of at least ``_MIN_REPEAT_WEIGHT`` (6 spaced words or 12 unspaced characters)
of the line's tokens that continues token by token through the other lines (from the end of one into the start
of the next): two phrases from unrelated sentences never join into one. What is left of the line is kept when
it is a run of at least ``_MIN_KEPT_WEIGHT`` (3 spaced words or 5 unspaced characters; speech only the copy
heard) and hidden with the repeat when it is only a cut-off fragment at a line break. Each phrase of another
line accounts for one repeat, nearest first and in time order, so a sentence said again after the live stream
dropped stays. A sync recording's clock can run tens of seconds off the live one and drift: its instants are
first corrected by the offset its anchor phrases agree on (``sync_offset``), else left as they are.

Only what the conversation shows changes. A hidden line stays in the projection, marked ``HIDDEN``, and a trimmed
line keeps its segment id and recorded span with shorter text, so grouping, ownership, audio claims and playback
pieces are exactly as without this rule; ``planner.build`` leaves hidden lines out of the transcript. Stored
recording segments are never changed: ``CONVERSATIONS_V3_SYNC_REPEAT_DEDUPE=off`` shows every line again on the
next projection.
"""

import bisect
import unicodedata
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Mapping, Optional

import regex

from config.refactor_modes import default_on
from utils.conversations.v3 import sync_offset

SYNC_REPEAT_DEDUPE_ENV = 'CONVERSATIONS_V3_SYNC_REPEAT_DEDUPE'
SYNC_SCOPE = 'sync:'
BATCH_SCOPE = 'final:batch:'
BATCH_CONVERSATION_SCOPE = 'final:batch:conversation:'
RECORD_LANE_OWNERS = frozenset({'batch_live_v1', 'batch_sync_v1'})
# Lines that never cover a sync line: other sync copies, and speech moved over from a legacy conversation
# (not known to be an independent capture).
NOT_COVERING = (SYNC_SCOPE, 'legacy-conversation:')
# How far apart in recorded time one phrase of the two captures may sit. The incident's two clocks differed by
# under 3 s; the even spread of words over a line adds a few seconds on a long line. A repeat said more than
# this after the speech it repeats is never matched to it.
WINDOW = timedelta(seconds=10)
# Six words, counting a contraction as one (twelve characters in unspaced scripts): two people can say a common
# five-word phrase ("I don't know what to") or short CJK/Thai greeting seconds apart, while a re-transcribed
# copy repeats whole clauses.
MIN_REPEAT_WORDS = 6
MIN_KEPT_WORDS = 3
_MIN_PHRASE_TOKENS = 3
_MIN_PHRASE_WEIGHT = 4
_SPACED_WEIGHT = 2
_UNSPACED_WEIGHT = 1
_MIN_REPEAT_WEIGHT = MIN_REPEAT_WORDS * _SPACED_WEIGHT
_MIN_KEPT_WEIGHT = MIN_KEPT_WORDS * _SPACED_WEIGHT - 1
_UNSPACED_SCRIPTS = (
    r'\p{scx=Han}\p{scx=Hiragana}\p{scx=Katakana}\p{scx=Hangul}' r'\p{scx=Thai}\p{scx=Lao}\p{scx=Khmer}\p{scx=Myanmar}'
)
# Each unspaced-script letter (plus any combining marks so Thai/Lao tone & vowel marks stay bound) is one token;
# spaced scripts keep word runs with contractions.
WORD = regex.compile(
    rf'(?V1)[\p{{L}}&&[{_UNSPACED_SCRIPTS}]]\p{{M}}*'
    rf'|[\p{{L}}\p{{M}}\p{{N}}--[{_UNSPACED_SCRIPTS}]]+'
    rf"(?:['’][\p{{L}}\p{{M}}\p{{N}}--[{_UNSPACED_SCRIPTS}]]+)*"
)
_UNSPACED_CHAR = regex.compile(rf'(?V1)^[\p{{L}}&&[{_UNSPACED_SCRIPTS}]]')
_CUT = ' … '


def enabled() -> bool:
    """Default on (ops kill switch): off shows every sync line on the next projection."""
    return default_on(SYNC_REPEAT_DEDUPE_ENV)


def _scope(segment: Mapping[str, Any]) -> str:
    return str(segment.get('speaker_id_scope') or '')


def _is_batch_unit_scope(scope: str) -> bool:
    return scope.startswith(BATCH_SCOPE) and not scope.startswith(BATCH_CONVERSATION_SCOPE)


def _is_record_lane(recording: Mapping[str, Any]) -> bool:
    return (
        recording.get('record_lane_owner') in RECORD_LANE_OWNERS
        or bool(recording.get('server_batch_only'))
        or recording.get('server_batch_audio_start') is not None
    )


def _is_batch_sync_recording(recording: Mapping[str, Any]) -> bool:
    """True when ``recording`` is a device-sync upload landed via the batch lane, never a live Listen capture."""
    if _is_record_lane(recording):
        return False
    if recording.get('sync_live_target') is False:
        return True
    revision = recording.get('sync_content_revision')
    if type(revision) is int and revision > 0 and not recording.get('sync_live_target'):
        return True
    # A streaming live row (no record_lane_owner) that absorbed a batch-lane sync upload holds both its own
    # non-batch live segments and the merged ``final:batch:`` segments.
    return bool(
        recording.get('sync_live_target')
        and any(not _is_batch_unit_scope(_scope(s)) for s in recording.get('transcript_segments') or ())
    )


# Kept only for one pass over a fixed set of recording objects. Never put this on a recording:
# its transcript can change between passes, including when a live target absorbs a sync upload.
BatchCache = dict[int, bool]


def _batch_sync(recording: Mapping[str, Any], batch_cache: BatchCache | None) -> bool:
    if batch_cache is None:
        return _is_batch_sync_recording(recording)
    key = id(recording)
    if key not in batch_cache:
        batch_cache[key] = _is_batch_sync_recording(recording)
    return batch_cache[key]


def is_sync(
    segment: Mapping[str, Any], recording: Optional[Mapping[str, Any]] = None, *, batch_cache: BatchCache | None = None
) -> bool:
    scope = _scope(segment)
    if scope.startswith(SYNC_SCOPE):
        return True
    return _is_batch_unit_scope(scope) and recording is not None and _batch_sync(recording, batch_cache)


def has_sync(recording: Mapping[str, Any], *, batch_cache: BatchCache | None = None) -> bool:
    """Classify the batch lane once. A live target can require scanning every line to decide it."""
    batch = False
    for segment in recording['transcript_segments']:
        if isinstance(segment, dict):
            scope = _scope(segment)
            if scope.startswith(SYNC_SCOPE):
                return True
            batch = batch or _is_batch_unit_scope(scope)
    return batch and _batch_sync(recording, batch_cache)


def covers(
    segment: Mapping[str, Any], recording: Optional[Mapping[str, Any]] = None, *, batch_cache: BatchCache | None = None
) -> bool:
    return not is_sync(segment, recording, batch_cache=batch_cache) and not _scope(segment).startswith(NOT_COVERING)


# Set on a projection line whose words another capture already shows: kept for grouping, ownership and audio,
# left out of the transcript.
HIDDEN = '_sync_repeat_hidden'
_SPENT = '_sync_repeat_spent'
# Lines of one sync recording this close together are read as one stream: a copy that splits a sentence into short
# lines repeats it as a whole (``word_pieces`` joins one stream's pieces across the same pause).
STREAM_GAP = timedelta(seconds=3)


def _token_weight(token: str) -> int:
    return _UNSPACED_WEIGHT if not token.isascii() and _UNSPACED_CHAR.match(token) else _SPACED_WEIGHT


def _phrase_end(weights: list[int], position: int) -> Optional[int]:
    """End index of the phrase starting at ``position``, or None when too few tokens remain."""
    n = len(weights)
    if position + _MIN_PHRASE_TOKENS > n:
        return None
    end = position + _MIN_PHRASE_TOKENS
    total = sum(weights[position:end])
    while total < _MIN_PHRASE_WEIGHT and end < n:
        total += weights[end]
        end += 1
    return end if total >= _MIN_PHRASE_WEIGHT else None


def _timed_phrases(
    start: datetime, end: datetime, tokens: list[str], weights: Optional[list[int]] = None
) -> list[tuple[tuple[str, ...], float]]:
    """Each phrase with the estimated instant (epoch seconds) of its first token."""
    origin, span = start.timestamp(), (end - start).total_seconds()
    step = span / len(tokens) if tokens else 0.0
    if weights is None:
        weights = [_token_weight(token) for token in tokens]
    phrases: list[tuple[tuple[str, ...], float]] = []
    for i in range(len(tokens)):
        stop = _phrase_end(weights, i)
        if stop is None:
            break
        phrases.append((tuple(tokens[i:stop]), origin + step * (i + 0.5)))
    return phrases


def _tokens(text: str) -> list[str]:
    return [unicodedata.normalize('NFC', match.group()).casefold() for match in WORD.finditer(text or '')]


class Cover:
    """A line that may hold a sync line's words: its recorded span, its length and its timed phrases."""

    __slots__ = ('start', 'end', 'size', 'phrases', 'tokens')

    def __init__(self, start: datetime, end: datetime, text: str):
        self.start, self.end = start, end
        tokens = self.tokens = _tokens(text)
        self.size = len(tokens)
        weights = [_token_weight(token) for token in tokens]
        # (phrase, instant of its first word, word position); ``hide`` indexes them by phrase and instant.
        self.phrases = [
            (phrase, at, position) for position, (phrase, at) in enumerate(_timed_phrases(start, end, tokens, weights))
        ]


def _runs(flags: list[bool], value: bool) -> list[tuple[int, int]]:
    """``[start, stop)`` index runs where ``flags`` equals ``value``."""
    runs, begin = [], None
    for index, flag in enumerate([*flags, not value]):
        if flag == value and begin is None:
            begin = index
        elif flag != value and begin is not None:
            runs.append((begin, index))
            begin = None
    return runs


def _trimmed(line: dict, words: list[Any], kept: list[tuple[int, int]]) -> dict:
    """``line`` showing only the ``kept`` word runs. Its segment id and recorded span stay as stored."""
    text = line['text']
    pieces = []
    for begin, stop in kept:
        left, right = words[begin].start(), words[stop - 1].end()
        limit = words[stop].start() if stop < len(words) else len(text)
        while right < limit and not text[right].isspace() and unicodedata.category(text[right]) not in ('Ps', 'Pi'):
            right += 1  # closing punctuation of the last kept word, stopping before the next word or opener
        pieces.append(text[left:right])
    shown = _CUT.join(pieces)
    return {**line, 'text': shown, 'segment': dict(line['segment'], text=shown)}


def trim_to_words(line, words, kept):
    runs = _runs(kept, True)
    return _trimmed(line, words, runs) if runs else {**line, HIDDEN: True}


class _Occurrence:
    """One phrase of one covering line: where it is, and whether a repeat has already been matched to it."""

    __slots__ = ('at', 'word', 'spent')

    def __init__(self, at: float, word: tuple[int, int]):
        self.at, self.word, self.spent = at, word, False


class _Index:
    """Every covering phrase by phrase and instant, so a lookup reads only its own ``WINDOW`` of recorded time."""

    def __init__(self, covering: list[Cover]):
        found: dict[tuple[str, ...], list[_Occurrence]] = {}
        for order, cover in enumerate(covering):
            for phrase, at, position in cover.phrases:
                found.setdefault(phrase, []).append(_Occurrence(at, (order, position)))
        self.occurrences = {phrase: sorted(items, key=lambda o: o.at) for phrase, items in found.items()}
        self.instants = {phrase: [o.at for o in items] for phrase, items in self.occurrences.items()}
        self.sizes = [cover.size for cover in covering]

    def after(self, word: tuple[int, int]) -> tuple[int, int]:
        """The covering word that follows ``word``: the next word of its line, else the next line's first."""
        order, position = word
        return (order, position + 1) if position + 1 < self.sizes[order] else (order + 1, 0)

    def match(self, phrase, at: float, taken: set, follows) -> Optional[_Occurrence]:
        """The unspent occurrence of ``phrase`` within ``WINDOW`` of ``at`` (not ``taken`` by this stream) that
        continues the previous phrase's match (starting at ``follows``), else the nearest."""
        instants = self.instants.get(phrase)
        if not instants:
            return None
        window = WINDOW.total_seconds()
        items = self.occurrences[phrase]
        best, best_rank = None, None
        for index in range(bisect.bisect_left(instants, at - window), bisect.bisect_right(instants, at + window)):
            occurrence = items[index]
            if occurrence.spent or id(occurrence) in taken:
                continue
            rank = (occurrence.word != follows, abs(occurrence.at - at))
            if best_rank is None or rank < best_rank:
                best, best_rank = occurrence, rank
        return best


def _streams(lines: list[dict]) -> list[list[dict]]:
    """Sync lines in recorded order, grouped into runs of one recording with pauses of at most ``STREAM_GAP``.

    Another recording's lines in between do not break a run (two copies can overlap in time). An already-hidden
    line does break a visible run in its own recording so it can spend its phrases before the next visible run.
    Runs are processed in the order they start."""
    streams: list[list[dict]] = []
    last: dict[str, list[dict]] = {}
    for line in lines:
        key = line.get('conversation_id', '')
        stream = last.get(key)
        if (
            stream is not None
            and bool(line.get(_SPENT)) == bool(stream[-1].get(_SPENT))
            and line['start'] - stream[-1]['end'] <= STREAM_GAP
        ):
            stream.append(line)
        else:
            stream = [line]
            streams.append(stream)
            last[key] = stream
    return streams


def _timed_tokens(stream: list[dict]) -> tuple[list[str], list[float]]:
    """The stream's words in order, each with its estimated instant (epoch seconds, spread evenly over its line)."""
    tokens: list[str] = []
    times: list[float] = []
    for line in stream:
        mine = _tokens(line['text'])
        origin, span = line['start'].timestamp(), (line['end'] - line['start']).total_seconds()
        tokens.extend(mine)
        times.extend(origin + span / len(mine) * (i + 0.5) for i in range(len(mine)))
    return tokens, times


def _shifts(streams: list[list[dict]], covering: list[Cover]) -> dict[str, Any]:
    """Per sync recording, its clock offset against the covering lines (``sync_offset``), where anchors agree."""
    index = sync_offset.covering_index(
        (c.start.timestamp(), c.tokens, (c.end - c.start).total_seconds() / c.size) for c in covering if c.size
    )
    by_recording: dict[str, list[tuple[list[str], list[float]]]] = {}
    for stream in streams:
        by_recording.setdefault(stream[0].get('conversation_id', ''), []).append(_timed_tokens(stream))
    found = {key: sync_offset.agreeing(sync_offset.anchors(timed, index)) for key, timed in by_recording.items()}
    return {key: sync_offset.shift(kept) for key, kept in found.items() if kept}


def _repeated(
    stream: list[dict], index: _Index, quiet: bool, shift=None
) -> tuple[list[tuple[int, Any]], list[bool], list[int]]:
    """Per word of ``stream`` (its lines' words in order): whether it is part of a repeat; spends what it repeats.
    ``shift`` maps a word's instant to its recording's clock offset against the covering lines."""
    words = [(owner, match) for owner, line in enumerate(stream) for match in WORD.finditer(line['text'])]
    tokens, times = _timed_tokens(stream)
    weights = [_token_weight(token) for token in tokens]
    if shift is not None:
        times = [at + shift(at) for at in times]
    taken: set = set()
    matched: list[tuple[int, int, _Occurrence]] = []
    aligned: list[Optional[tuple[int, int]]] = [None] * len(tokens)  # the covering word each word repeats
    follows = None
    for position in range(len(tokens)):
        stop = _phrase_end(weights, position)
        if stop is None:
            break
        found = index.match(tuple(tokens[position:stop]), times[position], taken, follows)
        follows = None
        if found is None:
            continue
        taken.add(id(found))
        matched.append((position, stop - position, found))
        order, start = found.word
        follows = (order, start + 1)  # a phrase lies inside one covering line
        for offset in range(stop - position):
            if aligned[position + offset] is None:
                aligned[position + offset] = (order, start + offset)
    # A repeat is a chain of words that follow one another in the covering lines too.
    repeated = [False] * len(tokens)
    begin = 0
    for at in range(1, len(tokens) + 1):
        previous = aligned[at - 1]
        current = aligned[at] if at < len(tokens) else None
        if previous is not None and current is not None and index.after(previous) == current:
            continue
        if previous is not None and sum(weights[begin:at]) >= _MIN_REPEAT_WEIGHT:
            repeated[begin:at] = [True] * (at - begin)
        begin = at
    for position, size, occurrence in matched:
        if quiet or all(repeated[position : position + size]):
            occurrence.spent = True  # this occurrence is accounted for
    return words, repeated, weights


def hide(
    lines: list[dict],
    covering: Iterable[Cover],
    *,
    spent: Iterable[dict] = (),
    report: Optional[dict] = None,
    recordings: Optional[Mapping[str, Any]] = None,
    batch_cache: BatchCache | None = None,
) -> list[dict]:
    """``lines`` with each sync line's repeat of other lines hidden: the line marked ``HIDDEN`` when nothing new
    is left, else its text trimmed to the new words.

    ``lines`` are ``outline.stretches`` lines (recorded ``start``/``end``, ``text``, ``segment``). ``covering``
    are the non-sync lines the projection keeps, and the ones it hides for a deleted span (a deleted live line
    does not bring its sync copy back). Consecutive lines of one sync recording are matched as one stream
    (``STREAM_GAP``): a copy split into short lines still repeats the sentence it splits, and new words that run
    across a line break are kept together. ``spent`` are sync lines the projection already hides (an exact
    duplicate, a deleted span): in time order with ``lines``, they use up every phrase they match, however short,
    and are not returned, so a later genuine repeat is not taken for their copy. ``report`` counts ``hidden`` and
    ``trimmed`` lines. Each phrase lookup reads only its own ``WINDOW`` (``_Index``).
    """

    if batch_cache is None:
        batch_cache = {}

    def line_is_sync(line: Mapping[str, Any]) -> bool:
        recording = recordings.get(line.get('conversation_id', '')) if recordings else None
        return is_sync(line['segment'], recording, batch_cache=batch_cache)

    # The outline passes a lazy iterable so live-only stretches never tokenize covering lines.
    if not any(line_is_sync(line) for line in lines):
        return lines
    covering = sorted(covering, key=lambda c: c.start)
    if not covering:
        return lines
    index = _Index(covering)
    pending: list[dict[str, Any]] = [*lines, *({**line, _SPENT: True} for line in spent)]
    pending.sort(key=lambda l: (l['start'], l.get('conversation_id', '')))
    shown: dict[int, dict] = {}
    streams = _streams([line for line in pending if line_is_sync(line)])
    shifts = _shifts(streams, covering)
    for stream in streams:
        quiet = bool(stream[0].get(_SPENT))
        words, repeated, weights = _repeated(stream, index, quiet, shifts.get(stream[0].get('conversation_id', '')))
        if quiet or not any(repeated):
            continue
        # New words are kept when they make a run of MIN_KEPT_WORDS in the stream, across line breaks too.
        kept = [False] * len(words)
        for begin, stop in _runs(repeated, False):
            if sum(weights[begin:stop]) >= _MIN_KEPT_WEIGHT:
                kept[begin:stop] = [True] * (stop - begin)
        positions: list[list[int]] = [[] for _ in stream]
        for position, (owner, _) in enumerate(words):
            positions[owner].append(position)
        for owner, line in enumerate(stream):
            mine = positions[owner]
            if not any(repeated[position] for position in mine):
                continue
            runs = _runs([kept[position] for position in mine], True)
            if report is not None:
                key = 'trimmed' if runs else 'hidden'
                report[key] = report.get(key, 0) + 1
            own = [words[position][1] for position in mine]
            shown[id(line)] = _trimmed(line, own, runs) if runs else {**line, HIDDEN: True}
    return [shown.get(id(line), line) for line in pending if not line.get(_SPENT)]


def _utc(value: Any) -> Optional[datetime]:
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _deleted_covering(recordings: Mapping[str, Any], paired: Mapping[str, Any], batch_cache: BatchCache) -> list[Cover]:
    """Covering segments the user deleted from their recording: absent from ``lines``, still covering any copy."""
    out: list[Cover] = []
    for rid, rec in recordings.items():
        if rid in paired or not isinstance(rec, Mapping):
            continue
        raw_spans = rec.get('deleted_spans') or ()
        if not raw_spans:
            continue
        rec_origin = _utc(rec.get('started_at')) or _utc(rec.get('recorded_start'))
        if rec_origin is None:
            continue
        spans = [
            (s, e)
            for span in raw_spans
            if isinstance(span, Mapping)
            and (s := _utc(span.get('start'))) is not None
            and (e := _utc(span.get('end'))) is not None
        ]
        if not spans:
            continue
        for seg in rec.get('transcript_segments') or ():
            if not isinstance(seg, Mapping) or not covers(seg, rec, batch_cache=batch_cache):
                continue
            text = str(seg.get('text') or '').strip()
            if not text:
                continue
            start_off = float(seg.get('start') or 0)
            end_off = max(float(seg.get('end') or 0), start_off)
            start = rec_origin + timedelta(seconds=start_off)
            end = rec_origin + timedelta(seconds=end_off)
            if any(start < s_end and end > s_start for s_start, s_end in spans):
                out.append(Cover(start, end, text))
    return out


def stored_segments(
    existing: Mapping[str, Any],
    lines: list[dict],
    recordings: Mapping[str, Any],
    *,
    batch_cache: BatchCache | None = None,
) -> list[dict]:
    """A finished conversation's stored segments (a copy), with each sync line it stored whole hidden again or
    trimmed against the covering lines of this conversation's own window (``lines``) and any covering segments the
    user deleted from their recording (``deleted_spans``).

    A sync copy that lands before the capture it repeats is stored whole; the finished conversation then keeps the
    stored variant (``planner.present_in``), so the repeat showed once the covering capture joined. Only a stored
    line that is still exactly its recording's text (never a user edit or a collapsed loop) and is no paired receipt
    copy is judged, and it can only shrink or hide, never grow. Segment ids, recorded spans, claims, pieces and the
    recordings are unchanged. Off (``SYNC_REPEAT_DEDUPE_ENV``) keeps every stored line as stored."""
    segments = deepcopy(existing.get('transcript_segments') or [])
    origin = _utc(existing.get('started_at'))
    if not enabled() or origin is None:
        return segments
    from utils.conversations.v3 import receipt_copy

    if batch_cache is None:
        batch_cache = {}
    paired = receipt_copy.paired_sources(recordings.values())
    rids = {
        line['conversation_id']
        for line in lines
        if is_sync(line['segment'], recordings.get(line['conversation_id']), batch_cache=batch_cache)
    } - set(paired)
    if not rids:
        return segments
    whole = {
        s['id']: (rid, s.get('text'))
        for rid in rids
        for s in (recordings.get(rid) or {}).get('transcript_segments') or []
        if s.get('id') and is_sync(s, recordings.get(rid), batch_cache=batch_cache)
    }
    candidates = [
        (index, s)
        for index, s in enumerate(segments)
        if s.get('id') in whole
        and s.get('text') == whole[s['id']][1]
        and isinstance(s.get('start'), (int, float))
        and isinstance(s.get('end'), (int, float))
    ]
    covering = [
        Cover(line['start'], line['end'], line['text'])
        for line in lines
        if covers(line['segment'], recordings.get(line['conversation_id']), batch_cache=batch_cache)
        and line['conversation_id'] not in paired
    ]
    covering.extend(_deleted_covering(recordings, paired, batch_cache))
    if not candidates or not covering:
        return segments
    stored = [
        {'start': origin + timedelta(seconds=s['start']), 'end': origin + timedelta(seconds=max(s['end'], s['start'])),
         'text': s['text'], 'segment': s, 'conversation_id': whole[s['id']][0]}
        for _, s in candidates
    ]  # fmt: skip
    judged = {
        line['segment']['id']: line for line in hide(stored, covering, recordings=recordings, batch_cache=batch_cache)
    }
    hidden, shrunk = set(), {}
    for index, s in candidates:
        line = judged[s['id']]
        if line.get(HIDDEN):
            hidden.add(index)
        elif len(_tokens(line['text'])) < len(_tokens(s['text'])):
            shrunk[index] = line['text']
    return [dict(s, text=shrunk[i]) if i in shrunk else s for i, s in enumerate(segments) if i not in hidden]


def as_served(row: dict[str, Any]) -> dict[str, Any]:
    """``row`` as a legacy detail or list read shows it: each sync line's repeat of its live lines hidden or trimmed.

    Owners whose app predates v3 read the stored row itself, so nothing else hides the copy there. Returns ``row``
    unchanged when it is a v3 conversation (``planner.build`` already did this) or holds no sync line beside a live
    one. Nothing is stored; every shown line keeps its id and times, which is what clients rename and edit by."""
    segments = row.get('transcript_segments')
    if not isinstance(segments, list) or row.get('v3_derived') or row.get('recording') or not enabled():
        return row
    scopes = {_scope(s) for s in segments if isinstance(s, Mapping)}
    synced = {scope for scope in scopes if scope.startswith(SYNC_SCOPE) or _is_batch_unit_scope(scope)}
    if not synced or all(scope in synced or scope.startswith(NOT_COVERING) for scope in scopes):
        return row
    origin = _utc(row.get('started_at'))
    if origin is None:
        return row
    lines: list[dict[str, Any]] = [
        {
            'start': origin + timedelta(seconds=s['start']),
            'end': origin + timedelta(seconds=max(s['end'], s['start'])),
            'text': s['text'],
            'segment': s,
            'conversation_id': row.get('id', ''),
            'index': index,
        }
        for index, s in enumerate(segments)
        if isinstance(s, Mapping)
        and s.get('text')
        and isinstance(s.get('start'), (int, float))
        and isinstance(s.get('end'), (int, float))
    ]
    batch_cache: BatchCache = {}
    covering = [
        Cover(line['start'], line['end'], line['text'])
        for line in lines
        if covers(line['segment'], row, batch_cache=batch_cache)
    ]
    report: dict[str, int] = {}
    judged = {
        line['index']: line
        for line in hide(lines, covering, report=report, recordings={row.get('id', ''): row}, batch_cache=batch_cache)
    }
    if not report:
        return row
    shown = [
        judged[index]['segment'] if index in judged else segment
        for index, segment in enumerate(segments)
        if not (index in judged and judged[index].get(HIDDEN))
    ]
    return {**row, 'transcript_segments': shown}
