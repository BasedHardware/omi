# Claim woken recordings first in each drain pass

SCA-4434. A committed seal, a manual End included, sets an existing `record_pending` job's `available_at` to 0, so
it is always on the next page read. The drain then shuffled the whole page, so a recording the user had just
ended could wait behind up to 99 backlog rows for most of a pass (15 to 30 s p50, 60 to 65 s p90).

Each pass now claims woken rows first, for at most half the page. The backlog follows, then any woken rows left
over. A page of one picks a side at random. If wakes push the backlog off a full page, one extra query reads the backlog's half directly. Both groups
are still shuffled, and the per-row claim still decides which replica admits a row. Leases, retry delays and
page size are unchanged.

`RECORD_DRAIN_WOKEN_FIRST` defaults on; false/off/0/no restores the single shuffled page on the next pass. The
contract is in [record seal and scheduling](../record-seal-and-scheduling.md). Go writes these rows but never
scans the `record_pending` page, so it needs no change.

Not covered: `record_seal_wake.py` wakes only jobs enqueued in the last two hours, so ending a longer recording
does not mark it woken.
