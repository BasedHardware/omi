"""Lines beside a deletion that their recording had no room to mark, through a builder pass. No I/O."""

from collections.abc import Iterable, Mapping
from typing import Any

from database.conversation_disclosure import UNMARKED
from database.conversations_v3_unread_lines import BESIDE


def name(recordings: Mapping[str, dict[str, Any]], cards: Iterable[Mapping[str, Any]]) -> None:
    """Let ``matcher`` skip on each loaded recording the lines that a conversation on it names."""
    for card in cards:
        if marks := card.get(UNMARKED):
            for rid in card.get('v3_recording_ids') or ():
                if rid in recordings:
                    recordings[rid][BESIDE] = [*(recordings[rid].get(BESIDE) or ()), *marks]


def carry(rows: Iterable[dict[str, Any]], cards: Iterable[Mapping[str, Any]]) -> None:
    """A planned conversation takes over the entries that lie in its time, so that no later pass is without them."""
    marked = [card for card in cards if card.get(UNMARKED)]
    for row in rows if marked else ():
        start, end, known = row.get('started_at'), row.get('finished_at'), list(row.get(UNMARKED) or ())
        if row.get('deleted') or not start or not end:
            continue
        on = set(row.get('v3_recording_ids') or ())
        near = [
            mark
            for card in marked
            if on.intersection(card.get('v3_recording_ids') or ())
            for mark in card[UNMARKED]
            if mark['start'] < end and mark['end'] > start and mark not in known
        ]
        if near:
            row[UNMARKED] = [*known, *near]
