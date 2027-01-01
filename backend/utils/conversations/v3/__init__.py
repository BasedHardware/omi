"""Recording-derived conversations; independent of the episode engine."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Iterator, Mapping

from omi_logging import trace_context

_REQUEST_TRACE_ID: ContextVar[str] = ContextVar('v3_reconcile_trace_id', default='-')


@contextmanager
def bind_request_log_trace(headers: Mapping[bytes, bytes]) -> Iterator[None]:
    """Carry the validated request trace into the projection worker."""
    trace = trace_context(headers)
    token = _REQUEST_TRACE_ID.set(trace[0] if trace else '-')
    try:
        yield
    finally:
        _REQUEST_TRACE_ID.reset(token)


# A sweep task can drain other owed rows for the same owner. Carry its origin
# across executor hops and through the tasks it schedules, scoped to this delivery.
sweep_delivery = ContextVar('v3_sweep_delivery', default=False)


@contextmanager
def delivery_origin(origin):
    token = sweep_delivery.set(origin == 'sweep')
    try:
        yield
    finally:
        sweep_delivery.reset(token)


def request_log_trace_id() -> str:
    return _REQUEST_TRACE_ID.get()


class Conflict(RuntimeError):
    """Retryable v3 ownership and source-revision conflicts."""

    # (recordings, existing, planned rows) of a projection commit Firestore rejected for size (SCA-2918).
    size_commit: tuple[Mapping, Mapping, list] | None = None
    # The one pending recording the park is pinned on: its closure, loaded with nothing else, overflowed a closure
    # budget, or it alone feeds the new window whose planned id holds a deletion tombstone.
    head: str | None = None
    # The set-aside heads the overflowing load pulled back in (UnlockedPage.fenced).
    pulled: tuple[str, ...] = ()
    # The recordings that feed the new windows a target_deleted commit planned under deleted ids.
    feeders: tuple[str, ...] = ()
    # The recordings behind a source_changed commit that their owner deleted. The commit has set them aside.
    deleted_sources: tuple[str, ...] = ()
    # What the park log may say about the conflict (#27655): kinds and counts, never ids or content.
    detail: str = ''


@dataclass
class UnlockedPage:
    remaining: frozenset[str] = frozenset()
    cursor: str | None = None
    seeds: tuple[int, int] = (0, 0)  # (pending, unlocked) seeds this load read
    pending_ids: tuple[str, ...] = ()  # the pending recordings this load seeded
    quarantined: frozenset[str] = frozenset()  # pending recordings set aside for size (v3_size_quarantine)
    # Documents this load pulled in on their own, not through a pending seed: the lease's open window and
    # its direct sources. A size rejection of one of them is not the seed's to answer for.
    independent: frozenset[str] = frozenset()
    closed_window: str | None = None  # the lease's window, closed since and left out: the commit drops the pointer
    # The derived rows each recording's time-neighbour query loaded: an independent document's neighbours
    # load on every pass too, so the attribution veto follows these edges as well as claims and sources.
    neighbours: dict[str, frozenset[str]] = field(default_factory=dict)
    # The set-aside heads this load pulled back in because a recording it loaded meets their time
    # (database.conversations_v3._heads_met): its overflow is not its seed's to answer for.
    fenced: frozenset[str] = frozenset()
    # The held set-aside heads' times, read once per load ladder (database.conversations_v3._held_head_spans).
    head_spans: dict[str, Any] | None = None
    interval_loaded: bool = False
    interval_retries: dict[str, datetime] = field(default_factory=dict)
    interval_cards: set[str] = field(default_factory=set)

    def for_commit(self, loaded):
        # An unpaged load still needs to persist new retries and prune expired ones.
        return self if self.interval_loaded or self.interval_retries else loaded


# One builder pass reads at most SIBLING_READS pending capture-index documents to find the off-page siblings of every
# held device-sync file together (database.conversations_v3._hold_for_pending_siblings), across all its load attempts.
SIBLING_READS = 32
# ... and spends at most SIBLING_SECONDS on those lookups (each query also has its own short timeout), far inside the
# builder lease (LEASE_SECONDS, 240 s).
SIBLING_SECONDS = 10.0
# The lookup for a file only the sync window still holds (``outline.SIBLING_BY_WINDOW``) has an allowance of its own,
# so it never spends the one above: at most SIBLING_WINDOW_READS documents and SIBLING_WINDOW_SECONDS per pass.
SIBLING_WINDOW_READS = 16
SIBLING_WINDOW_SECONDS = 3.0
# How soon a source held past its settlement deadline is looked at again (``preview_wakes``).
SETTLE_RETRY = timedelta(seconds=30)


@dataclass
class SiblingReads:
    """The held-sibling read allowance of one builder pass, shared by every load attempt in it: SIBLING_READS documents
    and SIBLING_SECONDS of lookup time. ``failed``: a lookup in this pass failed, so no later attempt looks again and
    every stretch keeps main's plan.

    ``window`` is the sync-window lookup's own allowance for the pass (``widened``): its reads, its failure and its
    clock are kept there, so they never change what the lookups above have left on a later load attempt."""

    left: int = SIBLING_READS
    failed: bool = False
    deadline: float | None = None  # time.monotonic() by which the pass's lookups stop (set by the first one)
    seconds: float = SIBLING_SECONDS
    window: 'SiblingReads | None' = None

    def widened(self) -> 'SiblingReads':
        """The sync-window lookup's allowance, never above what this one has left: a pass's load ladder reads at most
        SIBLING_READS documents in all. (After a batch-cap retry these lookups still have their whole remainder.)"""
        if self.window is None:
            self.window = SiblingReads(left=SIBLING_WINDOW_READS, seconds=SIBLING_WINDOW_SECONDS)
        self.window.left = min(self.window.left, self.left)
        return self.window


# Its owner deleted this recording, but the row is still stored. No new conversation takes its words in.
OWNER_DELETED = 'v3_owner_deleted'


def _deleted(recording) -> bool:
    return bool(recording.get('deleted') or recording.get(OWNER_DELETED))


def preview_wakes(rows, recordings, now: datetime | None = None) -> dict[str, datetime]:
    """Keep one recording pending per preview, each source a held Finish waits on, and each source of a
    settling older stretch, and each unplaced capture still owing its transcript, until its deadline."""
    wakes: dict[str, datetime] = {}
    for row in rows:
        due = row.get('_v3_preview_due_at')
        if not isinstance(due, datetime):
            continue
        rid = next(
            (rid for rid in row.get('v3_recording_ids', ()) if rid in recordings and not _deleted(recordings[rid])),
            None,
        )
        if rid is not None:
            wakes[rid] = min(due, wakes.get(rid, due))
    # A held Finish keeps its own recording, and every source whose speech after the cut waits, pending
    # until the hold ends (outline.HOLD_UNTIL): the next load still finds the cut and that speech.
    for rid, recording in recordings.items():
        due = recording.get('_v3_hold_until')
        if isinstance(due, datetime) and not _deleted(recording):
            wakes[rid] = min(due, wakes.get(rid, due))
    # An older stretch left out while its speech settles (outline.SETTLE_UNTIL) keeps its sources pending until then.
    # One held past its deadline (an unloaded pending sibling) is looked at again SETTLE_RETRY after ``now`` instead of
    # heading every page: rotated on its own, before it meets the source's other wakes, so it never moves an earlier
    # Finish or preview wake.
    for rid, recording in recordings.items():
        due = recording.get('_v3_settle_until')
        if isinstance(due, datetime) and not _deleted(recording):
            if now is not None and due <= now:
                due = now + SETTLE_RETRY
            wakes[rid] = min(due, wakes.get(rid, due))
    # A capture still owing its transcript stays loadable until its hold ends (pending_hold.VISIBLE_UNTIL), unless this
    # pass placed it on a row.
    placed = {rid for row in rows for rid in row.get('v3_recording_ids') or ()}
    for rid, recording in recordings.items():
        due = recording.get('_v3_capture_visible_until')
        if isinstance(due, datetime) and rid not in placed and not recording.get('deleted'):
            wakes[rid] = min(due, wakes.get(rid, due))
    return wakes
