"""A conversation plays all the saved sound of its own time, and plays each moment once.

``planner.build`` gives a conversation the sound of the recordings that own its words, between their first and last
word. One device often has two recordings of the same time: the live stream, and the phone's own copy that lands later.
The words may be the copy's while only the live recording has saved sound, so the conversation shows its words and is
silent, or plays the few seconds around the live recording's own words. When both have sound, both are played.

``settle`` runs over the planned rows of one pass and changes only their sound (``recording_pieces``, ``audio_files``).
Words, claims and boundaries stay as planned:

- **Lend.** Where a conversation owns words of a device but plays none of its sound, it plays another recording of that
  device that it already names. A moment that belongs to another conversation, to words nobody placed yet or to a
  deleted conversation on ANY recording of the device is never lent, also when the pass did not load that recording
  (``nearby``). ``store.release_claims`` deletes what a conversation plays with the conversation, lent sound included.
- **Return.** Lent sound is not owned. Once a moment of it belongs to something else, the conversation stops playing it
  there, and ``planner`` lets the new owner play it.
- **Once.** Two recordings of one device that cover the same moment play once: the phone's copy first, as the live
  stream can lose packets, then the live recording where the copy has nothing.

Recordings whose clock is not their own (imported, untrusted) are left alone. Overlaps and holes under ``MIN_SECONDS``
stay as they are: the two clocks do not agree better than that.
"""

from datetime import datetime, timezone
from functools import cached_property
import logging
from uuid import NAMESPACE_URL, uuid5

from google.api_core.exceptions import GoogleAPICallError

from config.conversations_v3 import card_sound_enabled
from database.audio_timeline import chunk_span_bounds
from database.batch_account_authority_schema import recording_policy_denies
from database.conversations_v3_nearby import nearby
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from utils.conversations.v3 import planner
from utils.conversations.v3.outline import playback_origin, utc
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

MIN_SECONDS = 1.0
_LINE = object()
TOUCHING = 0.002  # lent and cut pieces are rounded to the millisecond
_UNUSABLE = ('deleted', 'discarded', 'imported', 'sync_merged_into', 'v3_audio_erased', 'v3_audio_purge_pending')


def settle(uid, rows, recordings, lines=()):
    """``rows`` with their sound settled. ``lines`` are the pass's planned lines, for speech no row claims yet."""
    if not card_sound_enabled():
        return rows
    settled, taken = [], _Taken(uid, rows, recordings, lines)
    for row in rows:
        try:
            settled.append(_settled(row, recordings, taken) or row)
        except (ArithmeticError, AttributeError, KeyError, TypeError, ValueError):
            # Malformed stored audio metadata: the conversation keeps the sound the planner gave it.
            settled.append(row)
            _degraded('malformed')
    return settled


def _degraded(reason):
    record_fallback(
        component='conversations_v3',
        from_mode='card_sound',
        to_mode='planner_sound',
        reason=reason,
        outcome='degraded',
        log=logger,
    )


def _settled(row, recordings, taken):
    ids = row.get('v3_recording_ids') or ()
    named = [rid for rid in ids if rid in recordings]
    if row.get('deleted') or not row.get('_v3_claims') or len(named) < 2:
        return None
    devices = {}
    for rid in named:
        if device := _device(recordings[rid]):
            devices.setdefault(device, []).append(rid)
    stored, lent = planner.nonoverlapping_pieces(row.get('recording_pieces') or []), []
    pieces = [part for piece in stored for part in taken.kept(row, piece)]
    for (device, *_), rids in devices.items():
        if len(rids) < 2:
            continue
        rids.sort(key=lambda rid: (recordings[rid].get('sync_live_target') is not False, rid))
        files = {(rid, af['id']): _Sound(af, recordings[rid]) for rid in rids for af in _files(recordings[rid])}
        heard = _heard(pieces, files, rids)
        holes = _minus(_words(row['_v3_claims'], rids), [span for spans in heard.values() for span in spans])
        known = {key: sound for key, sound in files.items() if sound.known}
        # A named recording that did not load may hold a deleted span, so nothing is lent without it.
        if len(named) == len(ids) and any(_common(holes, sound.saved) for sound in known.values()):
            holes = _minus(holes, taken.from_others(row, device, holes[0][0], holes[-1][1]))
            if any(_common(holes, sound.saved) for sound in known.values()):
                holes = _minus(holes, taken.unloaded(device, holes[0][0], holes[-1][1]))
            for (rid, fid), sound in known.items():
                for span in _common(holes, sound.saved):
                    lent.append(sound.piece(rid, fid, span))
                    heard.setdefault((rid, fid), []).append(span)
                    holes = _minus(holes, [span])
        pieces = [part for piece in pieces for part in _once(piece, files, heard)]
    if not lent and pieces == (row.get('recording_pieces') or []):
        return None
    pieces = _ordered([*pieces, *lent], named, recordings)
    return {**row, 'recording_pieces': pieces, 'audio_files': _listed(row, pieces, recordings)}


