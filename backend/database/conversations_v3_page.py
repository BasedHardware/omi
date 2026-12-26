"""How many waiting recordings one builder pass seeds after a full page did not fit.

The size that worked stays on the builder lease, so the owner's later passes do not repeat the overflow. It is not
kept for good: one crowded hour would leave an owner with thousands of waiting recordings at one per pass. After
``GROWS_AFTER`` one pass tries the next larger size. The lease says so before that pass loads anything: whatever stops
it, the passes after it use the size that worked, and the next larger try waits its full time."""

from datetime import datetime, timedelta

FULL = 32
SIZE, SIZE_AT = 'v3_bounded_pending_limit', 'v3_bounded_pending_at'
LARGER = {1: 8, 8: None}  # None is the full page
GROWS_AFTER = timedelta(minutes=30)


def _due(lease, now):
    at = lease.get(SIZE_AT)
    return at is not None and now - at >= GROWS_AFTER


def to_try(lease, waiting, now):
    """``(size, larger)`` for this pass: None is the full page, ``larger`` says that it is more than the remembered
    size. A remembered size that holds the whole backlog is not needed."""
    size = lease.get(SIZE)
    if size not in LARGER or waiting < size:
        return None, False
    return (LARGER[size], True) if _due(lease, now) else (size, False)


def saved(lease, used, now):
    """The lease fields to write after a final commit that seeded ``used`` recordings."""
    if used >= FULL:
        return {field: None for field in (SIZE, SIZE_AT) if lease.get(field) is not None}
    if used == lease.get(SIZE) and lease.get(SIZE_AT) and not _due(lease, now):
        return {}
    return {SIZE: used, SIZE_AT: now}
