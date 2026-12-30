"""Save playable audio from a phone's own files, for transcribed pieces that have none stored.

A piece's key names its owner, its start and the exact decoded sound (``go_session.chunk_key``). A file is therefore
never trusted for its name: its sound is stored only where it reproduces a key the server asked for. Everything about
the conversation (deletions, the owner's settings, words that are gone, erasure) is decided by ``go_session_audio``.
This path is stricter in four ways: accounts ``audio_resend.consent`` leaves alone get and store nothing, a merged
recording stays as it is, so does what the owner deleted from a recording (``deleted_spans``), and nothing is stored
over the time of sound that another conversation of the account has.
Nothing here transcribes, creates a conversation or spends an allowance.
"""

import logging
import math
import os
import re
import shutil
import sys
import time
from collections import Counter as Tally
from datetime import datetime, timedelta, timezone
from tempfile import TemporaryDirectory
from typing import Any, Callable, Literal, get_args

from fastapi import HTTPException
from prometheus_client import Counter

from database import audio_resend, transcript_pointer
from database.audio_timeline import chunk_span
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.conversation_disclosure import disclose
from database.legal_holds import DestructiveOperationInProgress, LegalHoldActive
from database.missing_target_placement_reads import rows_touching
from models.pre_pairing_quarantine import is_pre_pairing_quarantine_held
from utils.batch_pipeline import go_session, go_session_audio, piece_audio
from utils.batch_pipeline.audio import RATE, AudioUnit, audio_unit
from utils.batch_pipeline.capture_decode import decode_units, validated_frame_count
from utils.other import storage
from utils.sync.input_limits import OPUS_FRAME_SAMPLES, sync_pcm_format

logger = logging.getLogger(__name__)

PIECES = Counter(
    'omi_audio_resend_pieces_total',
    'Pieces of stretches a phone sent again, by what happened to their sound; stored is one piece now playable',
    ['outcome'],
)
WINDOWS = Counter('omi_audio_resend_windows_total', 'Stretches a phone sent again, by the answer it got', ['result'])
OUTCOMES = ('stored', 'present', 'conflict', 'no_words', 'no_retained_text', 'unproven', 'refused', 'later')
Result = Literal['stored', 'not_needed', 'unproven', 'later']
RESULTS = get_args(Result)
for _outcome in OUTCOMES:
    PIECES.labels(_outcome)
for _result in RESULTS:
    WINDOWS.labels(_result)

MAX_ATTEMPTS = 3  # Uploads of one stretch without a proof before the server stops asking for it.
MAX_DAYS = 10  # Days on which one stretch may be sent, whatever happens to it, failures of the server included.
# Two files of fifteen minutes in 10 ms frames and some room, and what one decoding may hold. Both are counted before
# anything is decoded.
MAX_FRAMES = 200_000
MAX_SECONDS = 3600
WAV_HEADER = 44
# One device's files start at whole seconds, so neighbours can overlap by up to a second. The sound of one conversation
# may reach as far into the next.
SIDE_BY_SIDE = 2.0
# A stored chunk without a known length is assumed to last this long, the longest piece there is.
UNKNOWN_SECONDS = 310.0
SAME_START = piece_audio.TOLERANCE
GATE_WAITS = (1, 2, 4)  # Seconds between tries to erase while another deletion of the owner's is running.


def wanted(uid: str, page: int) -> tuple[list[dict], int | None]:
    """The page's stretches in time order, and the next page. Nothing for an account that is left alone."""
    row = audio_resend.read(uid, page)
    if row is None or not _consented(uid, row):
        return [], None
    windows = [
        {'id': f'{page}.{name}', 'start': window['start'], 'end': window['end']}
        for name, window in row['windows'].items()
        if not _given_up(window)
    ]
    return sorted(windows, key=lambda window: window['start']), None if row['last'] else page + 1


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _given_up(window: dict) -> bool:
    """Sent on as many days as one stretch gets: it stays on its page, but no phone is asked for it again."""
    return window.get('days', 0) >= MAX_DAYS and window['day'] != _today()


def _consented(uid: str, row: dict) -> bool:
    return audio_resend.consent(uid) == row['consent']


