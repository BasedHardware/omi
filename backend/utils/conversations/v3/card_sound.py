"""A conversation plays all the saved sound of its own time, and plays each moment once.

``planner.build`` gives a conversation the sound of the recordings that own its words, between their first and last
word. One device often has two recordings of the same time: the live stream, and the phone's own copy that lands later.
The words may be the copy's while only the live recording has saved sound, so the conversation shows its words and is
silent, or plays the few seconds around the live recording's own words. When both have sound, both are played.

``settle`` runs over the planned rows of one pass and changes only their sound (``recording_pieces``, ``audio_files``
and the audio claims):

- **Lend.** Where a conversation owns words of a device but plays none of its sound, it plays another recording of that
  device that it already names. The recording's claim grows with it, so deleting the conversation deletes this sound
  too. Sound of another conversation, of unplaced words or of a deleted span is never lent.
- **Once.** Two recordings of one device that cover the same moment play once: the phone's copy first, as the live
  stream can lose packets, then the live recording where the copy has nothing.

Recordings whose clock is not their own (imported, untrusted) are left alone. Overlaps and holes under ``MIN_SECONDS``
stay as they are: the two clocks do not agree better than that.
"""

from datetime import datetime, timezone
import logging
from uuid import NAMESPACE_URL, uuid5

from config.conversations_v3 import card_sound_enabled
from database.audio_timeline import chunk_span_bounds
from database.batch_account_authority_schema import recording_policy_denies
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from utils.conversations.v3 import planner
from utils.conversations.v3.outline import playback_origin, utc
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

MIN_SECONDS = 1.0
TOUCHING = 0.002  # lent and cut pieces are rounded to the millisecond
_UNUSABLE = ('deleted', 'discarded', 'imported', 'sync_merged_into', 'v3_audio_erased', 'v3_audio_purge_pending')


def settle(rows, recordings, lines=()):
    """``rows`` with their sound settled. ``lines`` are the pass's planned lines, for speech no row claims yet."""
    if not card_sound_enabled():
        return rows
    planned = {row['id']: row for row in rows}
    for cid, row in list(planned.items()):
        try:
            planned[cid] = _settled(row, planned, recordings, lines) or row
        except (ArithmeticError, AttributeError, KeyError, TypeError, ValueError):
            # Malformed stored audio metadata: the conversation keeps the sound the planner gave it.
            record_fallback(
                component='conversations_v3',
                from_mode='card_sound',
                to_mode='planner_sound',
                reason='malformed',
                outcome='degraded',
                log=logger,
            )
    return [planned[row['id']] for row in rows]


def _settled(row, planned, recordings, lines):
    named = [rid for rid in row.get('v3_recording_ids') or () if rid in recordings]
    if row.get('deleted') or not row.get('_v3_claims') or len(named) < 2:
        return None
    devices = {}
    for rid in named:
        if device := _device(recordings[rid]):
            devices.setdefault(device, []).append(rid)
    pieces = planner.nonoverlapping_pieces(row.get('recording_pieces') or [])
    lent, claims = [], dict(row['_v3_claims'])
    for rids in devices.values():
        if len(rids) < 2:
            continue
        rids.sort(key=lambda rid: (recordings[rid].get('sync_live_target') is not False, rid))
        files = {(rid, af['id']): _Sound(af, recordings[rid]) for rid in rids for af in _files(recordings[rid])}
        heard = _heard(pieces, files, rids)
        holes = _minus(_words(claims, rids), [span for spans in heard.values() for span in spans])
        for (rid, fid), sound in files.items():
            if not sound.known:
                continue
            for span in _minus(_common(holes, sound.saved), _foreign(rid, row, planned, recordings, lines)):
                lent.append(sound.piece(rid, fid, span))
                heard.setdefault((rid, fid), []).append(span)
                holes = _minus(holes, [span])
                if rid in claims:
                    claims[rid] = _grown(claims[rid], span)
        pieces = [part for piece in pieces for part in _once(piece, files, heard)]
    if not lent and pieces == (row.get('recording_pieces') or []):
        return None
    pieces = _ordered([*pieces, *lent], named, recordings)
    return {**row, 'recording_pieces': pieces, 'audio_files': _listed(row, pieces, recordings), '_v3_claims': claims}


