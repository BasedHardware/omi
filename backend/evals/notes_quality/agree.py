"""Compare the answers with a second set written blind, from the transcripts alone.

Two entries are the same statement when the first one's anchors find the second, or when both rest on the same words of
the transcript. What is left over on either side is a disagreement for a person to settle against the transcript.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

from evals.notes_quality.dataset import Conversation, Item, _dates, _read
from evals.notes_quality.match import anchor, fold

PARTS = ('points', 'tasks', 'facts', 'others', 'said')


def _quotes(raw: dict[str, Any]) -> list[str]:
    quote = raw.get('quote') or []
    return [fold(str(q)) for q in (quote if isinstance(quote, list) else [quote])]


def _same(c: Conversation, first: Item, second: dict[str, Any]) -> bool:
    if anchor(first.match).hits(str(second['say'])):
        return True
    return any(a in b or b in a for a in map(fold, first.quote) for b in _quotes(second))


def _same_person(c: Conversation, first: str, second: str) -> bool:
    return first == second or anchor(c.call(first)).hits(c.voices[second].who if second in c.voices else second)


def differences(c: Conversation, second: dict[str, Any], counts: Counter[str]) -> list[str]:
    """``counts`` gathers, per part, how many entries were compared and how many had a partner."""
    if bool(second['keep']) != c.keep:
        counts['keep differs'] += 1
        return [f'keep: first {c.keep}, second {second["keep"]}']
    everything = [item for part in (*PARTS, 'optional') for item in getattr(c, part)]
    found = []
    for part in PARTS:
        firsts, seconds = getattr(c, part), second.get(part) or []
        counts[f'{part} first'] += len(firsts)
        counts[f'{part} second'] += len(seconds)
        for item in firsts:
            twins = [raw for raw in seconds if _same(c, item, raw)]
            if not twins:
                found.append(f'{part}: only first: {item.say}' + (f' [{item.who}]' if item.who else ''))
                continue
            counts[f'{part} first found'] += 1
            if part != 'tasks':
                continue
            counts['task pairs'] += 1
            raw = next((raw for raw in twins if _same_person(c, item.who, str(raw.get('owner')))), None)
            if raw is None:
                found.append(f'task owner: first {item.who}, second {twins[0].get("owner")}: {item.say}')
                continue
            counts['task owner agrees'] += 1
            due = _dates(raw.get('due'))
            if not set(due or (None,)) & set(item.due or (None,)):
                found.append(f'task date: first {_days(item.due)}, second {_days(due)}: {item.say}')
            else:
                counts['task date agrees'] += 1
        for raw in seconds:
            if any(_same(c, item, raw) for item in firsts):
                counts[f'{part} second found'] += 1
                continue
            elsewhere = ' (first has it under another heading)' if any(_same(c, i, raw) for i in everything) else ''
            who = raw.get('who') or raw.get('owner')
            found.append(f'{part}: only second{elsewhere}: {raw["say"]}' + (f' [{who}]' if who else ''))
    return found


def _days(due: Any) -> str:
    return ', '.join(day.isoformat() if day else 'none' for day in due) or 'none'


def compare(conversations: tuple[Conversation, ...], second: Path) -> tuple[dict[str, list[str]], Counter[str]]:
    rows = {str(row['id']): row['answer'] for path in sorted(second.glob('*.yaml')) for row in _read(path)}
    counts: Counter[str] = Counter()
    found = {}
    for c in conversations:
        if c.id in rows:
            counts['conversations'] += 1
            found[c.id] = differences(c, rows[c.id], counts)
    return found, counts