def report(uid: str, page: int, held: int, held_seconds: float) -> None:
    """Keep how much of the page's stretches a phone says it still has: two numbers, never which ones.

    With several phones the one that has most counts. Finished stretches leave the page, so only the first report of
    a phone, before it sends anything, sees them all.
    """
    row = audio_resend.read(uid, page)
    if row is None or not _consented(uid, row):
        return
    spans = [window['end'] - window['start'] for window in row['windows'].values()]
    counts = {
        'wanted': len(spans),
        'wanted_seconds': sum(spans),
        'held': min(held, len(spans)),
        'held_seconds': min(held_seconds, sum(spans)),
    }
    if counts['held'] > row.get('phone', {}).get('held', -1):
        audio_resend.report(uid, page, counts)


def prove(uid: str, paths: list[str], pieces: list[dict]) -> tuple[dict[str, bytes], bool]:
    """``{key: wav}`` for the pieces whose exact sound these files hold, and whether a miss counts as a try.

    Files of two pendants worn at the same time interrupt each other on one clock, so what the whole upload does not
    prove is looked for in each device's files alone. Where one device name still covers two recordings of the same
    time, nobody can tell the files apart, and a miss says nothing about the sound the phone has. Neither does an upload
    that is too long to be decoded.
    """
    if not _fits(paths):
        return {}, False
    devices: dict[str, list[str]] = {}
    for path in paths:
        devices.setdefault(''.join(os.path.basename(path).split('_')[1:2]), []).append(path)  # audio_<device>_...
    with TemporaryDirectory() as scratch:
        # Decoding removes a file, so a second look needs a copy.
        alone = (
            [[shutil.copy(path, scratch) for path in group] for group in devices.values()] if len(devices) > 1 else []
        )
        units = _decode(paths)
        proven = _matches(uid, pieces, units)
        mixed = not alone and _side_by_side(units)
        for group in alone:
            if len(proven) == len(pieces):
                break
            units = _decode(group)
            proven.update(_matches(uid, [piece for piece in pieces if piece['key'] not in proven], units))
            mixed = mixed or _side_by_side(units)
    return proven, not mixed


def _fits(paths: list[str]) -> bool:
    frames = [_frames(path) for path in paths]
    return sum(frames) <= MAX_FRAMES and sum(map(_seconds, paths, frames)) <= MAX_SECONDS


def _frames(path: str) -> int:
    try:
        return validated_frame_count(path)
    except ValueError:
        return 0  # Broken: ``_decode`` refuses it before it decodes anything.


def _seconds(path: str, frames: int) -> float:
    """The longest these frames can play. The name gives the size of each, so one that no recorder writes has no end."""
    name = os.path.basename(path)
    if pcm := sync_pcm_format(name):
        rate, width = pcm
        return (os.path.getsize(path) - 4 * frames) / (rate * width) if 8000 <= rate <= 48000 else math.inf
    size = re.search(r'_fs(\d+)', name)
    samples = int(size.group(1)) if size else 160
    return frames * samples / RATE if samples in OPUS_FRAME_SAMPLES else math.inf


def _decode(paths: list[str]) -> list[AudioUnit]:
    """The sound of these files. They lie on one clock whatever upload they once belonged to."""
    try:
        return list(decode_units(paths))
    except ValueError:
        return []
    except HTTPException as error:
        if error.status_code != 400:
            raise
        return []  # Not one file could be decoded.


def _side_by_side(units: list[AudioUnit]) -> bool:
    end = 0.0
    for unit in units:
        if unit.capture_at < end - SIDE_BY_SIDE:
            return True
        end = max(end, unit.capture_at + unit.duration_seconds)
    return False


def _matches(uid: str, pieces: list[dict], units: list[AudioUnit]) -> dict[str, bytes]:
    proven = {}
    for piece in pieces:
        start, frames = piece['start'], round((piece['end'] - piece['start']) * RATE)
        for unit in units:
            first = round((start - unit.capture_at) * RATE)
            pcm = unit.wav[WAV_HEADER + 2 * first : WAV_HEADER + 2 * (first + frames)] if first >= 0 else b''
            if not pcm or len(pcm) != 2 * frames:
                continue
            wav = audio_unit(start, pcm).wav
            if go_session.chunk_key(uid.encode(), wav, start) == piece['key']:
                proven[piece['key']] = wav
                break
    return proven


class _Merged(Exception):
    """The recording was merged into another conversation."""


