"""Save playable audio from a phone's own files, for transcribed pieces that have none stored.

A piece's key names its owner, its start and the exact decoded sound (``go_session.chunk_key``). A file is therefore
never trusted for its name: its sound is stored only where it reproduces a key the server asked for. Everything about
the conversation (deletions, the owner's settings, words that are gone, erasure) is decided by ``go_session_audio``.
This path is stricter in three ways: accounts ``audio_resend.consent`` leaves alone get and store nothing, a merged
recording stays as it is, and so does what the owner deleted from a recording (``deleted_spans``).
Nothing here transcribes, creates a conversation or spends an allowance.
"""

import logging
import os
import shutil
import sys
import time
from collections import Counter as Tally
from datetime import datetime, timezone
from tempfile import TemporaryDirectory
from typing import Any, Callable, Literal, get_args

from fastapi import HTTPException
from prometheus_client import Counter

from database import audio_resend
from database.audio_timeline import chunk_span
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.conversation_disclosure import disclose
from database.legal_holds import DestructiveOperationInProgress
from utils.batch_pipeline import go_session, go_session_audio, piece_audio
from utils.batch_pipeline.audio import RATE, AudioUnit, audio_unit
from utils.batch_pipeline.capture_decode import decode_units, validated_frame_count
from utils.other import storage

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
MAX_FRAMES = 200_000  # Two files of fifteen minutes in 10 ms frames and some room, before anything is decoded.
WAV_HEADER = 44
# One device's files start at whole seconds, so neighbours can overlap by up to a second.
SIDE_BY_SIDE = 2.0
# A stored chunk without a known length is assumed to last this long, the longest piece there is.
UNKNOWN_SECONDS = 310.0
SAME_START = piece_audio.TOLERANCE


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
    time, nobody can tell the files apart, and a miss says nothing about the sound the phone has.
    """
    if sum(map(_frames, paths)) > MAX_FRAMES:
        return {}, True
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


def _frames(path: str) -> int:
    try:
        return validated_frame_count(path)
    except ValueError:
        return 0  # Broken: ``_decode`` refuses it before it decodes anything.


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


class _ResentSave(go_session_audio.Save):
    """A save that takes a piece's sound from the phone and never puts it over sound the conversation has."""

    def __init__(self, *args, wavs: dict[str, bytes]):
        super().__init__(*args)
        if self.target != self.origin:
            raise _Merged
        whole = len(self.segments)
        self.segments = _undeleted(self.uid, self.row, self.segments)
        self.cut = len(self.segments) < whole
        self.wavs = wavs
        self._taken: list[tuple[float, float]] | None = None

    def run(self, pieces):
        if self.cut:
            # A line split after it was transcribed can hide that a part is gone: store line by line, never whole.
            pieces = [{**piece, 'segments': sys.maxsize} for piece in pieces]
        return super().run(pieces)

    def fetch(self, item) -> bytes:
        return self.wavs[item.segment_id]

    def store(self, start: float, pcm: bytes, created: Callable[[Any], None]) -> str:
        if self._taken is None:
            self._taken = [_bounds(chunk) for chunk in self._stored_chunks()]
        end = start + len(pcm) / (2 * RATE)
        # The same start is an earlier try or other sound under this name: ``piece_audio.store`` tells them apart. So
        # is what follows it without a gap: that is how it adds what a shorter one lacks.
        at, others = start, sorted(self._taken)
        while same := next((span for span in others if abs(span[0] - at) <= SAME_START), None):
            others.remove(same)
            at = same[1]
        if any(a < end - SAME_START and b > start + SAME_START for a, b in others):
            return 'conflict'
        result = super().store(start, pcm, created)
        self._taken.append((start, end))
        return result

    def _stored_chunks(self) -> list[dict]:
        go_session_audio.LISTINGS.inc()
        return storage.list_audio_chunks(self.uid, self.target, require_archive=True, include_raw=True)


def _bounds(chunk: dict) -> tuple[float, float]:
    span = chunk_span(chunk)
    if span is None:
        return chunk['timestamp'], chunk['timestamp'] + UNKNOWN_SECONDS
    return span['start'], span['start'] + span['samples'] / span['sample_rate']


def _save_session(uid: str, session: str, origin: str, pieces: list[dict], wavs: dict[str, bytes]) -> Tally[str]:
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
            make=lambda *args: _ResentSave(*args, wavs=wavs),
        )
    except _Merged:
        return Tally(refused=len(pieces))
    except DestructiveOperationInProgress:
        return Tally(later=len(pieces))  # An erasure of this owner's is running.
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


def receive(uid: str, window_id: str, paths: list[str]) -> Result:
    """The answer for one stretch: a member of ``RESULTS``. Raises when the phone should try again soon."""
    page, _, name = window_id.partition('.')
    row = audio_resend.read(uid, int(page))
    window = row['windows'].get(name) if row else None
    if row is None or window is None or _given_up(window):
        WINDOWS.labels('not_needed').inc()
        return 'not_needed'
    if not _consented(uid, row):
        # Not finished: a hold may end, and the list a phone asks for next is empty until then.
        WINDOWS.labels('later').inc()
        return 'later'
    pieces = window['pieces']
    # First, so that a try that crashes counts too.
    today, size = _today(), sum(map(os.path.getsize, paths))
    audio_resend.begin(uid, int(page), name, today, first=window.get('day') != today, size=size)
    wavs, counted = prove(uid, paths, pieces)
    counts: Tally[str] = Tally(unproven=len(pieces) - len(wavs))
    sessions: dict[tuple[str, str], list[dict]] = {}
    for piece in pieces:
        if piece['key'] in wavs:
            sessions.setdefault((piece['session'], piece['conversation_id']), []).append(piece)
    for (session, origin), group in sessions.items():
        # Read again: proving takes seconds, and the owner may have switched or deleted something meanwhile.
        counts += _save_session(uid, session, origin, group, wavs) if _consented(uid, row) else Tally(later=len(group))
    result: Result
    if counts['later']:
        result = 'later'
    elif counts['unproven']:
        result = 'unproven'
        if window.get('attempts', 0) + 1 >= MAX_ATTEMPTS and counted:
            audio_resend.finish(uid, int(page), name)
        elif counted:
            audio_resend.missed(uid, int(page), name)
    else:
        result = 'stored' if counts['stored'] or counts['present'] else 'not_needed'
        audio_resend.finish(uid, int(page), name)
    for outcome, count in counts.items():
        PIECES.labels(outcome).inc(count)
    WINDOWS.labels(result).inc()
    logger.info('event=audio_resend result=%s %s', result, ' '.join(f'{k}={v}' for k, v in sorted(counts.items()) if v))
    return result
