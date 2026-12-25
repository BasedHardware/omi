"""Order one record drain page: rows a seal woke first, without starving the backlog."""

import random

from config.record_drain import record_drain_woken_first_enabled


def select_records(store, now: float, limit: int) -> list[str]:
    """Up to ``limit`` due ``record_pending`` rows in claim order.

    A committed seal (a manual End included) sets ``available_at`` to 0; every other writer uses a real clock.
    Woken rows take at most half the page ahead of the backlog, and any left over follow it. Each group is
    shuffled so replicas reading the same page start on different rows; the per-row claim still decides who
    admits a row.
    """
    if not record_drain_woken_first_enabled():
        segments = store.due('record_pending', now, limit)
        random.shuffle(segments)
        return segments
    page = store.due_records(now, limit)
    woken = [segment for segment, available_at in page if available_at <= 0]
    backlog = [segment for segment, available_at in page if available_at > 0]
    # A page of one cannot be split, so a coin toss picks the side.
    share = limit // 2 or random.randrange(2)
    if len(page) == limit and len(woken) > share:
        # Wakes sort first, so they can push the backlog off the page: read its half directly.
        backlog = [segment for segment, _ in store.due_records(now, limit - share, above=0)]
    random.shuffle(woken)
    random.shuffle(backlog)
    return (woken[:share] + backlog + woken[share:])[:limit]
