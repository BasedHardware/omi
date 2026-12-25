"""Invented recordings whose every sample says who speaks, in which second, of which recording.

Speech is PCM16 made of 32-sample symbols. Each symbol carries the recording, the second and its own position, so
the fake speech service hears exactly what the real code sends it: cut, joined, reordered or doubled audio gives
cut, joined, reordered or doubled words. Silence is zeros. Nothing here is a real voice or a real sentence.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import hashlib
from typing import Iterator

import numpy as np

RATE = 16000
SYMBOL = 32
SYMBOLS = RATE // SYMBOL  # symbols in a second
HEAD = (32000, -32000, 31000)
BASE = 1000  # digits are BASE + 8 * value, far below HEAD
VOICED = np.array([9000, -9000] * ((SYMBOL - 8) // 2), dtype='<i2')
WORD_SYMBOL = SYMBOLS // 2  # the symbol in the middle of a second decides which unit owns its word
WORD_SECONDS = 0.4
POISON = 9  # a voice the recognizer always fails on
WORDY = 8  # a voice whose every second is followed by kilobytes of sounds nobody can spell
CONSONANTS, VOWELS = 'bdfgklmnprstvz', 'aeiou'
SYLLABLES = [c + v for c in CONSONANTS for v in VOWELS]


@dataclass(frozen=True)
class Heard:
    """One second of speech found in some audio: ``at`` is where its middle is, in seconds of that audio."""

    recording: int
    second: int
    voice: int
    at: float


def word(recording: int, second: int) -> str:
    """The one word spoken in this second. No other second of the run has it."""
    number = recording * 3600 + second
    syllables = []
    for _ in range(4):
        number, index = divmod(number, len(SYLLABLES))
        syllables.append(SYLLABLES[index])
    return ''.join(reversed(syllables))


def spoken(recording: int, second: int, voice: int) -> str:
    text = word(recording, second)
    if voice == WORDY:
        text += ' ' + hashlib.shake_256(f'{recording}:{second}'.encode()).hexdigest(4000)
    return text


def second_of(token: str) -> tuple[int, int] | None:
    """The recording and second a transcript word came from, or None for a word nobody spoke."""
    token = ''.join(letter for letter in token.lower() if letter.isalpha())
    if len(token) != 8:
        return None
    number = 0
    for at in range(0, 8, 2):
        if token[at : at + 2] not in SYLLABLES:
            return None
        number = number * len(SYLLABLES) + SYLLABLES.index(token[at : at + 2])
    return divmod(number, 3600)


@lru_cache(maxsize=4096)
def _speech_second(recording: int, second: int, voice: int) -> bytes:
    rows = np.zeros((SYMBOLS, SYMBOL), dtype='<i2')
    rows[:, :3] = HEAD
    rows[:, 3] = BASE + 8 * recording
    rows[:, 4] = BASE + 8 * (second // 1024)
    rows[:, 5] = BASE + 8 * (second % 1024)
    rows[:, 6] = BASE + 8 * voice
    rows[:, 7] = BASE + 8 * np.arange(SYMBOLS)
    rows[:, 8:] = VOICED
    return rows.tobytes()


@dataclass(frozen=True)
class Recording:
    """``voices[s]`` speaks during second ``s``; 0 is silence. ``start`` is a whole wall-clock second."""

    number: int
    start: int
    voices: tuple[int, ...]

    @property
    def spoken(self) -> list[int]:
        return [second for second, voice in enumerate(self.voices) if voice]

    def pcm(self, start: int = 0, end: int | None = None) -> bytes:
        return b''.join(
            _speech_second(self.number, second, self.voices[second]) if self.voices[second] else bytes(2 * RATE)
            for second in range(start, len(self.voices) if end is None else end)
        )


def _symbols(samples) -> tuple[np.ndarray, np.ndarray]:
    values = np.asarray(samples)
    if values.dtype.kind == 'f':
        values = np.rint(values * 32768)
    values = values.astype(np.int32)
    last = len(values) - 8
    if last < 0:
        return np.zeros(0, dtype=int), np.zeros((0, 5), dtype=int)
    head = (values[: last + 1] == HEAD[0]) & (values[1 : last + 2] == HEAD[1]) & (values[2 : last + 3] == HEAD[2])
    at = np.flatnonzero(head)
    digits = (values[at[:, None] + np.arange(3, 8)] - BASE) // 8
    return at, digits


def heard(samples) -> list[Heard]:
    """Every spoken second whose middle is in this audio, in the order it is heard."""
    at, digits = _symbols(samples)
    middle = digits[:, 4] == WORD_SYMBOL if len(at) else np.zeros(0, dtype=bool)
    return [
        Heard(int(d[0]), int(d[1]) * 1024 + int(d[2]), int(d[3]), int(position) / RATE)
        for position, d in zip(at[middle], digits[middle])
    ]


def words(samples) -> list[dict]:
    """What a perfect recognizer returns for this audio."""
    found = heard(samples)
    if any(item.voice == POISON for item in found):
        raise RuntimeError('the invented recognizer fails on this voice')
    return [
        {
            'word': spoken(item.recording, item.second, item.voice),
            'timestamp': [round(max(0.0, item.at - WORD_SECONDS / 2), 3), round(item.at + WORD_SECONDS / 2, 3)],
        }
        for item in found
    ]


def _runs(samples, key) -> Iterator[tuple[float, float, int]]:
    at, digits = _symbols(samples)
    start = end = None
    current = 0
    for position, digit in zip(at.tolist(), digits.tolist()):
        value = key(digit)
        if start is not None and (value != current or position > end + RATE // 10):
            yield start / RATE, end / RATE, current
            start = None
        if start is None:
            start, current = position, value
        end = position + SYMBOL
    if start is not None:
        yield start / RATE, min(end, len(samples)) / RATE, current


def speech(samples) -> list[tuple[float, float]]:
    """What a perfect voice detector returns."""
    return [(start, end) for start, end, _ in _runs(samples, lambda _digit: 1)]


def turns(samples) -> list[dict]:
    """What a perfect diarizer returns."""
    return [
        {'start': start, 'end': end, 'speaker': f'SPEAKER_{voice - 1:02d}'}
        for start, end, voice in _runs(samples, lambda digit: digit[3])
    ]
