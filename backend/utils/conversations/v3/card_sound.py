"""A conversation plays all the saved sound of its own time, and plays each moment once.

``planner.build`` gives a conversation the sound of the recordings that own its words, between their first and last
word. One device often has two recordings of the same time: the live stream, and the phone's own copy that lands later.
The words may be the copy's while only the live recording has saved sound, so the conversation shows its words and is
silent, or plays the few seconds around the live recording's own words. When both have sound, both are played.

``settle`` runs over the planned rows of one pass and changes only their sound (``recording_pieces``, ``audio_files``).
Words, claims and boundaries stay as planned. The kill switch stops lending and playing once, never the return:

- **Lend.** Where a conversation owns words of a device but plays none of its sound, it plays another recording of that
  device that it already names. A moment that belongs to another conversation, to words nobody placed yet or to a
  deleted conversation on ANY recording of the device is never lent, also when the pass did not load that recording
  (``nearby``). When that can't be read, a conversation is lent only what it already played before this pass.
  ``store.release_claims`` deletes what a conversation plays with the conversation, lent sound included.
- **Lend unnamed.** A finished conversation that would still be silent plays another recording of its device that it does
  not name, once nothing on that recording is open, unplaced or deleted and the words of both prove that their clocks
  agree there (``shared_clock``). It claims exactly what it plays, so playback, deletion, merges and exports treat that
  time as its own, and it still does not name the recording: ``v3_recording_ids`` are the ones that gave it words.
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
from math import ceil, floor, inf
from uuid import NAMESPACE_URL, uuid5

from google.api_core.exceptions import GoogleAPIError
from google.auth.exceptions import GoogleAuthError

from config.conversations_v3 import card_sound_enabled
from config.record_wal_duplicate import ORIGINAL_IDS_FIELD, PROJECTED_ORIGINAL_IDS_FIELD
from database.audio_timeline import chunk_span_bounds
from database.batch_account_authority_schema import recording_policy_denies
from database.conversations_v3_nearby import nearby, recording as read_recording
from database.sync_capture_clock import account_created_at
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from utils.conversations.v3 import planner, policy, shared_clock
from utils.conversations.v3.outline import playback_origin, utc
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

MIN_SECONDS = 1.0
MAX_LENDERS = 3  # unnamed recordings read in full for one conversation, the longest overlap first
_LINE = object()
TOUCHING = 0.002  # lent and cut pieces are rounded to the millisecond
_NOISE = 0.0005  # milliseconds: what a wall-clock float loses; an edge this close to a millisecond is on it
_MALFORMED = (ArithmeticError, AttributeError, KeyError, TypeError, ValueError)
_UNUSABLE = ('deleted', 'discarded', 'imported', 'sync_merged_into', 'v3_audio_erased', 'v3_audio_purge_pending')


def settle(uid, rows, recordings, lines=(), existing=None):
    """``rows`` with their sound settled. ``lines`` are the pass's planned lines, for speech no row claims yet;
    ``existing`` the stored conversations by id. An unnamed recording that lends is added to ``recordings``: the commit
    checks that it is still as read here, and writes the claim on it."""
    lending, settled, taken = card_sound_enabled(), [], _Taken(uid, rows, recordings, lines, existing or {})
    for row in rows:
        # A recording that did not load still counts: the row may play sound that it lent, and must return it.
        names = 0 if row.get('deleted') or not row.get('_v3_claims') else len(row.get('v3_recording_ids') or ())
        if names > 1 or (names and (planner.only_played(row) or (lending and _borrows(row)))):
            try:
                row = _returned(row, recordings, taken)
                row = (_settled(row, recordings, taken) if lending else None) or row
            except _MALFORMED:
                # Malformed stored audio metadata: the conversation keeps the sound it has by now.
                _degraded('malformed')
        settled.append(row)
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


def _named(row, recordings):
    return [rid for rid in row.get('v3_recording_ids') or () if rid in recordings]


def _borrows(row):
    """A conversation that may play a recording it does not name: finished, and with no custody that pins its pieces."""
    return not (planner.is_unlocked(row) or row.get('v3_backfill_run') or row.get(PROJECTED_ORIGINAL_IDS_FIELD))


def _returned(row, recordings, taken):
    """The row without the sound that it only borrowed and that belongs to something else, or to nobody, by now."""
    named, unnamed = _named(row, recordings), planner.only_played(row)
    devices = {_device(recordings[rid]) for rid in named} - {None}
    whole = len(named) == len(row['v3_recording_ids'])  # else the device of one that did not load may be the lender's
    stored = planner.nonoverlapping_pieces(row.get('recording_pieces') or [])
    kept = []
    for piece in stored:
        rid = piece['recording_id']
        if rid in unnamed and rid in recordings:
            device = _device(recordings[rid])
            lends = device is not None and (device in devices or not whole)
            kept.append(taken.kept(row, piece) if lends else [])
        else:
            kept.append(taken.kept(row, piece) if len(row['v3_recording_ids']) > 1 else [piece])
    if all(parts == [piece] for parts, piece in zip(kept, stored)):
        return row
    return _playing(row, [part for parts in kept for part in parts], recordings)


def _playing(row, pieces, recordings):
    sources = [*_named(row, recordings), *(piece['recording_id'] for piece in pieces)]
    pieces = _ordered(pieces, [rid for rid in dict.fromkeys(sources) if rid in recordings], recordings)
    row = {**row, 'recording_pieces': pieces, 'audio_files': _listed(row, pieces, recordings)}
    return {**row, '_v3_claims': _claimed(row, recordings)}


def _claimed(row, recordings):
    """The row's claims, with exactly what it plays of each recording it does not name."""
    played = planner.only_played(row)
    claims = {rid: spans for rid, spans in row['_v3_claims'].items() if rid in row['v3_recording_ids']}
    for rid in played:
        files = {af['id']: _Sound(af, recordings[rid]) for af in _files(recordings.get(rid) or {})}
        mine = [piece for piece in row['recording_pieces'] if piece['recording_id'] == rid]
        if all(piece['audio_file_id'] in files for piece in mine):
            spans = [files[piece['audio_file_id']].span(piece) for piece in mine]
            claims[rid] = [{'start': _utc(start), 'end': _utc(end)} for start, end in spans]
        else:
            claims[rid] = row['_v3_claims'].get(rid) or []  # not loaded: what it holds
    return claims