def _undeleted(uid: str, row: dict, segments: list[dict]) -> list[dict]:
    """The lines without those of cards the owner deleted: they stay in the recording, but no reader shows them."""
    numbered = [{**segment, 'id': number} for number, segment in enumerate(segments)]
    shown = disclose(uid, {**row, 'transcript_segments': numbered})
    if shown.incomplete:
        raise BatchPrivacyBlocked('conversation_deleted')  # A deletion may be under way: look again later.
    return [segments[line['id']] for line in (shown.row or {}).get('transcript_segments', ())]


def _lines(segments: list[dict]) -> set[tuple]:
    return {(segment['unit'], segment['start'], segment['end']) for segment in segments}


def _rules(row: dict) -> tuple:
    """What the owner decided about the recording besides its words."""
    off = row.get('private_cloud_sync_enabled') is False
    return row.get('deleted_spans') or None, bool(row.get('v3_audio_purge_pending')), off


class _ResentSave(go_session_audio.Save):
    """A save that takes a piece's sound from the phone and never puts it over sound the conversation has."""

    _unpacked: tuple[tuple, list[dict]] | None = None  # The transcript as it was stored, and its lines.

    def __init__(self, *args, wavs: dict[str, bytes], consent: int):
        super().__init__(*args)
        if self.target != self.origin:
            raise _Merged
        whole = len(self.segments)
        self.segments = _undeleted(self.uid, self.row, self.segments)
        self.cut = len(self.segments) < whole
        self.wavs, self.consent = wavs, consent
        self.lines, self.rules, self.changed = _lines(self.segments), _rules(self.row), False
        self._taken: list[tuple[float, float, str]] | None = None
        self._nearby: list[tuple[float, float]] = []
        self._around: tuple[float, float] = (0.0, 0.0)

    def run(self, pieces):
        self._around = min(p['capture_start'] for p in pieces), max(p['capture_end'] for p in pieces)
        if self.cut:
            # A line split after it was transcribed can hide that a part is gone: store line by line, never whole.
            pieces = [{**piece, 'segments': sys.maxsize} for piece in pieces]
        done = super().run(pieces)
        if self.changed:
            raise BatchPrivacyBlocked('target_changed')  # Not final: what is left of the recording may still be stored.
        return done

    def lines_of(self, row: dict) -> list[dict]:
        """Unpacked again only when it changed: this save looks before every part, and a transcript can be long. A
        pointer is followed every time, because its words can be erased while it stays the same."""
        text = row.get('transcript_segments')
        if not isinstance(text, (bytes, str)):
            return super().lines_of(row)
        stored = text, bool(row.get('transcript_segments_compressed'))
        if self._unpacked is None or self._unpacked[0] != stored:
            self._unpacked = stored, super().lines_of(row)
        return self._unpacked[1]

    def parts_of(self, retained: list[dict], segments: int) -> list[tuple[float, float]] | None:
        """Lines of people who talk at once overlap. They become one part: ``store`` would take the second line for other
        sound at the same time and leave it out."""
        parts = super().parts_of(retained, segments)
        if parts is None:
            return None
        joined: list[tuple[float, float]] = []
        for start, end in sorted(parts):
            if joined and start <= joined[-1][1]:
                joined[-1] = joined[-1][0], max(end, joined[-1][1])
            else:
                joined.append((start, end))
        return joined

    def policy(self) -> tuple[str | None, str]:
        """Asked before and after every write. ``sync_off`` has the save erase what it wrote since it asked last: those
        objects only, by their generation. Cloud sync that went off and on again shows only in the version: to this list
        it is still off."""
        refusal, level = super().policy()
        if refusal is None:
            version = audio_resend.consent(self.uid)
            if version is None:
                # Nothing more is stored, and nothing is erased: it may be a legal hold.
                raise BatchPrivacyBlocked('left_alone')
            if version != self.consent:
                return 'sync_off', ''
            if refusal := self._recording_changed():
                self.changed = True
                return refusal, ''
        return refusal, level

    def check_owner(self) -> tuple[str | None, str]:
        for wait in GATE_WAITS:
            try:
                return super().check_owner()
            except DestructiveOperationInProgress:
                time.sleep(wait)  # Nobody comes back for this sound if it can't be erased now.
        return super().check_owner()

    def _recording_changed(self) -> str | None:
        """Whether the owner deleted, hid, merged or cut the recording since this save read it, and what then becomes of
        the sound just written. ``gone`` leaves it to the erasure this save owes: a merge may be copying it, and a hold
        may cover it."""
        state, now, row = self.target_now()
        if (state, now) != ('live', self.target) or row is None or is_pre_pairing_quarantine_held(row):
            return 'gone'
        if _rules(row) != self.rules:
            return 'sync_off'
        try:
            left = _undeleted(self.uid, row, self.lines_of(row))
        except (
            BatchPrivacyBlocked,
            ValueError,
            transcript_pointer.TranscriptBlobAbsent,
            transcript_pointer.TranscriptShredded,
        ):
            return 'sync_off'  # A deletion is under way, or the words are gone.
        return None if self.lines <= _lines(left) else 'sync_off'

    def fetch(self, item) -> bytes:
        return self.wavs[item.segment_id]

    def store(self, start: float, pcm: bytes, created: Callable[[Any], None]) -> str:
        if self._taken is None:
            self._nearby = self._sound_nearby()
            # ``piece_audio.store`` looks in the main bucket only, so what lies in another one has no name to it.
            stored = self._stored_chunks(self.target)
            self._taken = [(*_bounds(chunk), '' if 'bucket' in chunk else chunk['path']) for chunk in stored]
        end = start + len(pcm) / (2 * RATE)
        # ``piece_audio.store`` compares what is there under the very name it writes: an earlier try, or other sound. A
        # shorter earlier try gets what follows it, under the name of that moment. All else is other sound, also one that
        # starts a hair away or has another format.
        held, others = 0, sorted(self._taken)
        while same := next((chunk for chunk in others if chunk[2] in self._names(start + held / RATE)), None):
            others.remove(same)
            held += round((same[1] - same[0]) * RATE)
        if any(a < end - SAME_START and b > start + SAME_START for a, b, _ in others):
            return 'conflict'
        doubled = sum(max(0.0, min(b, end) - max(a, start)) for a, b in self._nearby)
        if doubled > min(SIDE_BY_SIDE, (end - start) / 2):
            return 'conflict'
        if refusal := self.policy()[0]:
            # A revoked account consent ends this resend even between cuts. Save.run still cleans up prior writes.
            if refusal == 'sync_off' and not self.changed:
                return refusal
            raise BatchPrivacyBlocked('target_changed')
        # Never beside other sound: a second connection's own sound may go there, but this would play twice.
        result = piece_audio.store(self.uid, self.target, start, pcm, self.level, created, most_beside=0)
        self._taken.append((start, end, self._names(start)[0]))
        return result

    def _names(self, at: float) -> tuple[str, str]:
        return piece_audio.names(self.uid, self.target, at, self.level)

    def _stored_chunks(self, conversation_id: str) -> list[dict]:
        go_session_audio.LISTINGS.inc()
        return storage.list_audio_chunks(self.uid, conversation_id, require_archive=True, include_raw=True)

    def _sound_nearby(self) -> list[tuple[float, float]]:
        """Where the account's other conversations have sound around these pieces, no second twice."""
        # A conversation's time ends with its last words, and its sound can go on a little longer.
        first, last = (datetime.fromtimestamp(at, timezone.utc) for at in self._around)
        reach = timedelta(seconds=UNKNOWN_SECONDS)
        rows = rows_touching(self.client, self.uid, first - reach, last + reach)
        if rows is None:
            raise BatchPrivacyBlocked('too_many_neighbours')  # Not known to be complete: look again another day.
        spans: list[tuple[float, float]] = []
        others = (row['id'] for row in rows if row['id'] != self.target)
        for start, end in sorted(_bounds(chunk) for other in others for chunk in self._stored_chunks(other)):
            if spans and start <= spans[-1][1]:
                spans[-1] = spans[-1][0], max(end, spans[-1][1])
            else:
                spans.append((start, end))
        return spans


