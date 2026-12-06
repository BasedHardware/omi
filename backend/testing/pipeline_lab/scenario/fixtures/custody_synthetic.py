"""Synthetic batch-custody units and their committed vendor answers (no owner audio, no real uid).

Units are cut from the committed ``audio/synthetic_two_voices.wav``:

- ``near_silent_unit()``: 30 s of digital silence with 0.8 s of the synthetic voice at 12 s. Strict Silero VAD
  finds under 1 s of speech, as on the owner's near-silent units.
- ``speech_unit()``: the whole synthetic two-voice recording (about 8.9 s of speech).

Committed answers (written by ``python -m testing.pipeline_lab.scenario.fixtures.custody_synthetic``):

- ``lid/<probe sha>.json`` for the near-silent unit: ``ja`` (the owner's dominant wrong verdict on silence).
- ``stt_vendor/modulate-<request sha>.json``: recovery's Velma ``multi`` body for that unit with a subtitle credit
  and a kana line, the invented text the owner's Home showed.
- ``stt_vendor/modulate_provider-<request sha>.json``: the provider stage's Velma body for the same bytes: empty.
- ``lid/<probe sha>.json`` for the speech unit already exists (``en``); its words come from the committed
  ``stt_cassette`` of the same recording.
"""

from __future__ import annotations

import json
import wave
from pathlib import Path

import numpy as np

FIXTURES = Path(__file__).resolve().parent
VOICES = FIXTURES / 'audio' / 'synthetic_two_voices.wav'
RATE = 16000
INVENTED_VELMA_TEXT = ('Thank you for watching.', 'ご視聴ありがとうございました')


def _voices_pcm() -> bytes:
    with wave.open(str(VOICES), 'rb') as source:
        return source.readframes(source.getnframes())


def near_silent_unit() -> bytes:
    voices = np.frombuffer(_voices_pcm(), dtype='<i2')
    burst = voices[int(0.2 * RATE) : int(1.0 * RATE)]
    unit = np.zeros(30 * RATE, dtype='<i2')
    unit[12 * RATE : 12 * RATE + len(burst)] = burst
    return unit.tobytes()


def speech_unit() -> bytes:
    return _voices_pcm()


def speech_words():
    """The committed synthetic cassette's words for ``speech_unit`` (the worker recognizer stand-in)."""
    from testing.pipeline_lab.cassette.format import Cassette

    for path in sorted((FIXTURES / 'stt_cassette').rglob('*.json')):
        cassette = Cassette.from_json(json.loads(path.read_text(encoding='utf-8')))
        if cassette.key.audio_sha256 == _audio_sha(speech_unit()):
            return tuple(cassette.words)
    raise LookupError('no committed synthetic cassette for synthetic_two_voices.wav')


def _audio_sha(pcm16: bytes) -> str:
    from testing.pipeline_lab.cassette.format import audio_sha256

    return audio_sha256(pcm16)


def velma_body() -> dict:
    """A Velma batch 2xx body: two utterances of invented text over the unit's burst."""
    first, second = INVENTED_VELMA_TEXT
    return {
        'text': f'{first} {second}',
        'duration_ms': 30000,
        'utterances': [
            {'text': first, 'start_ms': 12000, 'duration_ms': 1400, 'speaker': 1, 'language': 'en'},
            {'text': second, 'start_ms': 13600, 'duration_ms': 1800, 'speaker': 1, 'language': 'ja'},
        ],
    }


def write_fixtures() -> list[Path]:
    """Write the committed LID and Velma answers for the near-silent unit; returns the paths written."""
    import hashlib

    from testing.pipeline_lab.cassette.adapters import pcm16_to_wav
    from utils.batch_pipeline.recovery_recognizers import canonical_wav
    from utils.stt.batch_language import probe_wav

    unit = near_silent_unit()
    probe, _ = probe_wav(pcm16_to_wav(unit))
    lid = FIXTURES / 'lid' / f'{hashlib.sha256(probe).hexdigest()}.json'
    lid.write_text(
        json.dumps({'language': 'ja', 'confidence': 0.62, 'evidence': 'audio_lid', 'synthetic': True}, indent=2) + '\n'
    )
    request = canonical_wav(unit)
    vendor = FIXTURES / 'stt_vendor' / f'modulate-{hashlib.sha256(request).hexdigest()}.json'
    vendor.parent.mkdir(exist_ok=True)
    row = {'provider': 'modulate', 'endpoint': 'velma-2-stt-batch', 'source': 'synthetic', 'body': velma_body()}
    vendor.write_text(json.dumps(row, ensure_ascii=False, indent=1) + '\n')
    # The provider stage's own Velma call on the same bytes answers empty (Velma's silence shape), so the unit
    # quarantines and recovery's second Velma call is the one that invents.
    provider = FIXTURES / 'stt_vendor' / f'modulate_provider-{hashlib.sha256(request).hexdigest()}.json'
    empty = {'text': '', 'duration_ms': 30000, 'utterances': []}
    row = {'provider': 'modulate_provider', 'endpoint': 'velma-2-stt-batch', 'source': 'synthetic', 'body': empty}
    provider.write_text(json.dumps(row, indent=1) + '\n')
    return [lid, vendor, provider]


if __name__ == '__main__':
    for written in write_fixtures():
        print(written.relative_to(FIXTURES))
