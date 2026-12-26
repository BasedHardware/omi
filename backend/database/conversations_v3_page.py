"""How many waiting recordings one builder pass seeds after a full page did not fit.

The size that worked stays on the builder lease, so the owner's later passes do not repeat the overflow. It is not
kept for good: one crowded hour would leave an owner with thousands of waiting recordings at one per pass. After
``GROWS_AFTER`` a pass tries the next larger size. If that does not fit either, the pass falls back as after a full
page, and the wait starts again."""

from datetime import datetime, timedelta

FULL = 32
SIZE, SIZE_AT = 'v3_bounded_pending_limit', 'v3_bounded_pending_at'
LARGER = {1: 8, 8: None}  # None is the full page
GROWS_AFTER = timedelta(minutes=30)


def _due(lease, now):
    at = lease.get(SIZE_AT)
    return isinstance(at, datetime) and now - at >= GROWS_AFTER


def to_try(lease, waiting, now):
    """The size for this pass, None for the full page. A remembered size that holds the whole backlog is not needed."""
    size = lease.get(SIZE)
    if size not in LARGER or waiting < size:
        return None
    return LARGER[size] if _due(lease, now) else size


def saved(lease, used, now):
    """The lease fields to write after a final commit that seeded ``used`` recordings."""
    if used >= FULL:
        return {field: None for field in (SIZE, SIZE_AT) if lease.get(field) is not None}
    if used == lease.get(SIZE) and lease.get(SIZE_AT) and not _due(lease, now):
        return {}
    return {SIZE: used, SIZE_AT: now}