def _device(recording):
    """What two recordings share when one can stand in for the other; None when this one can't."""
    device, source = recording.get('client_device_id'), recording.get('source')
    if (
        not (isinstance(device, str) and device and isinstance(source, str) and source)
        or any(recording.get(key) for key in _UNUSABLE)
        or recording.get('clock') == 'imported'
        or recording.get('capture_time_trust') == 'untrusted'
        or is_pre_pairing_quarantined(recording)
        or recording_policy_denies(recording)
    ):
        return None
    return device, source, bool(recording.get('is_locked')), recording.get('data_protection_level') or 'standard'


def _files(recording):
    return [af for af in recording.get('audio_files') or [] if playback_origin(af, recording) is not None]


class _Sound:
    """One audio file on the wall clock. ``saved`` is where it has sound; the rest of its length is filled silence."""

    def __init__(self, af, recording):
        self.origin = playback_origin(af, recording).timestamp()
        self.length = float(af.get('duration') or 0)
        spans = [chunk_span_bounds(span) for span in af.get('chunk_spans') or ()]
        self.known = bool(spans) and None not in spans  # a file that can't say where its sound is is never lent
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
    """The moments each file plays, by file: the first recording of ``rids`` with sound there keeps the moment."""
    heard, taken = {}, []
    for rid in rids:
        for key, sound in files.items():
            if key[0] == rid:
                own = [sound.span(p) for p in pieces if (p['recording_id'], p['audio_file_id']) == key]
                heard[key] = _minus(_common(own, sound.saved, 0), taken, 0)
                taken += heard[key]
    return heard


def _once(piece, files, heard):
    """What is left of ``piece`` once the moments other files play are cut out of it."""
    key = piece['recording_id'], piece['audio_file_id']
    sound = files.get(key)
    if sound is None:
        return [piece]
    others = [span for other, spans in heard.items() if other != key for span in spans]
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


def _foreign(rid, row, planned, recordings, lines):
    """Where ``rid`` belongs to something else: other conversations, words nobody claimed yet, deleted spans."""
    recording, foreign = recordings[rid], []
    current = planned.keys() | set(row.get('_v3_absorbed') or ())
    for cid, other in planned.items():
        if cid != row['id'] and not other.get('deleted') and rid in (other.get('v3_recording_ids') or ()):
            # A named recording without a claim is claimed for the whole conversation (``store.commit``).
            whole = [{'start': other['started_at'], 'end': other['finished_at']}]
            foreign += map(_seconds, other.get('_v3_claims', {}).get(rid, whole))
    foreign += (_seconds(c) for c in recording.get('claims') or () if c['conversation_id'] not in current)
    foreign += map(_seconds, recording.get('deleted_spans') or ())
    own = [_seconds(claim) for claim in row['_v3_claims'].get(rid) or ()]
    for line in lines:
        if line['conversation_id'] == rid:
            start, end = _seconds(line)
            if not any(left <= start and end <= right for left, right in own):
                foreign.append((start, end))
    return foreign


def _grown(claims, span):
    """``claims`` with ``span`` added; spans that touch become one, so a claim list stays short."""
    spans = sorted([*map(_seconds, claims), span])
    joined = [spans[0]]
    for start, end in spans[1:]:
        if start - joined[-1][1] <= TOUCHING:
            joined[-1] = joined[-1][0], max(end, joined[-1][1])
        else:
            joined.append((start, end))
    return [{'start': _instant(start), 'end': _instant(end)} for start, end in joined]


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


def _seconds(span):
    return utc(span['start']).timestamp(), utc(span['end']).timestamp()


def _instant(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc)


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
    parts = (
        part for start, end in spans for part in planner._unowned_spans(start, end, cuts)
    )  # pyright: ignore[reportPrivateUsage]
    return sorted((start, end) for start, end in parts if end > start and end - start >= least)
