"""A small set of voice notes for the speech check: sounds with nothing to transcribe, and short real answers.

Everything is generated, synthetic or openly licensed (``ATTRIBUTION.md``); nothing comes from an account.
Every clip is 16 kHz mono PCM16, built the same way on every run.

What the set can and cannot prove: English yes/no/stop are isolated recordings of real people. The other human
words were cut out of read sentences, so they start and end more abruptly than an answer does. The rest,
including every whisper, is ``espeak-ng``, which is cleaner and steadier than a person; distance (a room echo at
a tenth of the level) and kitchen noise are added to make up for part of that. No supplier was asked about any clip:
the set shows which clips reach one, not what it would answer.

``python -m testing.short_voice`` prints the table.
"""

import gc
from dataclasses import dataclass
from pathlib import Path

import av
import numpy as np

RATE = 16000
AUDIO = Path(__file__).parent / 'audio'
TELEVISION = Path(__file__).parents[1] / 'pipeline_lab/speakers/fixtures/public-libri/conversations'
LISTENING = {  # peak of the word, level of the kitchen behind it, echo
    'near': (0.3, 0.001, False),
    'near+noise': (0.3, 0.012, False),
    'far': (0.03, 0.0004, True),
    'far+noise': (0.03, 0.003, True),
    'loud noise': (0.1, 0.03, False),
}


@dataclass(frozen=True)
class Clip:
    name: str
    language: str  # '' when nobody said anything to the app
    pcm: bytes


def load(path: Path) -> np.ndarray:
    resampler = av.AudioResampler(format='s16', layout='mono', rate=RATE)
    with av.open(str(path)) as source:
        frames = [out for frame in source.decode(audio=0) for out in resampler.resample(frame)]
    return np.concatenate([frame.to_ndarray()[0] for frame in frames]).astype(np.float64) / 32768


def _release_resamplers() -> None:
    """A used PyAV resampler keeps its threads until it is collected, and a process forked before that hangs."""
    gc.collect()


def pcm16(samples: np.ndarray) -> bytes:
    return (np.clip(samples, -1, 1) * 32767).astype('<i2').tobytes()


def _level(samples: np.ndarray) -> float:
    return float(np.sqrt(np.mean(samples**2)))


def _echo(samples: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    n = int(RATE * 0.35)
    room = rng.standard_normal(n) * np.exp(-6.9 * np.arange(n) / n)
    room[0] = 3
    return np.convolve(samples, room / np.sqrt((room**2).sum()))


def _answer(word: np.ndarray, how: str, rng: np.random.Generator, kitchen: np.ndarray) -> np.ndarray:
    peak, noise, echo = LISTENING[how]
    word = word / np.abs(word).max() * peak
    if echo:
        word = _echo(word, rng)
    clip = np.pad(word, RATE // 2)
    start = int(rng.integers(0, len(kitchen) - len(clip)))
    behind = kitchen[start : start + len(clip)]
    return clip + behind / _level(behind) * noise


def _synthetic_sounds(rng: np.random.Generator) -> dict[str, np.ndarray]:
    n = RATE * 4
    t = np.arange(n) / RATE
    room = rng.standard_normal(n) * 2e-4
    spectrum = np.fft.rfft(rng.standard_normal(n))
    spectrum *= np.exp(-(((np.fft.rfftfreq(n, 1 / RATE) - 900) / 700) ** 2))
    breath = np.fft.irfft(spectrum, n)
    keyboard = room.copy()
    for start in rng.integers(0, n - 1200, 24):
        keyboard[start : start + 600] += rng.standard_normal(600) * np.exp(-np.arange(600) / 100) * 0.05
    music = room.copy()
    for beat in range(8):
        span = slice(beat * RATE // 2, (beat + 1) * RATE // 2)
        root = 220 * 2 ** (int(rng.integers(0, 12)) / 12)
        for note in (1, 1.26, 1.5):
            music[span] += np.sin(2 * np.pi * root * note * t[: RATE // 2]) * np.exp(-3 * t[: RATE // 2]) * 0.03
    return {
        'digital silence': np.zeros(n),
        'room noise': room * 5,
        'breathing': room + breath / np.abs(breath).max() * np.clip(np.sin(2 * np.pi * 0.4 * t), 0, 1) ** 2 * 0.03,
        'mains hum': room + sum(np.sin(2 * np.pi * 50 * k * t) / k for k in range(1, 8)) * 0.01,
        'keyboard': keyboard,
        'music': music,
    }


def nothing_said() -> list[Clip]:
    rng = np.random.default_rng(7)
    clips = [Clip(name, '', pcm16(samples)) for name, samples in _synthetic_sounds(rng).items()]
    for name in ('doing-the-dishes', 'dude-miaowing', 'exercise-bike', 'running-tap'):
        sound = load(AUDIO / f'{name}.opus')
        for part in range(5):
            piece = sound[part * 2 * RATE : (part + 1) * 2 * RATE]
            clips.append(Clip(f'{name} {part + 1}', '', pcm16(piece / _level(piece) * 0.02)))
    tap = load(AUDIO / 'running-tap.opus')[RATE * 3 // 2 : RATE * 7 // 2]
    clips.append(Clip('running-tap blip', '', pcm16(tap / _level(tap) * 0.02)))
    for level in (0.0003, 0.001):
        speech = _echo(load(TELEVISION / 'owner_absent' / 'audio.wav')[: 4 * RATE], rng)
        clips.append(Clip(f'distant television {level}', '', pcm16(speech / _level(speech) * level)))
    _release_resamplers()
    return clips


def short_answers() -> list[Clip]:
    kitchen = load(AUDIO / 'doing-the-dishes.opus')
    tap = load(AUDIO / 'running-tap.opus')
    clips = []
    sounds = {path.stem for path in AUDIO.glob('*.opus')} - {
        'doing-the-dishes',
        'dude-miaowing',
        'exercise-bike',
        'running-tap',
    }
    for index, name in enumerate(sorted(sounds)):
        word = load(AUDIO / f'{name}.opus')
        for how in LISTENING:
            rng = np.random.default_rng([index, list(LISTENING).index(how)])
            clips.append(Clip(f'{name} {how}', name[:2], pcm16(_answer(word, how, rng, tap if index % 2 else kitchen))))
    _release_resamplers()
    return clips
