"""Deterministic pendant-style test audio, 16 kHz mono."""

import json
from pathlib import Path

import numpy as np
from scipy.signal import fftconvolve
import soundfile as sf

RATE, FRAME = 16000, 320
REPO = Path(__file__).resolve().parents[5]
FIXTURES = REPO / "backend/testing/pipeline_lab/speakers/fixtures/public-libri/conversations"
GAP = int(0.6 * RATE)


def fixture_utterances():
    """Repository LibriSpeech clips, no transcripts: enough for a smoke run."""
    return [(p.parent.name, sf.read(p)[0], None) for p in sorted(FIXTURES.glob("*/audio.wav"))]


def librispeech_utterances(root, per_speaker=2):
    """The first utterances of 4 to 12 s from every dev-clean speaker, with ground-truth text."""
    out = []
    for speaker in sorted(Path(root).glob("*/"), key=lambda p: int(p.name)):
        taken = 0
        for trans in sorted(speaker.glob("*/*.trans.txt")):
            for line in trans.read_text().splitlines():
                name, text = line.split(" ", 1)
                audio, rate = sf.read(trans.parent / f"{name}.flac")
                if taken < per_speaker and rate == RATE and 4 <= len(audio) / RATE <= 12:
                    out.append((name, audio, text))
                    taken += 1
    return out


def scenes(utterances):
    """Yield (name, float signal, [(start, end)]) with the same utterance layout in every scene."""
    rng = np.random.default_rng(20261222)
    parts, spans, at = [np.zeros(GAP)], [], GAP
    for _, audio, _ in utterances:
        audio = audio / (np.sqrt(np.mean(audio**2)) + 1e-9)  # unit speech RMS
        spans.append((at, at + len(audio)))
        parts += [audio, np.zeros(GAP)]
        at += len(audio) + GAP
    dry = np.concatenate(parts)
    babble = sum(np.roll(dry, int(k * len(dry) / 9)) for k in range(1, 9))
    babble /= _rms(babble)
    room = _pink(rng, len(dry))
    self_noise = _db(-72) * rng.standard_normal(len(dry))
    near = _reverb(rng, dry, rt60=0.35, wet=0.35)
    far = _reverb(rng, dry, rt60=0.8, wet=1.4)
    yield "clean", _db(-26) * dry + self_noise, spans
    yield "pendant", _db(-30) * near + _db(-45) * room + self_noise, spans
    yield "far_quiet", _db(-42) * far + _db(-54) * room + self_noise, spans
    yield "babble_5db", _db(-28) * near + _db(-33) * babble + self_noise, spans


def backchannels():
    """Isolated short words at quiet levels in room noise: [(level dBFS, start, end)] and the signal."""
    rng = np.random.default_rng(7)
    words = []
    for clip in sorted(FIXTURES.glob("*/audio.wav")):
        audio = sf.read(clip)[0]
        for w in json.loads((clip.parent / "words.json").read_text())["words"]:
            if 0.2 <= w["end"] - w["start"] <= 0.45:
                cut = audio[int(w["start"] * RATE) : int(w["end"] * RATE)].copy()
                fade = np.linspace(0, 1, 160)
                cut[:160] *= fade
                cut[-160:] *= fade[::-1]
                words.append(cut / (_rms(cut) + 1e-9))
    rng.shuffle(words)
    levels = (-30, -36, -42, -48)
    words = words[: len(words) // len(levels) * len(levels)]
    signal, marks = np.zeros((len(words) + 1) * 3 * RATE), []
    for i, word in enumerate(words):
        start, level = (i + 1) * 3 * RATE - RATE // 2 + int(rng.integers(0, FRAME)), levels[i % len(levels)]
        signal[start : start + len(word)] += _db(level) * word
        marks.append((level, start, start + len(word)))
    return signal + _db(-57) * _pink(rng, len(signal)) + _db(-72) * rng.standard_normal(len(signal)), marks


def room_tone(seconds=120):
    rng = np.random.default_rng(11)
    return _db(-54) * _pink(rng, seconds * RATE) + _db(-72) * rng.standard_normal(seconds * RATE)


def pcm16(x):
    return np.clip(np.round(x * 32768), -32768, 32767).astype(np.int16)


def _db(v):
    return 10 ** (v / 20)


def _rms(x):
    return float(np.sqrt(np.mean(x**2)))


def _pink(rng, n):
    spectrum = np.fft.rfft(rng.standard_normal(n))
    f = np.fft.rfftfreq(n, 1 / RATE)
    spectrum *= np.where(f > 60, 1 / np.sqrt(np.maximum(f, 60)), 0)
    x = np.fft.irfft(spectrum, n)
    return x / _rms(x)


def _reverb(rng, dry, rt60, wet):
    t = np.arange(int(rt60 * RATE)) / RATE
    tail = rng.standard_normal(len(t)) * np.exp(-6.9 * t / rt60) * (t > 0.004)
    impulse = wet * tail / np.sqrt(np.sum(tail**2))
    impulse[0] = 1
    x = fftconvolve(dry, impulse)[: len(dry)]
    return x / _rms(x) * _rms(dry)
