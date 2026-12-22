"""Phase 2 of native-record WAL handoff: settle held originals the record already heard.

Phase 1 (``record_wal_handoff``) keeps every submitted original WAL durable on the
server and leaves a pending obligation. The strict PCM comparison it replaced
(``live_upload._covered``) refuses most phone copies of live-streamed audio,
because an independently decoded Opus file and the record's native PCM are not
byte-identical (``audio_bytes_differ`` is about two thirds of fresh refusals).

Settlement (proof ``record_envelope_v2``) asks a decoder-independent question:
*wherever the phone copy has sound, did the record capture the same sound at the
same moment?* Each decoded unit gets **one** clock offset within
``SEARCH_SECONDS``. At that offset two rules must hold:

* **Level.** In every 100 ms phone window above the speech floor (the final
  partial window included), at least ``HEARD_SHARE`` of the copy's loud 10 ms
  hops must have record sound at the same hop: above the floor or within
  ``MARGIN_DB`` of the copy. One click per window cannot pass.
* **Shape.** Every 500 ms sliding block (every 100 ms, the last ending at the
  unit's end) that contains speech must match the record's spectro-temporal
  pattern: 10 log-mel band energies per 10 ms hop, each band's mean over the
  block removed (gain, tilt and EQ cancel), Pearson-correlated at or above
  ``SHAPE_MIN``. Unrelated audio at the same moment, another voice, babble or
  steady noise, does not correlate.
* A unit shorter than 250 ms with speech, or whose speech is too sparse for any
  shape block, is too short to prove and holds.

Calibration (``backend/testing/record_wal_settle_calibration.py``, public
LibriSpeech pairs through real Opus at 12/24 kbps with gain and offset jitter):
no false rejects on 176 true pairs; no false accepts on 279 unrelated-speaker,
babble, steady-noise and tail-only pairs; 1 of 44 one-second replaced stretches
accepted. Known limit: a 60-150 ms tail replaced at the very end of a unit whose
preceding audio matches is diluted in the last block and passes. The level rule
alone (v1) accepted 119 of the 279.

Custody does not depend on this check: settlement only runs after phase 1 has
committed every exact original, and the originals stay retained. An ambiguous
or failed check holds the file.
"""

from __future__ import annotations

import io
import logging
import time
import wave
from dataclasses import dataclass, fields

import numpy as np

from utils.batch_pipeline.contracts import WorkItem

logger = logging.getLogger(__name__)

RATE = 16000
HOP_SAMPLES = 160  # 10 ms envelope resolution
WINDOW_SAMPLES = 1600  # 100 ms phone windows
BLOCK_HOPS = 50  # 500 ms shape blocks
BLOCK_STRIDE = 10  # every 100 ms
FRAME_SAMPLES = 320  # 20 ms analysis frame per hop
BANDS = 10
BAND_MIN_HZ, BAND_MAX_HZ = 100.0, 4000.0
SPEECH_FLOOR_DBFS = -45.0
MARGIN_DB = 15.0
HEARD_SHARE = 0.8  # of a speech window's loud 10 ms hops
SHAPE_MIN = 0.5
MIN_UNIT_HOPS = 25  # a unit under 250 ms with speech is too short to prove: it holds
MIN_SPEECH_HOPS = 3  # a shape block needs at least this much speech to be judged
SEARCH_SECONDS = 0.3
SILENCE_DBFS = -120.0
CHUNK_HOPS = 6000  # record features are computed 60 s at a time
# One read budget per upload for settlement (the shadow uses a shorter deadline).
READ_MAX_BYTES = 256 * 1024 * 1024
READ_MAX_OBJECTS = 8
READ_DEADLINE_SECONDS = 30.0

# Closed vocabulary for logs and metrics.
COVERED = 'covered'
OUTSIDE = 'speech_outside_record'
QUIET = 'record_quiet_where_wal_speech'
DIFFERS = 'record_audio_differs'
TOO_SHORT = 'speech_too_short_to_prove'
NO_RECORD = 'no_record_units'
# Outcomes that depend only on the upload and the record's current units, so a
# memo keyed on both may repeat them. ``check_failed`` is never memoized.
UNCOVERED = frozenset({OUTSIDE, QUIET, DIFFERS, TOO_SHORT, NO_RECORD})