class _Taken:
    """The moments of each device that belong to something: a conversation, words nobody placed yet, a deletion."""

    def __init__(self, uid, rows, recordings, lines):
        self.uid, self.rows, self.recordings, self.lines = uid, rows, recordings, lines

    @cached_property
    def moments(self):
        """(owner, recording, start, end) of every such moment, by device. A recording that can't lend counts too."""
        moments = {}

        def add(owner, rid, span):
            device = (self.recordings.get(rid) or {}).get('client_device_id')
            moments.setdefault(device, []).append((owner, rid, *_seconds(span)))

        current = {row['id'] for row in self.rows}
        for rid, recording in self.recordings.items():
            for owner, span in _owned(recording):
                if owner not in current:
                    add(owner, rid, span)
        for row in self.rows:
            for rid in () if row.get('deleted') else row.get('v3_recording_ids') or ():
                # A named recording without a claim is claimed for the whole conversation (``store.commit``).
                whole = [{'start': row['started_at'], 'end': row['finished_at']}]
                for claim in (row.get('_v3_claims') or {}).get(rid, whole):
                    add(row['id'], rid, claim)
        for line in self.lines:
            add(_LINE, line['conversation_id'], line)
        return moments

    def kept(self, row, piece):
        """``piece`` without the moments that the row only borrowed and that belong to something else by now."""
        rid = piece['recording_id']
        recording = self.recordings.get(rid) or {}
        file = next((af for af in _files(recording) if af['id'] == piece['audio_file_id']), None)
        if file is None or not recording.get('client_device_id'):
            return [piece]
        sound = _Sound(file, recording)
        claims = row['_v3_claims'].get(rid) or [span for owner, span in _owned(recording) if owner in _ids(row)]
        borrowed = _minus([sound.span(piece)], [_seconds(claim) for claim in claims])
        if not borrowed:
            return [piece]
        others = self.from_others(row, recording['client_device_id'], borrowed[0][0], borrowed[-1][1])
        cuts = _common(borrowed, others)
        parts = _minus([sound.span(piece)], cuts) if cuts else []
        return [{**piece, **sound.piece(rid, file['id'], part)} for part in parts] if cuts else [piece]

    def unloaded(self, device, left, right):
        """What of ``left`` to ``right`` belongs to something on a recording that the pass did not load."""
        try:
            found = nearby(self.uid, _utc(left), _utc(right), self.recordings.keys())
        except GoogleAPICallError:
            # Sound is not worth the whole pass, which also publishes the words.
            found = None
            _degraded('unavailable')
        if found is None:
            return [(left, right)]  # Unread, or too many to read them all: nothing proves that a moment is free.
        spans = [
            _seconds(span) for row in found if row.get('client_device_id') in (None, device) for _, span in _owned(row)
        ]
        return [(start, end) for start, end in spans if end > left and start < right]

    def from_others(self, row, device, left, right):
        """What of ``left`` to ``right`` is not this row's own. A recording without a device may be of this one."""
        mine, others = _ids(row), []
        for owner, rid, start, end in (*self.moments.get(device, ()), *self.moments.get(None, ())):
            if end > left and start < right and owner not in mine:
                own = map(_seconds, row['_v3_claims'].get(rid) or ()) if owner is _LINE else ()
                if not any(a <= start and end <= b for a, b in own):
                    others.append((start, end))
        return others


def _ids(row):
    return {row['id'], *(row.get('_v3_absorbed') or ())}


def _owned(recording):
    """(owner, span) of every claim and deletion on the recording. A deletion belongs to nobody."""
    yield from ((None, span) for span in recording.get('deleted_spans') or ())
    yield from ((claim['conversation_id'], claim) for claim in recording.get('claims') or ())


def _device(recording):
    """What two recordings share when one can stand in for the other; None when this one can't."""
    capturer = recording.get('client_device_id'), recording.get('source')
    if (
        not all(isinstance(part, str) and part for part in capturer)
        or any(recording.get(key) for key in _UNUSABLE)
        or recording.get('clock') == 'imported'
        or recording.get('capture_time_trust') == 'untrusted'
        or is_pre_pairing_quarantined(recording)
        or recording_policy_denies(recording)
    ):
        return None
    return *capturer, bool(recording.get('is_locked')), recording.get('data_protection_level') or 'standard'


def _files(recording):
    return [af for af in recording.get('audio_files') or [] if playback_origin(af, recording) is not None]