def _bounds(chunk: dict) -> tuple[float, float]:
    span = chunk_span(chunk)
    if span is None:
        return chunk['timestamp'], chunk['timestamp'] + UNKNOWN_SECONDS
    return span['start'], span['start'] + span['samples'] / span['sample_rate']


def _save_session(
    uid: str, session: str, origin: str, pieces: list[dict], wavs: dict[str, bytes], consent: int
) -> Tally[str]:
    """What happened to one session's proven pieces, by outcome."""
    owned = go_session.owns_pieces(uid, session, [piece['key'] for piece in pieces])
    if owned is None:
        return Tally(later=len(pieces))
    if not owned:
        return Tally(refused=len(pieces))  # The session or its audio was deleted, or sync was off back then.
    listed = [
        {
            'key': piece['key'],
            'capture_start': piece['start'],
            'capture_end': piece['end'],
            'segments': piece['segments'],
            'audio_uri': 'phone',
        }
        for piece in pieces
    ]
    try:
        tried = go_session_audio.attempt(
            uid,
            session,
            origin,
            listed,
            time.monotonic() + go_session_audio.SAVE_SECONDS,
            make=lambda *args: _ResentSave(*args, wavs=wavs, consent=consent),
        )
    except _Merged:
        return Tally(refused=len(pieces))
    except (DestructiveOperationInProgress, LegalHoldActive):
        return Tally(later=len(pieces))  # An erasure of this owner's is running, or a hold forbids one.
    if tried.outcome in go_session_audio.REFUSED:
        return Tally(refused=len(pieces))
    if tried.outcome not in ('saved', 'unlisted'):  # ``unlisted``: stored, and sending it again changes nothing.
        return Tally(later=len(pieces))
    saved = {key: state for key, state in tried.states.items() if state == 'saved'}
    if saved:
        # Not finished: workerd's own turn for this session, if it has one, is not ours to end.
        go_session.settle_audio(uid, session, saved, finished=False)
    counts = Tally({name: count for name, count in tried.counts.items() if count})
    if left := len(pieces) - counts.total():  # Out of time.
        counts['later'] += left
    return counts