@dataclass(frozen=True)
class Verdict:
    """``outcome`` is the v2 proof; ``level_outcome`` the level rule alone (v1), for shadow comparison."""

    outcome: str
    level_outcome: str
    speech_seconds: float


def _pcm(wav_bytes: bytes) -> np.ndarray:
    with wave.open(io.BytesIO(wav_bytes), 'rb') as stream:
        if stream.getsampwidth() != 2 or stream.getnchannels() != 1 or stream.getframerate() != RATE:
            raise ValueError('settlement expects 16 kHz mono PCM16')
        raw = stream.readframes(stream.getnframes())
    return np.frombuffer(raw, dtype='<i2')


def envelope_db(samples: np.ndarray, size: int = HOP_SAMPLES) -> np.ndarray:
    """RMS level in dBFS per ``size`` samples; a partial tail counts over the samples it has."""
    count = -(-len(samples) // size)
    if count == 0:
        return np.zeros(0, dtype=np.float32)
    padded = np.zeros(count * size, dtype=np.float32)
    padded[: len(samples)] = samples
    lengths = np.full(count, size, dtype=np.float32)
    lengths[-1] = len(samples) - (count - 1) * size
    rms = np.sqrt(np.sum(padded.reshape(count, size) ** 2, axis=1) / lengths) / 32768.0
    with np.errstate(divide='ignore'):
        level = 20.0 * np.log10(rms)
    return np.maximum(level, SILENCE_DBFS).astype(np.float32)


def _mel(hz):
    return 2595.0 * np.log10(1.0 + hz / 700.0)


def _filterbank() -> np.ndarray:
    edges = np.linspace(_mel(BAND_MIN_HZ), _mel(BAND_MAX_HZ), BANDS + 2)
    edges = 700.0 * (10 ** (edges / 2595.0) - 1.0)
    freqs = np.fft.rfftfreq(FRAME_SAMPLES, 1.0 / RATE)
    bank = np.zeros((len(freqs), BANDS), dtype=np.float32)
    for band in range(BANDS):
        low, mid, high = edges[band : band + 3]
        bank[:, band] = np.maximum(0.0, np.minimum((freqs - low) / (mid - low), (high - freqs) / (high - mid)))
    return bank


_BANK = _filterbank()
_TAPER = np.hanning(FRAME_SAMPLES).astype(np.float32)


def band_features(samples: np.ndarray) -> np.ndarray:
    """``(hops, BANDS)`` log band energy per 10 ms hop, computed in bounded chunks."""
    count = -(-len(samples) // HOP_SAMPLES)
    out = np.zeros((count, BANDS), dtype=np.float32)
    for first in range(0, count, CHUNK_HOPS):
        last = min(count, first + CHUNK_HOPS)
        span = np.zeros((last - first) * HOP_SAMPLES + FRAME_SAMPLES, dtype=np.float32)
        piece = samples[first * HOP_SAMPLES : last * HOP_SAMPLES + FRAME_SAMPLES - HOP_SAMPLES]
        span[: len(piece)] = piece
        index = np.arange(last - first)[:, None] * HOP_SAMPLES + np.arange(FRAME_SAMPLES)[None, :]
        power = np.abs(np.fft.rfft(span[index] * _TAPER, axis=1)) ** 2
        out[first:last] = np.log(power @ _BANK + 1.0)
    return out


def _check_deadline(read_budget) -> None:
    """The budget's wall clock bounds decode and feature work too, not only reads."""
    if read_budget is not None:
        read_budget.timeout(1)  # raises ArtifactReadLimit once the deadline has passed


def read_budget(deadline_seconds: float = READ_DEADLINE_SECONDS):
    from utils.batch_pipeline.artifact_reads import ArtifactReadBudget

    return ArtifactReadBudget(time.monotonic() + deadline_seconds, READ_MAX_BYTES, READ_MAX_OBJECTS)


class _RecordEnvelope:
    """Record units on one clock, fetched lazily; features are computed only for the hops asked for."""

    def __init__(self, jobs: list[dict], artifacts, read_budget=None):
        self._items = [
            WorkItem(**{field.name: job[field.name] for field in fields(WorkItem) if field.name in job})
            for job in sorted(jobs, key=lambda job: (job['capture_at'], job['segment_id']))
        ]
        self._artifacts = artifacts
        self._budget = read_budget
        self._samples: dict[str, np.ndarray] = {}

    def __bool__(self):
        return bool(self._items)

    def overlapping(self, start: float, end: float):
        return [
            item for item in self._items if item.capture_at < end and item.capture_at + item.duration_seconds > start
        ]

    def _unit(self, item) -> np.ndarray:
        key = item.segment_id
        if key not in self._samples:
            _check_deadline(self._budget)
            if self._budget is None:
                body = self._artifacts.fetch_audio(item)
            else:
                body = self._artifacts.fetch_audio(item, read_budget=self._budget)
            self._samples[key] = _pcm(body)
        return self._samples[key]

    def track(self, start: float, count: int) -> tuple[np.ndarray, np.ndarray]:
        """Record level and bands per 10 ms hop from ``start``; NaN where no unit covers the hop."""
        levels = np.full(count, np.nan, dtype=np.float32)
        bands = np.full((count, BANDS), np.nan, dtype=np.float32)
        end = start + count * HOP_SAMPLES / RATE
        items = self.overlapping(start, end)
        # Upload units arrive in clock order: keep only the record audio this window can still use.
        needed = {item.segment_id for item in items}
        self._samples = {key: samples for key, samples in self._samples.items() if key in needed}
        for item in items:
            samples = self._unit(item)
            offset = int(round((item.capture_at - start) * RATE / HOP_SAMPLES))
            low, high = max(0, offset), min(count, offset + -(-len(samples) // HOP_SAMPLES))
            if high > low:
                # Hop-aligned, with the last analysis frame's tail, so values equal the whole unit's.
                first, last = low - offset, high - offset
                env = envelope_db(samples[first * HOP_SAMPLES : last * HOP_SAMPLES])
                tail = last * HOP_SAMPLES + FRAME_SAMPLES - HOP_SAMPLES
                feat = band_features(samples[first * HOP_SAMPLES : tail])[: last - first]
                levels[low:high] = np.fmax(levels[low:high], env)  # NaN-aware
                fill = np.isnan(bands[low:high, 0])
                bands[low:high][fill] = feat[fill]
        return levels, bands


def _correlation(upload: np.ndarray, record: np.ndarray) -> float:
    upload = upload - upload.mean(axis=0)
    record = record - record.mean(axis=0)
    scale = np.sqrt(float(np.sum(upload * upload)) * float(np.sum(record * record)))
    return float(np.sum(upload * record)) / scale if scale > 0 else 0.0


def _blocks(hop_levels: np.ndarray) -> list[tuple[int, int]]:
    """Sliding shape blocks (``BLOCK_HOPS`` long, every ``BLOCK_STRIDE`` hops, the last
    one ending at the unit's end) that hold enough speech to judge. A unit shorter
    than one block (at least ``MIN_UNIT_HOPS``) is a single block."""
    count = len(hop_levels)
    length = min(BLOCK_HOPS, count)
    starts = sorted(set(range(0, count - length + 1, BLOCK_STRIDE)) | {count - length})
    return [
        (low, low + length)
        for low in starts
        if int(np.sum(hop_levels[low : low + length] >= SPEECH_FLOOR_DBFS)) >= MIN_SPEECH_HOPS
    ]


def _unit_verdict(pcm: np.ndarray, record_levels: np.ndarray, record_bands: np.ndarray, pad: int):
    """``(outcome, level_outcome)`` for one unit at its best single offset."""
    hops = WINDOW_SAMPLES // HOP_SAMPLES
    windows = envelope_db(pcm, WINDOW_SAMPLES)
    speech = np.flatnonzero(windows >= SPEECH_FLOOR_DBFS)
    # Hops of each speech window, compared hop by hop: the record must have sound
    # in most of the copy's loud 10 ms hops (one click per window cannot pass).
    # Hops past the unit's end (final partial window) are not loud, so the tail
    # is judged on the samples it has.
    index = speech[:, None] * hops + np.arange(hops)[None, :]
    hop_levels = envelope_db(pcm)
    upload = hop_levels[np.minimum(index, len(hop_levels) - 1)]
    loud = (index < len(hop_levels)) & (upload >= SPEECH_FLOOR_DBFS)
    needed = np.ceil(HEARD_SHARE * loud.sum(axis=1))
    upload_bands = band_features(pcm)
    blocks = _blocks(hop_levels)
    best, level_reason, shape_failed = -1, OUTSIDE, False
    for lag in sorted(range(-pad, pad + 1), key=abs):  # nearest offsets first
        record = record_levels[pad + lag + index]
        missing = (np.isnan(record) & loud).any(axis=1)
        with np.errstate(invalid='ignore'):
            heard_hops = loud & ((record >= SPEECH_FLOOR_DBFS) | (record >= upload - MARGIN_DB))
        heard = heard_hops.sum(axis=1) >= needed
        count = int(heard.sum())
        if count < len(speech):
            if count > best:
                best, level_reason = count, (OUTSIDE if missing[~heard].any() else QUIET)
            continue
        if len(hop_levels) < MIN_UNIT_HOPS or not blocks:
            # Too few 10 ms rows (a short unit, or speech too sparse for any block)
            # for a shape correlation to tell a copy from other audio: hold.
            return TOO_SHORT, COVERED
        if all(
            _block_matches(upload_bands[low:high], record_bands[pad + lag + low : pad + lag + high])
            for low, high in blocks
        ):
            return COVERED, COVERED
        shape_failed = True
    return (DIFFERS if shape_failed else level_reason), (COVERED if shape_failed else level_reason)


def _block_matches(upload: np.ndarray, record: np.ndarray) -> bool:
    known = ~np.isnan(record[:, 0])
    return int(known.sum()) >= MIN_SPEECH_HOPS and _correlation(upload[known], record[known]) >= SHAPE_MIN


def envelope_coverage(units, jobs: list[dict], artifacts, read_budget=None) -> Verdict:
    """v2 verdict for decoded phone ``units`` against record ``jobs``.

    ``units`` yields objects with ``wav``, ``capture_at`` and ``duration_seconds``
    (``capture_decode.decode_units``). Stops at the first unit the v2 proof does
    not cover; ``level_outcome`` then reports the level rule (v1) for the units seen.
    """
    record = _RecordEnvelope(jobs, artifacts, read_budget)
    pad = int(round(SEARCH_SECONDS * RATE / HOP_SAMPLES))
    hops = WINDOW_SAMPLES // HOP_SAMPLES
    speech_seconds = 0.0
    level_outcome = COVERED
    for unit in units:
        _check_deadline(read_budget)
        pcm = _pcm(unit.wav).astype(np.float32)
        speech_windows = int(np.sum(envelope_db(pcm, WINDOW_SAMPLES) >= SPEECH_FLOOR_DBFS))
        if not speech_windows:
            continue
        if not record:
            return Verdict(NO_RECORD, NO_RECORD, speech_seconds)
        count = -(-len(pcm) // WINDOW_SAMPLES) * hops
        levels, bands = record.track(unit.capture_at - pad * HOP_SAMPLES / RATE, count + 2 * pad)
        outcome, unit_level = _unit_verdict(pcm, levels, bands, pad)
        if level_outcome == COVERED:
            level_outcome = unit_level
        if outcome != COVERED:
            return Verdict(outcome, level_outcome, speech_seconds)
        speech_seconds += speech_windows * WINDOW_SAMPLES / RATE
    return Verdict(COVERED, level_outcome, speech_seconds)