def _settled(row, recordings, taken):
    named, lent = _named(row, recordings), []
    pieces = planner.nonoverlapping_pieces(row.get('recording_pieces') or [])
    unnamed = [rid for rid in planner.only_played(row) if rid in recordings]
    devices = {}
    for rid in named:
        if device := _device(recordings[rid]):
            devices.setdefault(device, []).append(rid)
    for capturer, own in devices.items():
        device = capturer[0]
        own.sort(key=lambda rid: (recordings[rid].get('sync_live_target') is not False, rid))
        rids = own + [rid for rid in unnamed if _device(recordings[rid]) == capturer]
        if len(rids) < 2 and not _borrows(row):
            continue
        files = {(rid, af['id']): _Sound(af, recordings[rid]) for rid in rids for af in _files(recordings[rid])}
        heard = _heard(pieces, files, rids)
        holes = _minus(_words(row['_v3_claims'], own), [span for spans in heard.values() for span in spans])
        # A named recording that did not load may hold a deleted span, so nothing is lent without it.
        if len(named) < len(row['v3_recording_ids']):
            holes = []
        known = {key: sound for key, sound in files.items() if sound.known and key[0] in own and len(own) > 1}
        if any(_common(holes, sound.saved) for sound in known.values()):
            holes = _minus(holes, taken.from_others(row, device, holes[0][0], holes[-1][1]))
            if any(_common(holes, sound.saved) for sound in known.values()):
                holes = _minus(holes, taken.unloaded(row, device, holes[0][0], holes[-1][1]))
            for (rid, fid), sound in known.items():
                for span in _common(holes, sound.saved):
                    lent.append(sound.piece(rid, fid, span))
                    heard.setdefault((rid, fid), []).append(span)
                    holes = _minus(holes, [span])
        if holes and _borrows(row) and not any(heard.values()):
            # Another source of this device may play the moment already.
            holes = _minus(holes, _playing_on(device, [*pieces, *lent], recordings))
            lent += taken.borrowed(row, own, capturer, holes) if holes else []
        if len(rids) > 1:
            pieces = [part for piece in pieces for part in _once(piece, files, heard)]
    if not lent and (pieces == (row.get('recording_pieces') or []) or len(named) + len(unnamed) < 2):
        return None
    return _playing(row, [*pieces, *lent], recordings)


