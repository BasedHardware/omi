"""Calibrate the WAL settle proof (``record_wal_settle``) on independently labeled public pairs.

Usage (from backend/, libopus on the loader path for real Opus round trips):

    DYLD_LIBRARY_PATH=/opt/homebrew/lib .venv/bin/python -I testing/record_wal_settle_calibration.py

Audio: the public LibriSpeech fixtures under ``testing/pipeline_lab/speakers/fixtures/public-libri``
(CC BY 4.0). No user data. Prints counts only.

Labels are constructed, not inferred:

* **true** (must cover): the record is the clip; the phone copy is the same clip through an Opus
  round trip at 12 or 24 kbps, with gain jitter of +/-6 dB and clock offset of up to +/-120 ms.
  ``true_tail`` does the same for units whose final block is under 250 ms.
* **false** (must not cover), at the same clock, level-matched to the phone copy:
  ``other_speaker`` (every other clip, same-gender pairs included), ``babble`` (three other talkers
  summed), ``steady_noise``, ``stretch_replaced`` (one second of the record replaced by another
  talker), ``tail_replaced`` (the final 60-150 ms replaced by another talker).

For each class it reports how often v2 (level + shape) and v1 (level only) answer covered:
false rejects for the true classes, false accepts for the false classes.
"""

from __future__ import annotations

import glob
import io
import os
import sys
import wave
from collections import defaultdict
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from utils.batch_pipeline import record_wal_settle as settle  # noqa: E402

RATE = settle.RATE
FIXTURES = os.path.join(os.path.dirname(__file__), 'pipeline_lab/speakers/fixtures/public-libri')
UNIT_SECONDS = 6


def _wav(samples):
    buffer = io.BytesIO()
    with wave.open(buffer, 'wb') as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(RATE)
        stream.writeframes(np.clip(np.asarray(samples), -32768, 32767).astype('<i2').tobytes())
    return buffer.getvalue()


def _load(path):
    with wave.open(path, 'rb') as stream:
        return np.frombuffer(stream.readframes(stream.getnframes()), dtype='<i2').astype(np.float32)


def _codec():
    try:
        import opuslib

        opuslib.Encoder(RATE, 1, opuslib.APPLICATION_VOIP)
    except Exception:
        return None

    def roundtrip(pcm, bitrate):
        encoder = opuslib.Encoder(RATE, 1, opuslib.APPLICATION_VOIP)
        encoder.bitrate = bitrate
        decoder = opuslib.Decoder(RATE, 1)
        frame = 320
        pcm = np.concatenate([pcm, np.zeros(-len(pcm) % frame, dtype=np.float32)])
        pcm16 = np.clip(pcm, -32768, 32767).astype('<i2')
        out = [
            np.frombuffer(decoder.decode(encoder.encode(pcm16[i : i + frame].tobytes(), frame), frame), dtype='<i2')
            for i in range(0, len(pcm16), frame)
        ]
        return np.concatenate(out).astype(np.float32)

    return roundtrip


class _Artifacts:
    def __init__(self, audio):
        self.audio = audio

    def fetch_audio(self, item, read_budget=None):
        return self.audio[item.segment_id]


def _verdict(phone, record, record_offset_samples=0):
    """Phone copy at t=1000 s; record unit starts ``record_offset_samples`` earlier on the same clock."""
    job = {
        'segment_id': 'r',
        'owner_id': 'calibration',
        'capture_at': 1000.0 - record_offset_samples / RATE,
        'audio_uri': 'calibration://r',
        'duration_seconds': len(record) / RATE,
        'priority': 1,
    }
    unit = SimpleNamespace(wav=_wav(phone), capture_at=1000.0, duration_seconds=len(phone) / RATE)
    return settle.envelope_coverage([unit], [job], _Artifacts({'r': _wav(record)}))


def _match(level, reference):
    return level * np.sqrt(np.mean(reference**2) / max(1e-6, np.mean(level**2)))