def _window(uid: str, window_id: str) -> tuple[int, str, dict | None, dict | None]:
    """Its page number and its name, and the page and the stretch while a phone may still send it."""
    page, _, name = window_id.partition('.')
    row = audio_resend.read(uid, int(page))
    window = row['windows'].get(name) if row else None
    return int(page), name, row, None if window is None or _given_up(window) else window


def _begin(uid: str, page: int, name: str, window: dict, size: int) -> None:
    today = _today()
    audio_resend.begin(uid, page, name, today, first=window.get('day') != today, size=size)


def turned_away(uid: str, window_id: str) -> None:
    """An upload that was refused before it could be read, for its size or its names. Its day counts like any other."""
    page, name, row, window = _window(uid, window_id)
    if row is not None and window is not None and _consented(uid, row):
        _begin(uid, page, name, window, 0)


def receive(uid: str, window_id: str, paths: list[str], switched_on: Callable[[], bool]) -> Result:
    """The answer for one stretch: a member of ``RESULTS``. Raises when the phone should try again soon.

    Switched off meanwhile, it finishes the recording it is storing and starts no other.
    """
    page, name, row, window = _window(uid, window_id)
    if row is None or window is None:
        WINDOWS.labels('not_needed').inc()
        return 'not_needed'
    if not _consented(uid, row):
        # Not finished: a hold may end, and the list a phone asks for next is empty until then.
        WINDOWS.labels('later').inc()
        return 'later'
    pieces = window['pieces']
    _begin(uid, page, name, window, sum(map(os.path.getsize, paths)))  # First, so that a try that crashes counts too.
    wavs, counted = prove(uid, paths, pieces)
    counts: Tally[str] = Tally(unproven=len(pieces) - len(wavs))
    sessions: dict[tuple[str, str], list[dict]] = {}
    for piece in pieces:
        if piece['key'] in wavs:
            sessions.setdefault((piece['session'], piece['conversation_id']), []).append(piece)
    for (session, origin), group in sessions.items():
        # Read again: proving takes seconds, and the owner may have switched or deleted something meanwhile.
        if switched_on() and _consented(uid, row):
            counts += _save_session(uid, session, origin, group, wavs, row['consent'])
        else:
            counts['later'] += len(group)
    result: Result
    if counts['later']:
        result = 'later'
    elif counts['unproven']:
        result = 'unproven'
        if window.get('attempts', 0) + 1 >= MAX_ATTEMPTS and counted:
            audio_resend.finish(uid, page, name)
        elif counted:
            audio_resend.missed(uid, page, name)
    else:
        result = 'stored' if counts['stored'] or counts['present'] else 'not_needed'
        audio_resend.finish(uid, page, name)
    for outcome, count in counts.items():
        PIECES.labels(outcome).inc(count)
    WINDOWS.labels(result).inc()
    logger.info('event=audio_resend result=%s %s', result, ' '.join(f'{k}={v}' for k, v in sorted(counts.items()) if v))
    return result
