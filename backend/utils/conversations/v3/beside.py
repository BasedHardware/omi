"""Lines beside a deletion that their recording had no room to mark, through a builder pass. No I/O."""

from collections.abc import Iterable, Mapping
from typing import Any

from database.conversation_disclosure import CLEAN_OF, UNMARKED, unmarked_lines
from database.conversations_v3_unread_lines import BESIDE


def name(recordings: Mapping[str, dict[str, Any]], cards: Mapping[str, Mapping[str, Any]]) -> Iterable[dict[str, Any]]:
    """The loaded recordings, each with the lines that a conversation on it names, for ``matcher`` to skip."""
    for card in cards.values():
        if marks := unmarked_lines(card):
            for rid in card.get('v3_recording_ids') or ():
                if rid in recordings:
                    recordings[rid][BESIDE] = [*(recordings[rid].get(BESIDE) or ()), *marks]
    return recordings.values()


def carry(
    rows: Iterable[dict[str, Any]],
    cards: Mapping[str, Mapping[str, Any]],
    retire: Mapping[str, Mapping[str, Any]] | None = None,
) -> None:
    """Give each planned conversation the entries that lie in its time, so that no later pass is without them.

    One that takes over a retired conversation is clean only of the deletions that this one is clean of too.
    """
    survivors = {row['id']: row for row in rows if row.get(CLEAN_OF)}
    for cid, patch in (retire or {}).items():
        if survivor := survivors.get(patch.get('sync_merged_into')):
            clean = (cards.get(cid) or {}).get(CLEAN_OF) or ()
            survivor[CLEAN_OF] = [deleted for deleted in survivor[CLEAN_OF] if deleted in clean]
    marked = [(card, marks) for card in cards.values() if (marks := unmarked_lines(card))]
    for row in rows if marked else ():
        start, end, known = row.get('started_at'), row.get('finished_at'), unmarked_lines(row)
        if row.get('deleted') or not start or not end:
            continue
        on = set(row.get('v3_recording_ids') or ())
        near = [
            mark
            for card, marks in marked
            if on.intersection(card.get('v3_recording_ids') or ())
            for mark in marks
            if ('start' not in mark or mark['start'] < end and mark['end'] > start) and mark not in known
        ]
        if near:
            row[UNMARKED] = [*known, *near]