class _Taken:
    """The moments of each device that belong to something: a conversation, words nobody placed yet, a deletion."""

    def __init__(self, uid, rows, recordings, lines, existing):
        self.uid, self.rows, self.recordings, self.lines, self.existing = uid, rows, recordings, lines, existing
        self.unreadable, self.loaded, self.found, self.read = False, frozenset(recordings), {}, {}

    @cached_property
    def moments(self):
        """(owner, recording, start, end) of every such moment, by device. A recording that can't lend counts too."""
        moments = {}

        def add(owner, rid, span):
            recording = self.recordings.get(rid) or {}
            moments.setdefault(recording.get('client_device_id'), []).append((owner, rid, *_moment(recording, span)))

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
        if rid not in row['v3_recording_ids']:
            claims = ()  # it gave the row no words, so all of it is borrowed
        if any(claim.get(edge) is None for claim in claims for edge in ('start', 'end')):
            return [piece]
        borrowed = _minus([sound.span(piece)], [_seconds(claim) for claim in claims])
        if not borrowed:
            return [piece]
        others = self.from_others(row, recording['client_device_id'], borrowed[0][0], borrowed[-1][1])
        cuts = _common(borrowed, others)
        parts = _minus([sound.span(piece)], cuts) if cuts else []
        return [{**piece, **sound.piece(rid, file['id'], part)} for part in parts] if cuts else [piece]

    def unloaded(self, row, device, left, right):
        """What of ``left`` to ``right`` belongs to something on a recording that the pass did not load."""
        found = self.around(left, right)
        if found is None:
            # Unread, or too many to read them all: nothing proves that a moment is free, except one already lent.
            return _minus([(left, right)], self.played_before(row, device), 0)
        spans = [
            _moment(recording, span)
            for recording in found
            if recording.get('client_device_id') in (None, device)
            for _, span in _owned(recording)
        ]
        return [(start, end) for start, end in spans if end > left and start < right]

    def played_before(self, row, device):
        """When the stored conversation played this device, also from a file that was replaced since."""
        spans = []
        for card in filter(None, map(self.existing.get, _ids(row))):
            files = {(af.get('recording_id'), af.get('recording_file_id')): af for af in card.get('audio_files') or []}
            for piece in card.get('recording_pieces') or []:
                rid, fid = piece['recording_id'], piece['audio_file_id']
                recording = self.recordings.get(rid) or {}
                file = next((af for af in _files(recording) if af['id'] == fid), None) or files.get((rid, fid))
                if file is not None and recording.get('client_device_id') == device:
                    spans.append(_Sound(file, recording).span(piece))
        return spans

    def around(self, left, right):
        """The recordings of that time that the pass did not load; None when they could not all be read."""
        if (left, right) not in self.found:
            self.found[left, right] = self._asked(nearby, _utc(left), _utc(right), self.loaded)
        return self.found[left, right]

    def _asked(self, read, *args):
        if self.unreadable:
            return None
        try:
            return read(self.uid, *args)
        except (GoogleAPIError, GoogleAuthError, OSError, ValueError):
            # Sound is not worth the whole pass, which also publishes the words, nor a second wait in it.
            self.unreadable = True
            _degraded('unavailable')
            return None

    @cached_property
    def account_start(self):
        """Nothing recorded before the account existed is lent, and nothing at all while that time is unknown."""
        try:
            return account_created_at(self.uid)
        except Exception:
            _degraded('unavailable')
            return inf

    def borrowed(self, row, own, capturer, holes):
        """Pieces for the ``holes`` of a silent row, from recordings of its device that it does not name."""
        left, right = holes[0][0], holes[-1][1]
        holes = _minus(holes, self.from_others(row, capturer[0], left, right))
        if not holes or (found := self.around(left, right)) is None:
            return []
        holes = _minus(holes, self.unloaded(row, capturer[0], left, right))
        loaded = [self.recordings[rid] for rid in self.loaded if rid not in row['v3_recording_ids']]
        near = [
            (_shared(recording, left, right), recording['id'], recording)
            for recording in (*found, *loaded)
            if (recording.get('client_device_id'), recording.get('source')) == capturer[:2]
        ]
        near = sorted((each for each in near if each[0] >= MIN_SECONDS), key=lambda each: (-each[0], each[1]))
        ended = [each for each in near if each[2].get('status') == 'completed'] if holes else []
        lent, why = [], [None if holes else 'taken']
        for _, rid, recording in ended[:MAX_LENDERS]:
            if rid not in self.read:
                self.read[rid] = recording if rid in self.loaded else self._asked(read_recording, rid)
            pieces, refused = self._from(row, own, capturer, holes, self.read[rid])
            why.append(refused)
            for sound, piece in pieces:
                self.recordings[rid] = self.read[rid]
                lent.append(piece)
                holes = _minus(holes, [sound.span(piece)])
        refused = next(filter(None, why), 'open' if near else 'none')
        logger.info('event=v3_card_sound_unnamed outcome=%s', 'lent' if lent else refused)
        return lent

    def _from(self, row, own, capturer, holes, lender):
        """((sound, piece) of every part of ``holes`` that ``lender`` can play, or why there is none)."""
        if lender is None or _device(lender) != capturer:
            return [], 'unusable'
        if refused := _unsettled(lender):
            return [], refused
        free = _minus(holes, [_moment(lender, span) for owner, span in _owned(lender) if owner not in _ids(row)])
        sounds = {af['id']: _Sound(af, lender) for af in _files(lender)}
        saved = _joined(span for sound in sounds.values() if sound.known for span in sound.saved)
        if not _common(free, saved):
            return [], 'taken' if _common(holes, saved) else 'silent'
        clear = []
        for rid in own:
            spans = _common(_common(free, _words(row['_v3_claims'], [rid])), saved)
            phrases = shared_clock.offsets(self.recordings[rid], lender) if spans else ()
            clear += [part for span in spans for part in shared_clock.proven(phrases, *span)]
        if not clear:
            return [], 'clock'
        clear = _common(_joined(clear), [(self.account_start, inf)])
        pieces = []
        for fid, sound in sounds.items():
            for span in _common(clear, sound.saved) if sound.known else ():
                pieces.append((sound, sound.piece(lender['id'], fid, span)))
                clear = _minus(clear, [span])
        return pieces, None if pieces else 'before_account'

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


