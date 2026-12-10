"""Write the silero parity fixtures from Python's own VAD path.

Run from the repository root with the backend virtualenv:

    backend/.venv/bin/python backend-go/internal/adapters/silero/testdata/generate.py

Every probability comes from `utils.stt.local_vad.run_vad_window` called by
`utils.stt.speech_clock.SpeechClock.accept`, the batch-lane code the Go edge replaces. The
script wraps `run_vad_window` to record each window SpeechClock scores, then feeds each case
through `accept` in the recorded chunk sizes. So the fixtures pin SpeechClock's framing (odd
byte carry, partial-window carry), its int16 -> float32 normalization, and the model's LSTM
state and 64-sample context carried from sample 0 of a fresh stream.

The inputs are deterministic: excerpts of public LibriSpeech clips already in the repository
(see their ATTRIBUTION.md) and synthesized signals with a fixed seed. A rerun on the same
onnxruntime build writes the same bytes.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import sys
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..', '..', '..'))
BACKEND = os.path.join(REPO, 'backend')
sys.path.insert(0, BACKEND)

import onnxruntime  # noqa: E402

from utils.stt import local_vad, speech_clock  # noqa: E402

LIBRI = os.path.join(BACKEND, 'testing', 'pipeline_lab', 'speakers', 'fixtures', 'public-libri', 'conversations')
RATE = local_vad.VAD_SAMPLE_RATE
# Chunk sizes in bytes. Odd sizes split a sample across two calls; 320 and 640 are the
# PCM16 that 10 ms and 20 ms Opus frames decode to at 16 kHz.
CHUNK_SIZES = (1, 3, 320, 333, 640, 1023, 1024, 4096)
# Probabilities this close to the decision threshold are reported: a |dp| of this size could
# flip a decision there, so the fixtures should not depend on one.
NEAR_THRESHOLD = 0.05


def libri(name: str, start_s: float, seconds: float) -> np.ndarray:
    with wave.open(os.path.join(LIBRI, name, 'audio.wav')) as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (RATE, 1, 2), name
        w.setpos(int(start_s * RATE))
        return np.frombuffer(w.readframes(int(seconds * RATE)), dtype='<i2').copy()


def to_pcm16(x: np.ndarray) -> np.ndarray:
    return np.clip(np.round(x * 32767), -32768, 32767).astype('<i2')


def synthetic_voiced(rng: np.random.Generator, seconds: float) -> np.ndarray:
    """Glottal-like pulse train through two formant resonances, in 4 Hz syllables."""
    n = int(seconds * RATE)
    t = np.arange(n) / RATE
    f0 = 120 + 20 * np.sin(2 * np.pi * 0.7 * t)
    phase = 2 * np.pi * np.cumsum(f0) / RATE
    source = sum(np.sin(k * phase) / k for k in range(1, 30))
    voiced = np.zeros(n)
    for formant, bw in ((700.0, 110.0), (1200.0, 120.0)):
        r = math.exp(-math.pi * bw / RATE)
        a1, a2 = 2 * r * math.cos(2 * math.pi * formant / RATE), -r * r
        y1 = y2 = 0.0
        for i in range(n):
            y = source[i] + a1 * y1 + a2 * y2
            voiced[i] += y
            y1, y2 = y, y1
    envelope = np.clip(np.sin(2 * np.pi * 2.0 * t), 0, None) ** 0.5
    x = voiced * envelope + 0.01 * rng.standard_normal(n)
    return to_pcm16(0.5 * x / np.max(np.abs(x)))


def cases() -> list[tuple[str, str, np.ndarray]]:
    rng = np.random.default_rng(20261210)
    t = np.arange(RATE) / RATE
    fade = libri('three_speakers_short_turns', 2.0, 4.0).astype(np.float64)
    gain = np.concatenate([np.linspace(0.0, 1.0, len(fade) // 2), np.linspace(1.0, 0.0, len(fade) - len(fade) // 2)])
    return [
        # 40 windows and 100 samples: the trailing partial window is never scored.
        ('silence', 'digital silence', np.zeros(40 * 512 + 100, dtype='<i2')),
        ('tone_440hz', 'a 440 Hz sine at -10 dBFS', to_pcm16(0.316 * np.sin(2 * np.pi * 440 * t))),
        ('white_noise', 'white noise at about -26 dBFS', to_pcm16(0.05 * rng.standard_normal(RATE))),
        ('synthetic_voiced', 'a two-formant pulse train in 4 Hz syllables', synthetic_voiced(rng, 2.0)),
        ('speech_libri', 'LibriSpeech owner_monologue 0-6 s', libri('owner_monologue', 0.0, 6.0)),
        (
            'speech_fade',
            'LibriSpeech three_speakers_short_turns 2-6 s, gain ramped 0 -> 1 -> 0 to cross the threshold',
            np.round(fade * gain).astype('<i2'),
        ),
        (
            'speech_in_noise',
            'LibriSpeech owner_monologue 8-12 s under white noise rising from -46 to -14 dBFS',
            speech_in_noise(rng, libri('owner_monologue', 8.0, 4.0)),
        ),
    ]


def speech_in_noise(rng: np.random.Generator, speech: np.ndarray) -> np.ndarray:
    """Speech under rising noise: probabilities drift through the threshold window by window."""
    noise = rng.standard_normal(len(speech)) * np.geomspace(0.005, 0.2, len(speech))
    return to_pcm16(speech / 32768 + noise)


def chunk_plan(rng: np.random.Generator, total: int) -> list[int]:
    sizes, used = [], 0
    while used < total:
        size = min(int(rng.choice(CHUNK_SIZES)), total - used)
        sizes.append(size)
        used += size
    return sizes


def run_case(pcm: bytes, chunks: list[int]) -> tuple[list[float], list[int], str]:
    """Feed pcm through SpeechClock.accept in chunks; return what run_vad_window saw and said."""
    probs: list[float] = []
    windows = hashlib.sha256()
    original = speech_clock.run_vad_window

    def recording(window, state, context):  # type: ignore[no-untyped-def]
        assert window.dtype == np.float32 and window.shape == (local_vad.VAD_WINDOW_SAMPLES,)
        windows.update(np.ascontiguousarray(window).astype('<f4').tobytes())
        prob, state, context = original(window, state, context)
        probs.append(prob)
        return prob, state, context

    speech_clock.run_vad_window = recording
    try:
        clock = speech_clock.SpeechClock(RATE, opened_at=0.0)
        per_chunk, offset = [], 0
        for size in chunks:
            before = len(probs)
            clock.accept(pcm[offset : offset + size], at=float(offset))
            assert not clock.failed
            per_chunk.append(len(probs) - before)
            offset += size
    finally:
        speech_clock.run_vad_window = original
    return probs, per_chunk, windows.hexdigest()


def normalize_edges() -> dict:
    """SpeechClock's normalization for the int16 edges, as float32 bit patterns."""
    values = [-32768, -32767, -16384, -2, -1, 0, 1, 2, 255, 256, 16384, 32766, 32767]
    data = np.array(values, dtype='<i2').tobytes()
    fresh = np.frombuffer(data, dtype='<i2').astype(np.float32) / 32768  # speech_clock.py, verbatim
    assert fresh.dtype == np.float32
    return {'int16': values, 'float32_bits': [int(b) for b in fresh.view('<u4')]}


