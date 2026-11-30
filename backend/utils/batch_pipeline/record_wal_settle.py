"""Phase 2 of native-record WAL handoff: settle held originals the record already heard.

Phase 1 (``record_wal_handoff``) keeps every submitted original WAL durable on the
server and leaves a pending obligation. The strict PCM comparison it replaced
(``live_upload._covered``) refuses most phone copies of live-streamed audio,
because an independently decoded Opus file and the record's native PCM are not
byte-identical (``audio_bytes_differ`` is about two thirds of fresh refusals).

Settlement asks a weaker, decoder-independent question: *wherever the phone copy
has sound, did the record capture sound at the same moment?* Both sides are
reduced to a 10 ms RMS envelope. Each decoded unit gets **one** clock offset
within ``SEARCH_SECONDS``; at that offset, every 100 ms phone window above the
speech floor needs the record's **median** level over the same 100 ms to be
above the floor or within ``MARGIN_DB`` of the phone window. A single click or
pop cannot move a median, and one offset per unit stops windows from picking
their own best match. Quiet phone windows need no record audio.

Custody does not depend on this check: settlement only runs after phase 1 has
committed every exact original, and the originals stay retained. A wrong
"covered" answer can cost transcript (quiet speech the record missed), never
audio. A wrong "uncovered" answer keeps today's behaviour (the file stays held).
"""

from __future__ import annotations

import io
import logging
import wave
from dataclasses import fields

import numpy as np

from utils.batch_pipeline.contracts import WorkItem

logger = logging.getLogger(__name__)

RATE = 16000
HOP_SAMPLES = 160  # 10 ms envelope resolution
WINDOW_SAMPLES = 1600  # 100 ms phone windows
SPEECH_FLOOR_DBFS = -45.0
MARGIN_DB = 15.0
SEARCH_SECONDS = 0.3
SILENCE_DBFS = -120.0

# Closed vocabulary for logs and metrics.
COVERED = 'covered'
OUTSIDE = 'speech_outside_record'
QUIET = 'record_quiet_where_wal_speech'
NO_RECORD = 'no_record_units'
# Outcomes that depend only on the upload and the record's current units, so a
# memo keyed on both may repeat them. ``check_failed`` is never memoized.
UNCOVERED = frozenset({OUTSIDE, QUIET, NO_RECORD})


def _pcm(wav_bytes: bytes) -> np.ndarray:
    with wave.open(io.BytesIO(wav_bytes), 'rb') as stream:
        if stream.getsampwidth() != 2 or stream.getnchannels() != 1 or stream.getframerate() != RATE:
            raise ValueError('settlement expects 16 kHz mono PCM16')
        raw = stream.readframes(stream.getnframes())
    return np.frombuffer(raw, dtype='<i2').astype(np.float32)


def envelope_db(samples: np.ndarray, hop: int = HOP_SAMPLES) -> np.ndarray:
    """RMS level in dBFS per ``hop`` samples (a partial tail hop is dropped)."""
    count = len(samples) // hop
    if count == 0:
        return np.zeros(0, dtype=np.float32)
    frames = samples[: count * hop].reshape(count, hop)
    rms = np.sqrt(np.mean(frames * frames, axis=1)) / 32768.0
    with np.errstate(divide='ignore'):
        level = 20.0 * np.log10(rms)
    return np.maximum(level, SILENCE_DBFS).astype(np.float32)


class _RecordEnvelope:
    """Record unit envelopes on one clock, fetched lazily and kept small (100 values/s)."""

    def __init__(self, jobs: list[dict], artifacts):
        self._items = [
            WorkItem(**{field.name: job[field.name] for field in fields(WorkItem) if field.name in job})
            for job in sorted(jobs, key=lambda job: (job['capture_at'], job['segment_id']))
        ]
        self._artifacts = artifacts
        self._envelopes: dict[str, np.ndarray] = {}

    def __bool__(self):
        return bool(self._items)

    def overlapping(self, start: float, end: float):
        return [
            item for item in self._items if item.capture_at < end and item.capture_at + item.duration_seconds > start
        ]

    def _envelope(self, item) -> np.ndarray:
        key = item.segment_id
        if key not in self._envelopes:
            self._envelopes[key] = envelope_db(_pcm(self._artifacts.fetch_audio(item)))
        return self._envelopes[key]

    def track(self, start: float, count: int) -> np.ndarray:
        """Record level (dBFS) per 10 ms hop from ``start``; NaN where no unit covers the hop."""
        out = np.full(count, np.nan, dtype=np.float32)
        end = start + count * HOP_SAMPLES / RATE
        for item in self.overlapping(start, end):
            env = self._envelope(item)
            offset = int(round((item.capture_at - start) * RATE / HOP_SAMPLES))
            lo, hi = max(0, offset), min(count, offset + len(env))
            if hi > lo:
                out[lo:hi] = np.where(np.isnan(out[lo:hi]), env[lo - offset : hi - offset], out[lo:hi])
        return out


def _unit_outcome(levels: np.ndarray, starts: np.ndarray, record: np.ndarray, pad: int) -> str:
    """Best single offset for one unit: COVERED when every speech window is heard there."""
    hops = WINDOW_SAMPLES // HOP_SAMPLES
    best, best_reason = -1, OUTSIDE
    # Nearest offsets first, so ties keep the smallest clock correction.
    for lag in sorted(range(-pad, pad + 1), key=abs):
        index = pad + lag + starts[:, None] + np.arange(hops)[None, :]
        window = record[index]
        missing = np.isnan(window).any(axis=1)
        with np.errstate(invalid='ignore'):
            median = np.median(np.where(np.isnan(window), SILENCE_DBFS, window), axis=1)
        heard = ~missing & ((median >= SPEECH_FLOOR_DBFS) | (median >= levels - MARGIN_DB))
        count = int(heard.sum())
        if count == len(levels):
            return COVERED
        if count > best:
            best, best_reason = count, (OUTSIDE if missing[~heard].any() else QUIET)
    return best_reason


def envelope_coverage(units, jobs: list[dict], artifacts) -> tuple[str, float]:
    """``(outcome, speech_seconds)`` for decoded phone ``units`` against record ``jobs``.

    ``units`` yields objects with ``wav``, ``capture_at`` and ``duration_seconds``
    (``capture_decode.decode_units``). Stops at the first uncovered unit.
    """
    record = _RecordEnvelope(jobs, artifacts)
    pad = int(round(SEARCH_SECONDS * RATE / HOP_SAMPLES))
    hops = WINDOW_SAMPLES // HOP_SAMPLES
    speech_seconds = 0.0
    for unit in units:
        pcm = _pcm(unit.wav)
        levels = envelope_db(pcm, WINDOW_SAMPLES)
        speech = np.flatnonzero(levels >= SPEECH_FLOOR_DBFS)
        if not len(speech):
            continue
        if not record:
            return NO_RECORD, speech_seconds
        count = len(levels) * hops
        track = record.track(unit.capture_at - pad * HOP_SAMPLES / RATE, count + 2 * pad)
        outcome = _unit_outcome(levels[speech], speech * hops, track, pad)
        if outcome != COVERED:
            return outcome, speech_seconds
        speech_seconds += len(speech) * WINDOW_SAMPLES / RATE
    return COVERED, speech_seconds
