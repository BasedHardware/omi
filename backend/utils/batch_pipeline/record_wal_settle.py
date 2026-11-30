"""Phase 2 of native-record WAL handoff: settle held originals the record already heard.

Phase 1 (``record_wal_handoff``) keeps every submitted original WAL durable on the
server and leaves a pending obligation. The strict PCM comparison it replaced
(``live_upload._covered``) refuses most phone copies of live-streamed audio,
because an independently decoded Opus file and the record's native PCM are not
byte-identical (``audio_bytes_differ`` is about two thirds of fresh refusals).

Settlement asks a weaker, decoder-independent question: *wherever the phone copy
has sound, did the record capture sound at the same moment?* Both sides are
reduced to a 10 ms RMS envelope. A 100 ms phone window above the speech floor is
covered when the record's loudest envelope point within ``SEARCH_SECONDS`` of it
is above the floor or within ``MARGIN_DB`` of the phone window. Quiet phone
windows need no record audio.

Custody does not depend on this check: settlement only runs after phase 1 has
committed every exact original, and the originals stay retained. A wrong
"covered" answer can cost transcript (quiet speech the record missed), never
audio. A wrong "uncovered" answer keeps today's behaviour (the file stays held).
"""

from __future__ import annotations

import io
import logging
import math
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

    def peak_db(self, start: float, end: float) -> float | None:
        """Loudest record envelope point in [start, end), or None when no unit covers any of it."""
        best = None
        for item in self.overlapping(start, end):
            env = self._envelope(item)
            lo = max(0, int(math.floor((start - item.capture_at) * RATE / HOP_SAMPLES)))
            hi = min(len(env), int(math.ceil((end - item.capture_at) * RATE / HOP_SAMPLES)))
            if hi > lo:
                peak = float(env[lo:hi].max())
                best = peak if best is None else max(best, peak)
        return best


def envelope_coverage(units, jobs: list[dict], artifacts) -> tuple[str, float]:
    """``(outcome, speech_seconds)`` for decoded phone ``units`` against record ``jobs``.

    ``units`` yields objects with ``wav``, ``capture_at`` and ``duration_seconds``
    (``capture_decode.decode_units``). Stops at the first uncovered speech window.
    """
    record = _RecordEnvelope(jobs, artifacts)
    speech_seconds = 0.0
    for unit in units:
        wal_env = envelope_db(_pcm(unit.wav), WINDOW_SAMPLES)
        for index, level in enumerate(wal_env):
            if level < SPEECH_FLOOR_DBFS:
                continue
            if not record:
                return NO_RECORD, speech_seconds
            start = unit.capture_at + index * WINDOW_SAMPLES / RATE
            end = start + WINDOW_SAMPLES / RATE
            peak = record.peak_db(start - SEARCH_SECONDS, end + SEARCH_SECONDS)
            if peak is None:
                return OUTSIDE, speech_seconds
            if peak < SPEECH_FLOOR_DBFS and peak < level - MARGIN_DB:
                return QUIET, speech_seconds
            speech_seconds += WINDOW_SAMPLES / RATE
    return COVERED, speech_seconds