class _Sound:
    """One audio file on the wall clock. ``saved`` is where it has sound; the rest of its length is filled silence."""

    def __init__(self, af, recording):
        self.origin = playback_origin(af, recording).timestamp()
        self.length = float(af.get('duration') or 0)
        bounds = [chunk_span_bounds(span) for span in af.get('chunk_spans') or ()]
        spans = [span for span in bounds if span is not None]
        self.known = 0 < len(spans) == len(bounds)  # a file that can't say where its sound is is never lent
        if self.known:
            base = min(start for start, _ in spans)
            spans = _joined((max(0.0, start - base), min(self.length, end - base)) for start, end in spans)
        else:
            spans = [(0.0, self.length)] if self.length > 0 else []
        self.saved = [(self.origin + start, self.origin + end) for start, end in spans]

    def span(self, piece):
        return self.origin + piece['start'], self.origin + piece['end']

    def piece(self, rid, fid, span):
        start, end = (min(self.length, max(0.0, round(edge - self.origin, 3))) for edge in span)
        return {'recording_id': rid, 'audio_file_id': fid, 'start': start, 'end': end}


def _heard(pieces, files, rids):
    """The moments each file plays, by file: the first recording of ``rids`` with sound there keeps the moment.

    A file that can't say where its sound is keeps nothing from the others: it may be silent there.
    """
    heard, taken = {}, []
    for rid in rids:
        for key, sound in files.items():
            if key[0] == rid:
                own = [sound.span(p) for p in pieces if (p['recording_id'], p['audio_file_id']) == key]
                heard[key] = _minus(_common(own, sound.saved, 0), taken, 0)
                taken += heard[key] if sound.known else []
    return heard


def _once(piece, files, heard):
    """What is left of ``piece`` once the moments other files play are cut out of it."""
    key = piece['recording_id'], piece['audio_file_id']
    sound = files.get(key)
    if sound is None:
        return [piece]
    others = [span for other, spans in heard.items() if other != key and files[other].known for span in spans]
    span = sound.span(piece)
    if not _common([span], others):
        return [piece]
    return [{**piece, **sound.piece(*key, left)} for left in _minus([span], others)]


def _ordered(pieces, named, recordings):
    """``pieces`` file by file in time order, touching ones joined: a later pass over the same sound writes the same."""
    files = [(rid, af['id']) for rid in named for af in recordings[rid].get('audio_files') or []]
    place = {key: index for index, key in enumerate(files)}
    result = []
    for piece in sorted(pieces, key=lambda p: (place.get((p['recording_id'], p['audio_file_id']), -1), p['start'])):
        last = result[-1] if result else {}
        same = all(last.get(key) == piece[key] for key in ('recording_id', 'audio_file_id'))
        if same and abs(piece['start'] - last['end']) <= TOUCHING:
            result[-1] = {**last, 'end': max(last['end'], piece['end'])}
        else:
            result.append(piece)
    return result


def _words(claims, rids):
    """The time the conversation owns on this device, from its claims there."""
    return _joined(_seconds(claim) for rid in rids for claim in claims.get(rid) or ())


def _listed(row, pieces, recordings):
    """The row's audio files that still play something, and the lent ones in ``planner.build``'s form."""
    playing = {(p['recording_id'], p['audio_file_id']) for p in pieces}
    before = {(p['recording_id'], p['audio_file_id']) for p in row.get('recording_pieces') or []}
    listed, known = [], set()
    for af in row.get('audio_files') or []:
        key = af.get('recording_id') or row['id'], af.get('recording_file_id') or af['id']
        if key in playing or key not in before:
            listed.append(af)
            known.add(key)
    for rid, fid in dict.fromkeys((p['recording_id'], p['audio_file_id']) for p in pieces):
        source = next((af for af in (recordings.get(rid) or {}).get('audio_files') or [] if af['id'] == fid), None)
        if (rid, fid) not in known and source is not None:
            alias = str(uuid5(NAMESPACE_URL, f'{rid}:{fid}'))
            listed.append({**source, 'id': alias, 'recording_id': rid, 'recording_file_id': fid})
    return listed


def _utc(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc)


def _seconds(span):
    return utc(span['start']).timestamp(), utc(span['end']).timestamp()


def _joined(spans):
    """Sorted spans, with gaps under ``MIN_SECONDS`` closed."""
    joined = []
    for start, end in sorted(spans):
        if end <= start:
            continue
        if joined and start - joined[-1][1] < MIN_SECONDS:
            joined[-1] = joined[-1][0], max(end, joined[-1][1])
        else:
            joined.append((start, end))
    return joined


def _common(left, right, least=MIN_SECONDS):
    """The parts of ``left`` inside ``right``, at least ``least`` seconds long."""
    parts = ((max(a, c), min(b, d)) for a, b in left for c, d in right)
    return sorted((start, end) for start, end in parts if end > start and end - start >= least)


def _minus(spans, cuts, least=MIN_SECONDS):
    """The parts of ``spans`` outside ``cuts``, at least ``least`` seconds long."""
    outside = planner._unowned_spans  # pyright: ignore[reportPrivateUsage]
    parts = (part for start, end in spans for part in outside(start, end, cuts))
    return sorted((start, end) for start, end in parts if end > start and end - start >= least)