def main() -> None:
    model = local_vad._MODEL_PATH  # noqa: SLF001 - the file the Python VAD loads
    with open(model, 'rb') as f:
        model_sha = hashlib.sha256(f.read()).hexdigest()
    rng = np.random.default_rng(512)
    manifest: dict = {
        'generator': 'backend-go/internal/adapters/silero/testdata/generate.py',
        'model_path': os.path.relpath(model, REPO),
        'model_sha256': model_sha,
        'onnxruntime': onnxruntime.__version__,
        'numpy': np.__version__,
        'python': platform.python_version(),
        'machine': platform.machine(),
        'system': platform.system(),
        'sample_rate': RATE,
        'window_samples': local_vad.VAD_WINDOW_SAMPLES,
        'context_samples': local_vad.VAD_CONTEXT_SAMPLES,
        'state_shape': list(local_vad._STATE_SHAPE),  # noqa: SLF001
        'threshold': speech_clock.SPEECH_THRESHOLD,
        'normalize': normalize_edges(),
        'cases': [],
    }
    nearest = 1.0
    for name, source, samples in cases():
        pcm = samples.astype('<i2').tobytes()
        chunks = chunk_plan(rng, len(pcm))
        probs, per_chunk, windows_sha = run_case(pcm, chunks)
        assert len(probs) == (len(pcm) // 2) // local_vad.VAD_WINDOW_SAMPLES
        with open(os.path.join(HERE, f'{name}.pcm'), 'wb') as f:
            f.write(pcm)
        margins = [abs(p - speech_clock.SPEECH_THRESHOLD) for p in probs]
        nearest = min([nearest, *margins])
        manifest['cases'].append(
            {
                'name': name,
                'source': source,
                'pcm_file': f'{name}.pcm',
                'pcm_sha256': hashlib.sha256(pcm).hexdigest(),
                'chunks': chunks,
                'windows_per_chunk': per_chunk,
                'windows_sha256': windows_sha,
                'probs': probs,
                'speech_windows': sum(p > speech_clock.SPEECH_THRESHOLD for p in probs),
                'near_threshold_windows': sum(m < NEAR_THRESHOLD for m in margins),
            }
        )
        print(
            f'{name}: {len(probs)} windows, {manifest["cases"][-1]["speech_windows"]} speech, '
            f'{manifest["cases"][-1]["near_threshold_windows"]} within {NEAR_THRESHOLD} of the threshold'
        )
    manifest['nearest_threshold_margin'] = nearest
    with open(os.path.join(HERE, 'manifest.json'), 'w') as f:
        json.dump(manifest, f, indent=1)
        f.write('\n')
    print(f'nearest |p - threshold| = {nearest:.6f}')


if __name__ == '__main__':
    main()
