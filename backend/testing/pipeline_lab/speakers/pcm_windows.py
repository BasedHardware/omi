"""Prototype: cut speaker-embedding windows from the captured PCM instead of the STT finalize clock.

    python -m testing.pipeline_lab.speakers windows --corpus public-libri

Live matching asks for audio only where a finalized STT segment says someone spoke, so a window can be no longer than
that segment. ``pcm_windows`` finds speech in the PCM itself and cuts it into windows with no provider timestamp.
``finalize_windows`` is the comparison: the words a provider that finalizes every ``cadence`` seconds would release
together. It is a simulation of that clock, not a recording of a provider, and it leaves out the pooling of short
spans that the live matcher does.

The scorecard covers windows only: how many are too short to embed, how much true speech the usable ones cover and how
many mix two voices. It names nobody and runs no model. A window that passes is not evidence of who is speaking
(K-028), and grouping windows into voices is the diarizer's job (K-008).
"""

from __future__ import annotations

import argparse
import json
from typing import Optional

import numpy as np

from testing.pipeline_lab.speakers import corpus as corpus_mod

MIN_SECONDS = 2.0  # what the live matcher asks of a voice's first clip (ListenLimits.speaker_id_min_audio)
MAX_SECONDS = 4.0
MIXED_SHARE = 0.1  # a window with more than this share of a second voice is mixed
FRAME_SECONDS = 0.02
BRIDGE_SECONDS = 0.4  # a breath or a stop; on public-libri 0.5 s starts to join two speakers
ABOVE_FLOOR_DB = 12.0
LOUDEST_FLOOR_DB = -40.0  # with no pause in the clip even its quietest frames are speech, not a floor
QUIETEST_SPEECH_DB = -55.0

Window = tuple[float, float]


def speech_runs(pcm: bytes, sample_rate: int = corpus_mod.SAMPLE_RATE) -> list[Window]:
    """Stretches of PCM16 louder than this recording's own noise floor, in seconds from its first sample."""
    frame = int(FRAME_SECONDS * sample_rate)
    samples = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype='<i2').astype(np.float64) / 32768
    count = len(samples) // frame
    if not count:
        return []
    power = np.mean(samples[: count * frame].reshape(count, frame) ** 2, axis=1)
    level = 10 * np.log10(np.maximum(power, 1e-10))
    floor = min(np.percentile(level, 10), LOUDEST_FLOOR_DB)
    active = np.flatnonzero(level > max(floor + ABOVE_FLOOR_DB, QUIETEST_SPEECH_DB))
    if not len(active):
        return []
    breaks = np.flatnonzero(np.diff(active) - 1 > round(BRIDGE_SECONDS / FRAME_SECONDS))
    starts = active[np.concatenate(([0], breaks + 1))]
    ends = active[np.concatenate((breaks, [len(active) - 1]))] + 1
    return [(float(a * FRAME_SECONDS), float(b * FRAME_SECONDS)) for a, b in zip(starts, ends)]


def pcm_windows(pcm: bytes, sample_rate: int = corpus_mod.SAMPLE_RATE) -> list[Window]:
    """Speech runs, with a long run cut into equal windows no longer than ``MAX_SECONDS``."""
    windows = []
    for start, end in speech_runs(pcm, sample_rate):
        parts = int(np.ceil((end - start) / MAX_SECONDS - 1e-9))
        step = (end - start) / parts
        windows += [(start + i * step, start + (i + 1) * step) for i in range(parts)]
    return windows


def finalize_windows(words: list[dict], cadence: float = 1.0) -> list[Window]:
    """The span of the words released by each tick of a provider that finalizes every ``cadence`` seconds."""
    ticks: dict[int, list[dict]] = {}
    for word in words:
        ticks.setdefault(int(word['end'] // cadence), []).append(word)
    return [(min(w['start'] for w in group), max(w['end'] for w in group)) for _, group in sorted(ticks.items())]


def scorecard(windows: list[Window], turns: list[dict]) -> dict:
    """Counts that can be summed over conversations; ``rates`` turns them into shares."""
    voices = {turn['speaker'] for turn in turns}
    reached, mixed, covered = set(), 0, 0.0
    usable = [(a, b) for a, b in windows if b - a >= MIN_SECONDS]
    for start, end in usable:
        held: dict[str, float] = {}
        for turn in turns:
            shared = min(end, turn['end']) - max(start, turn['start'])
            if shared > 0:
                held[turn['speaker']] = held.get(turn['speaker'], 0.0) + shared
        covered += sum(held.values())
        if held and max(held.values()) < (1 - MIXED_SHARE) * sum(held.values()):
            mixed += 1
        elif held:
            reached.add(max(held, key=lambda voice: held[voice]))
    return {
        'windows': len(windows),
        'too_short': len(windows) - len(usable),
        'mixed': mixed,
        'speech_seconds': sum(turn['end'] - turn['start'] for turn in turns),
        'covered_seconds': covered,
        'voices': len(voices),
        'voices_reached': len(reached),
    }


def rates(cards: list[dict]) -> dict:
    total = {key: sum(card[key] for card in cards) for key in cards[0]} if cards else {}

    def share(part: str, whole: str, minus: int = 0) -> Optional[float]:
        return round(total[part] / (total[whole] - minus), 3) if total and total[whole] - minus else None

    return {
        'windows': total.get('windows', 0),
        'too_short_rate': share('too_short', 'windows'),
        'mixed_rate': share('mixed', 'windows', total.get('too_short', 0)),
        'speech_coverage': share('covered_seconds', 'speech_seconds'),
        'voices_reached': share('voices_reached', 'voices'),
    }


def evaluate(corpus: corpus_mod.Corpus, cadence: float = 1.0) -> dict[str, dict]:
    cards: dict[str, list[dict]] = {'stt_finalize': [], 'pcm': []}
    for conversation in corpus.conversations():
        if not conversation.truth or not conversation.words:
            continue
        turns = conversation.truth['turns']
        cards['stt_finalize'].append(scorecard(finalize_windows(conversation.words['words'], cadence), turns))
        cards['pcm'].append(scorecard(pcm_windows(conversation.pcm()), turns))
    return {arm: rates(rows) for arm, rows in cards.items()}


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog='speakers windows', description=__doc__.split('\n')[0])
    parser.add_argument('--corpus', default='public-libri')
    parser.add_argument('--cadence', type=float, default=1.0, help='simulated finalize interval in seconds')
    args = parser.parse_args(argv)
    print(json.dumps(evaluate(corpus_mod.load(args.corpus), args.cadence), indent=2))
    return 0
