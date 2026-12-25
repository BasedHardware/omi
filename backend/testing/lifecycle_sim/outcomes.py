"""The one question the bench asks: what became of every second of speech?"""

from __future__ import annotations

from collections import Counter
from itertools import groupby

from testing.lifecycle_sim import recordings


def said_on(card: dict) -> list[tuple[int, int]]:
    """Every (recording, second) a card's transcript holds, in reading order and with repeats."""
    segments = card.get('transcript_segments') or []
    tokens = (token for segment in segments for token in (segment.get('text') or '').split())
    return [second for second in map(recordings.second_of, tokens) if second]


def _spans(seconds) -> str:
    """Seconds as ``recording 1: 5-9, 20``."""
    text = []
    for recording, items in groupby(sorted(set(seconds)), lambda item: item[0]):
        runs: list[list[int]] = []
        for _, second in items:
            if runs and second == runs[-1][1] + 1:
                runs[-1][1] = second
            else:
                runs.append([second, second])
        text.append(f'recording {recording}: ' + ', '.join(f'{a}-{b}' if a != b else str(a) for a, b in runs))
    return '; '.join(text)


def brief(entry: dict) -> str:
    """One card for a report: its state, its words and what plays."""
    card = entry['card'] if isinstance(entry['card'], dict) else {}
    plays = _spans(tuple(second) for second in entry['plays'])
    return (
        f"{card.get('id', '?')[:8]} {card.get('status')} says {_spans(said_on(card))} plays({entry['audio']}) {plays}"
    )


def _refused(journey, seen, part) -> set[tuple[int, int]]:
    """Seconds with an explicit reason instead of text, once the person switched storage off or deleted something:
    the server refused the file and said so (the phone keeps it), or closed the recording for privacy."""
    if not journey.storage_off and not journey.deleted:
        return set()
    seconds = part.said.spoken if part.conversation in seen['refused'] else part.refused
    return {(part.said.number, second) for second in seconds}


def problems(journey, seen: dict) -> list[str]:
    """Every broken promise, in words. Empty means every second is accounted for."""
    found = []
    if seen['status'] != 200:
        return [f"Home answered {seen['status']}: {seen['error']}"]
    cards = [card['card'] for card in seen['cards'] if card['status'] == 200]
    if len(cards) != len(seen['cards']):
        found.append(f"a card on Home does not open: {[card['status'] for card in seen['cards']]}")
    kept = cards + [card for _reason, card in seen['hidden'] if isinstance(card, dict)]
    count = Counter(second for card in kept for second in said_on(card))
    found += _missing(journey, seen, count)
    if twice := [second for second, times in count.items() if times > 1]:
        found.append(f'said twice: {_spans(twice)}')
    if returned := journey.deleted & set(count):
        found.append(f'deleted words came back: {_spans(returned)}')
    found += _speakers(journey, kept)
    if not journey.storage_off:
        found += _silent(seen, journey)
    for card in cards:
        if card.get('status') not in ('completed', 'in_progress'):
            found.append(f"card status is {card.get('status')}")
    return found


def _missing(journey, seen, count) -> list[str]:
    found = []
    for part in journey.parts:
        said = {(part.said.number, second) for second in part.said.spoken}
        gone = said - set(count) - journey.deleted - journey.unsure - _refused(journey, seen, part)
        if not gone:
            continue
        if any((part.said.number, second) in journey.deleted | journey.unsure for second in part.said.spoken):
            continue  # the person deleted part of this recording; the rest may go with it
        if recordings.POISON in part.said.voices and all(second >= part.captioned for _, second in gone):
            continue  # the recognizer fails on it every time; the bench only asks that the others go on
        why = ' with storage off' if journey.storage_off else ''
        found.append(f'no text{why} ({part.kind}, answers {part.answers[-3:]}): {_spans(gone)}')
    return found


def _speakers(journey, cards) -> list[str]:
    voices = {
        (part.said.number, second): part.said.voices[second] for part in journey.parts for second in part.said.spoken
    }
    found = []
    for card in cards:
        for segment in card.get('transcript_segments') or []:
            said = said_on({'transcript_segments': [segment]})
            if not segment.get('speaker') and not segment.get('speaker_identity_status'):
                found.append(f'no speaker result: {_spans(said)}')
            if journey.named & set(said) and not segment.get('is_user'):
                found.append(f'the name the person gave is gone: {_spans(journey.named & set(said))}')
            if len({voices.get(second) for second in said}) > 1:
                found.append(f'two voices under one speaker: {_spans(said)}')
    return found


def _silent(seen, journey) -> list[str]:
    found = []
    for entry in seen['cards']:
        if entry['status'] != 200:
            continue
        said = set(said_on(entry['card']))
        silent = said - {tuple(second) for second in entry['plays']}
        if silent:
            found.append(f"no playable audio ({entry['audio']}): {_spans(silent)}")
    return found