def _unsettled(recording):
    """Why a recording is not settled enough to lend: its sound or its words may still go somewhere else."""
    if recording.get('status') != 'completed':
        return 'open'
    if recording.get('v3_pending') or policy.awaiting_batch_transcript(recording):
        return 'unplaced_words'
    return 'custody' if recording.get('v3_backfill_run') or recording.get(ORIGINAL_IDS_FIELD) else None


def _shared(recording, left, right):
    """Seconds of ``left`` to ``right`` inside the recording."""
    start, end = utc(recording.get('started_at')), utc(recording.get('finished_at'))
    return min(right, end.timestamp()) - max(left, start.timestamp()) if start and end else 0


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
        """Whole milliseconds inside ``span``: a neighbour may start at the very microsecond it ends."""
        start, end = ((edge - self.origin) * 1000 for edge in span)
        start, end = ceil(start - _NOISE) / 1000, floor(end + _NOISE) / 1000
        return {'recording_id': rid, 'audio_file_id': fid, 'start': max(0.0, start), 'end': min(self.length, end)}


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


def _playing_on(device, pieces, recordings):
    """When ``pieces`` play this device, or a recording that does not say which device it is of."""
    spans = []
    for piece in pieces:
        recording = recordings.get(piece['recording_id']) or {}
        file = next((af for af in _files(recording) if af['id'] == piece['audio_file_id']), None)
        if file is not None and recording.get('client_device_id') in (None, device):
            spans.append(_Sound(file, recording).span(piece))
    return spans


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


def _moment(recording, span):
    """The time of a claim or deletion: one that names none takes its recording's whole time, or else all time."""
    whole = {'start': recording.get('started_at'), 'end': recording.get('finished_at')}
    for candidate in (span, whole):
        try:
            return _seconds(candidate)
        except _MALFORMED:
            continue
    return -inf, inf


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