def main():
    roundtrip = _codec()
    clips = [_load(path) for path in sorted(glob.glob(os.path.join(FIXTURES, '*/*.wav')))]
    clips += [_load(path) for path in sorted(glob.glob(os.path.join(FIXTURES, 'conversations/*/audio.wav')))]
    clips = [clip for clip in clips if len(clip) >= (UNIT_SECONDS + 3) * RATE]
    rng = np.random.default_rng(20261130)
    unit = UNIT_SECONDS * RATE
    tally = defaultdict(lambda: [0, 0, 0])  # n, v2 covered, v1 covered

    def count(label, verdict):
        tally[label][0] += 1
        tally[label][1] += verdict.outcome == settle.COVERED
        tally[label][2] += verdict.level_outcome == settle.COVERED

    def phone_copy(pcm, bitrate):
        copy = roundtrip(pcm, bitrate)[: len(pcm)] if roundtrip else np.round(pcm / 64) * 64
        return copy * 10 ** (rng.uniform(-6, 6) / 20)

    for index, clip in enumerate(clips):
        others = [other for j, other in enumerate(clips) if j != index]
        for start in range(2 * RATE, len(clip) - unit - RATE, 3 * RATE):
            original = clip[start : start + unit]
            for bitrate in (12000, 24000):
                lead = RATE + int(rng.integers(-1920, 1920))  # record starts ~1 s earlier, +/-120 ms
                record = clip[start - lead : start + unit + RATE]
                count('true', _verdict(phone_copy(original, bitrate), record, lead))
                tail = int(rng.integers(960, 2400))  # final block 60-150 ms
                short = clip[start : start + 2 * RATE + tail]
                count('true_tail', _verdict(phone_copy(short, bitrate), clip[start - lead : start + 3 * RATE], lead))
            phone = phone_copy(original, 24000)
            for other in others:
                if len(other) >= start + unit:
                    count('other_speaker', _verdict(phone, _match(other[start : start + unit], phone)))
            babble = sum(other[RATE : RATE + unit] for other in others[:3])
            count('babble', _verdict(phone, _match(babble, phone)))
            count('steady_noise', _verdict(phone, _match(rng.standard_normal(unit).astype(np.float32), phone)))
            replaced = original.copy()
            cut = int(rng.integers(RATE, unit - 2 * RATE))
            replaced[cut : cut + RATE] = _match(others[0][cut : cut + RATE], original[cut : cut + RATE])
            count('stretch_replaced', _verdict(phone, replaced))
            tail = int(rng.integers(960, 2400))
            short = original[: 2 * RATE + tail]
            short_record = short.copy()
            short_record[-tail:] = _match(others[1][:tail], short[-tail:])
            count('tail_replaced', _verdict(phone_copy(short, 24000), short_record))
            only = original[cut : cut + tail]
            if np.sqrt(np.mean(only**2)) > 300:  # a loud unit that is only a short tail
                lead = RATE
                count(
                    'tail_only_true',
                    _verdict(phone_copy(only, 24000), clip[start + cut - lead : start + cut + tail + RATE], lead),
                )
                count('tail_only_replaced', _verdict(phone_copy(only, 24000), _match(others[2][:tail], only)))

    print(f'codec: {"opus 12/24 kbps" if roundtrip else "quantized (libopus unavailable)"}')
    print(f'{"class":18s} {"n":>5s} {"v2 covered":>11s} {"v1 covered":>11s}')
    for label in (
        'true',
        'true_tail',
        'tail_only_true',
        'other_speaker',
        'babble',
        'steady_noise',
        'stretch_replaced',
        'tail_replaced',
        'tail_only_replaced',
    ):
        n, v2, v1 = tally[label]
        print(f'{label:18s} {n:5d} {v2:11d} {v1:11d}')
    print('true classes: covered < n is a false reject; other classes: covered > 0 is a false accept.')


if __name__ == '__main__':
    main()
