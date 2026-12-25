"""Whether Go Batch has dealt with the end of a recording that Python does not hold.

Go takes late phone audio and moves the end of the conversation past everything Python stored, so a Python
record would wait forever for a tail it will never receive. That wait ends only when workerd accounts for the
whole tail, piece by piece, and the pieces have not changed for two hours. Anything else, no answer included,
keeps the record waiting: its audio is stored, and a guess would lose the tail or recognize it twice.
"""

import hashlib
import json
import math
from collections import Counter as Tally
from datetime import datetime

from prometheus_client import Counter

from config.record_drain import TAIL_NOT_DURABLE, record_go_tail_since
from utils.batch_pipeline import go_session
from utils.executors import run_blocking, sync_executor

# A record refused after comparing its decoded audio is compared again when this, its audio or Go's pieces change.
# Change it together with the comparison or the decoder.
RULE = 'go-tail-1'
QUIET_SECONDS = 2 * 3600
LONGEST_QUESTION_SECONDS = 24 * 3600
SHORTEST_QUESTION_SECONDS = 60
MAX_QUESTIONS = 32
SLACK_SECONDS = 0.1  # As in validate_record_tail.
# Phone files are timed to the whole second, so in an unbroken row a gap of up to this is paid back by later overlaps.
PHONE_CLOCK_SECONDS = 1.0
# Go recognized these or found nothing to recognize. A state this build does not know is not one of them.
SETTLED = frozenset({'text', 'silence', 'no_words'})
# In this order one of them names the wait. speech_no_text: speech was measured, and no words came back.
UNSETTLED = ('working', 'failed', 'unknown', 'speech_no_text')

ATTEMPTS = Counter(
    'omi_batch_record_go_tail_attempts_total',
    'Record admissions whose audio ends before the conversation does, by what Go Batch says of the tail',
    ['outcome'],
)
SECONDS = Counter(
    'omi_batch_record_go_tail_seconds_total',
    'Tail seconds left to Go Batch, by what became of them; gap: before or between its pieces, held by nobody',
    ['state'],
)


class TailWait(Exception):
    """The tail is not proven to be handled. ``outcome`` says why."""

    def __init__(self, outcome):
        super().__init__(outcome)
        self.outcome = outcome


def _epoch(value):
    return value.timestamp() if isinstance(value, datetime) and value.tzinfo is not None else None


def _piece(row):
    key, start, end, state = row['key'], row['start'], row['end'], row['state']
    if not isinstance(key, str) or not isinstance(state, str) or type(start) is bool or type(end) is bool:
        raise ValueError
    start, end = float(start), float(end)
    if not key or not math.isfinite(start) or not math.isfinite(end) or end <= start:
        raise ValueError
    return key, (start, end, state)


def read_pieces(uid, recording, start, end):
    """``{key: (start, end, state)}``: all audio Go holds of this stretch of the recording."""
    found = {}
    windows = [(start, end)]
    for _ in range(MAX_QUESTIONS):
        if not windows:
            return found
        left, right = windows.pop()
        if right - left <= LONGEST_QUESTION_SECONDS:
            try:
                reply = go_session.session_pieces(uid, {**recording, 'start': left, 'end': right})
            except go_session.GoAdmissionUnavailable:
                raise TailWait('unavailable') from None
            if reply.get('gone') is True:
                raise TailWait('gone')
            if reply.get('too_many') is not True:
                try:
                    pieces = dict(_piece(row) for row in reply['pieces'])
                except (KeyError, TypeError, ValueError):
                    raise TailWait('unavailable') from None
                if any(found.get(key, piece) != piece for key, piece in pieces.items()):
                    raise TailWait('working')  # It changed between two questions.
                found.update(pieces)
                continue
        middle = (left + right) / 2
        if middle - left < SHORTEST_QUESTION_SECONDS:
            break
        windows += [(middle, right), (left, middle)]
    raise TailWait('too_many')


def _digest(pieces):
    held = sorted([key, start, end] for key, (start, end, _) in pieces.items())
    return hashlib.sha256(json.dumps(held).encode()).hexdigest()


