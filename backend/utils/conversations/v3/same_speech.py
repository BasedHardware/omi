"""Whether two recorded lines are the same speech, captured twice.

The planner shows such speech once (``outline.stretches``). An export leaves out a copy of words the owner deleted
(``utils/conversations/deleted_copies.py``).
"""

from datetime import datetime, timedelta
from difflib import SequenceMatcher

# How far apart the two lines may start.
START_REACH = timedelta(seconds=20)
# Clock slack between two recordings.
OVERLAP_SLACK = timedelta(seconds=2)


def normalized(text: str) -> str:
    return ' '.join(text.casefold().split())


def repeats(
    text: str, start: datetime, end: datetime, old: str, old_start: datetime, old_end: datetime, *, exact: bool = False
) -> bool:
    """Both texts are ``normalized``, and the lines start within ``START_REACH``. ``exact``: only the same words."""
    return (
        start <= old_end + OVERLAP_SLACK
        and end >= old_start - OVERLAP_SLACK
        and (
            text == old
            or (
                not exact
                and min(len(text.split()), len(old.split())) >= 6
                and SequenceMatcher(None, text, old).ratio() >= 0.92
            )
        )
    )