class GoTail:
    """The tail of one recording during one admission attempt. Asks workerd at most once."""

    def __init__(self, pending, current, chunks, proof, *, now):
        """``proof`` names everything that decides what the audio decodes to. None: it cannot be named."""
        self.pending, self.current, self.chunks, self.proof, self.now = pending, current, chunks, proof, now
        self.pieces = None
        self.finish = self.quiet = 0.0
        self.asks = False
        since, started = record_go_tail_since(), _epoch(current.get('started_at'))
        accepted = _epoch(current.get('go_batch_last_accepted_at'))  # None: Go never took audio of this recording.
        finishes = [_epoch(row.get('finished_at')) for row in (current, pending['record_snapshot'])]
        finishes = [finish for finish in finishes if finish is not None]
        if since is None or started is None or accepted is None or not finishes or proof is None:
            return
        self.finish = max(finishes)
        self.quiet = max(self.finish, accepted)
        self.asks = started >= since and self.finish <= now

    async def excuses(self, refusal, units=None):
        """Whether this refusal of the tail may be dropped. ``units`` is Python's own decoded audio.

        Without it the answer only says whether decoding is worth it. The proof needs it.
        """
        if str(refusal) != TAIL_NOT_DURABLE or not self.asks:
            return False
        try:
            if self.pieces is None:
                self.pieces = await run_blocking(sync_executor, self._read)
            self._settled(self.pieces, refusal)
            if units is not None:
                for state, seconds in self._compared(refusal, units).items():
                    SECONDS.labels(state).inc(seconds)
                ATTEMPTS.labels('handled').inc()
        except TailWait as wait:
            ATTEMPTS.labels(wait.outcome).inc()
            return False
        return True

    def _read(self):
        recording = {
            'conversation_id': self.pending['conversation_id'],
            'source': self.current.get('source') or 'omi',
            'client_device_id': self.current.get('client_device_id') or '',
        }
        start = min(float(chunk['timestamp']) for chunk in self.chunks)
        if start >= self.finish:
            raise TailWait('short')
        return read_pieces(self.pending['owner_id'], recording, start, self.finish)

    def _settled(self, pieces, refusal):
        digest = _digest(pieces)
        before = self.pending.get('record_go_tail') or {}
        kept = before if before.get('digest') == digest else {'digest': digest, 'since': self.now}
        # The drain stores this on the job, so the next attempt knows how long the pieces have been the same.
        setattr(refusal, 'go_tail', kept)
        states = {state for _, _, state in pieces.values()}
        for state in UNSETTLED:
            if state in states:
                raise TailWait(state)
        if not states <= SETTLED:
            raise TailWait('unknown')
        if self.now < max(kept['since'], self.quiet) + QUIET_SECONDS:
            raise TailWait('recent')
        if kept.get('proof') == self.proof:
            raise TailWait(kept['refused'])

    def _compared(self, refusal, units):
        try:
            return self._beyond(self.pieces, units)
        except TailWait as wait:
            # The same pieces and the same audio would be refused again after downloading all of it.
            setattr(refusal, 'go_tail', {**getattr(refusal, 'go_tail'), 'proof': self.proof, 'refused': wait.outcome})
            raise

    def _beyond(self, pieces, units):
        """Seconds of the tail by state, with the gaps passed over.

        Raises unless the pieces cover all of the tail and nothing that Python holds:
        Python would recognize and bill shared audio again, and its projection replaces Go's lines there.
        """
        pieces = sorted(pieces.values())
        for start, end, _ in pieces:
            if any(min(end, at + length) - max(start, at) > SLACK_SECONDS for at, length, _ in units):
                raise TailWait('overlap')
        reached = units[-1][0] + units[-1][1]
        missing = 0.0
        handled = Tally()
        for start, end, state in pieces:
            if end <= reached:
                continue
            missing = max(0.0, missing + start - reached)
            if missing > PHONE_CLOCK_SECONDS:
                raise TailWait('hole')
            if start > reached:
                handled['gap'] += start - reached
            handled[state] += end - max(start, reached)
            reached = end
        if reached + SLACK_SECONDS < self.finish:
            raise TailWait('hole')
        return handled
