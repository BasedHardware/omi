"""Reliability experiment ``commit_wake``: a commit tells the serving backend which owner to project.

The GPU pump commits a result to its owner's log but has no projector: writing the result into the
conversation belongs to the serving backend, which learns of the commit only from its sweep (one page
per serving tick). With the experiment on, the pump's ``on_committed`` hook hands the owner id to
``CommitWakeSender``, which posts it to ``/v2/batch-pipeline/commit-wake`` on the serving backend, and
that endpoint asks ``wakes()`` for one targeted walk of the owner's log (the walk the provider route
already uses, ``Serving.drain_settled_async``).

The wake is a hint held in memory on both sides. Nothing durable changes: a wake that is dropped,
refused or lost with its process leaves the committed row exactly where the sweep finds it today,
and the walk passes the same predecessor, privacy and receipt fences as any other projection.

What can go wrong with a hint, and what happens then:

- Lost (send failure, full worker queue, serving instance stopped with the wake in memory): nothing
  retries it; the sweep writes the row. Seen as ``sent`` on the workers against ``received`` here,
  and as rows of the admitted cohort written on path ``sweep`` (``commit_to_text``).
- Duplicate (two wakes for one owner, on one instance or two): one walker per owner at a time. In
  one process the second folds into at most one more walk; on another instance it meets the owner
  claim and retries (below). Every row is written once: the assignment transaction's fences decide.
- Busy owner claim (this owner is being walked by a scan, a drain or another wake, here or on
  another instance): that walker may have read the log tail before this commit landed, so the walk
  is retried after each of ``BUSY_RETRY_DELAYS``, then left to the sweep (``walk_gave_up``).
- Wake ahead of the row: the worker sends only after its commit transaction returned and Firestore
  reads are strongly consistent, so the walk sees the row. A walk that finds nothing to write
  (``walk_empty``) means another walker already wrote it.

The worker side lives in ``commit_wake_sender`` (stdlib and the compute client only, so the GPU image
gains no dependency and imports nothing of the serving role); this module is the serving side.
"""

import logging
import time

from prometheus_client import Counter, Histogram

from utils.executors import batch_serving_executor, run_blocking
from utils.batch_pipeline.commit_wake_sender import (
    EXPERIMENT,
    FAILURE_LOG_EVERY,
    MAX_OWNERS_PER_CALL,
    MAX_PENDING_OWNERS,
    CommitWakeSender,
    enabled,
    sender_from_env,
)

# The experiment's one public surface: the worker half is re-exported beside the serving half.
__all__ = [
    'BUSY_RETRY_DELAYS',
    'COMMIT_WAKE',
    'EXPERIMENT',
    'FAILURE_LOG_EVERY',
    'MAX_OWNERS_PER_CALL',
    'MAX_PENDING_OWNERS',
    'CommitWakeSender',
    'enabled',
    'note_maintenance_commit',
    'request',
    'sender_from_env',
    'wakes',
]

logger = logging.getLogger(__name__)

# --- Serving side ---------------------------------------------------------------------------------

# A walk that met a busy owner claim is tried again after each of these, then left to the sweep. The
# sleeps are taken outside the drain gate, so a waiting owner holds none of its four slots.
BUSY_RETRY_DELAYS = (0.5, 1.0, 2.0, 4.0)
# Seconds a wake waits before its first walk. When the wake is sent, the pump's drain loop is still
# making its next commit attempt for that owner, and the units of one upload commit one after another:
# after the wait one walk serves them all, and it does not start under the worker's own transactions.
# Local load test (three serving processes, one emulator): serving-side transaction retries were about
# twice the no-wake level with no wait and about a quarter above it with this one. The emulator locks
# more coarsely than production does, so read that as a direction, not a size.
SETTLE_SECONDS = 0.5
# The owner claim was held. With the owner drain on the walk takes it once for all its rows and stops as
# ``claim_busy``. With the drain switched off it is taken per row: the assignment refuses with
# ``ProjectionBlocked('projection assignment claim busy')`` and the walk names that stop from the message
# (``projection_walk_stop.walk_block_stop``). The sweep's own block label for the same refusal,
# ``assignment_claim_busy``, is never a walk stop.
BUSY_STOPS = frozenset({'claim_busy', 'blocked_projection_assignment_claim_busy'})
# Also the Firestore read origin of a wake's walk: ``task:batch_commit_wake``.
TASK_NAME = 'batch_commit_wake'
# Owners whose receipt time is kept for the start histogram; past this a wake still walks, untimed.
MAX_TIMED_OWNERS = 8192

OUTCOMES = (
    'received',  # owner ids that arrived in a commit-wake call
    'accepted',  # of those, owners the rule admits: a walk was asked for
    'walk_started',  # a walk began on a worker thread (one per wake round, not per retry)
    'walk_wrote',  # a try advanced the owner's chain by at least one row
    'walk_empty',  # the chain had nothing left to write: another walker got there first
    'walk_stopped',  # the chain is held for another reason (privacy, a failing head, a deadline)
    'walk_busy',  # one try met a busy owner claim
    'walk_retried',  # one retry after a busy claim
    'walk_gave_up',  # still busy after the last retry: left to the sweep
    'walk_error',  # the walk raised
    'maintenance_commit',  # a serving-side commit of an admitted owner asked the in-process drain
)
COMMIT_WAKE = Counter(
    'omi_batch_pipeline_commit_wake_total',
    'Commit wakes on the serving backend, by what became of them',
    ['outcome'],
)
for _outcome in OUTCOMES:
    COMMIT_WAKE.labels(_outcome)
WAKE_START = Histogram(
    'omi_batch_pipeline_commit_wake_start_seconds',
    'Receipt of a commit wake to the start of its walk on a worker thread, settle delay included',
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30),
)

_wakes = None
# owner -> monotonic receipt of its oldest wake no walk has started for; owner -> busy tries so far.
_received: dict[str, float] = {}
_busy: dict[str, int] = {}


def wakes():
    """Per-process owner wakes; created on first use so importing this module constructs nothing.

    The provider route's coalescer with a short settle delay (``SETTLE_SECONDS``) and no head-wait
    round: the worker has already committed. Wakes for one owner that arrive before or during its walk
    fold into at most one more. A walk that met a busy owner claim is retried after each of
    ``BUSY_RETRY_DELAYS``.
    """
    global _wakes
    if _wakes is None:
        from utils.batch_pipeline.provider_drain import OwnerDrainCoalescer

        _wakes = OwnerDrainCoalescer(
            _project_owner,
            head_wait=lambda: 0.0,
            delay=SETTLE_SECONDS,
            retry_delays=BUSY_RETRY_DELAYS,
            task_name=TASK_NAME,
            fold_settle=True,
        )
    return _wakes


def _count(outcome: str, amount: int = 1) -> None:
    try:
        COMMIT_WAKE.labels(outcome).inc(amount)
    except Exception:
        pass  # Counting never fails a wake.


def _settle(walk) -> bool:
    """Count what one try of an owner's wake came to. True asks the coalescer for a retry."""
    stop = getattr(walk, 'stop', None) or 'end'
    if walk is None or stop == 'error':
        _count('walk_error')
        return False
    if walk.advanced:
        _count('walk_wrote')
    if stop in BUSY_STOPS:
        # Also when this try wrote rows first (the row-by-row claim): the rest of the chain is still owed.
        _count('walk_busy')
        return True
    if not walk.advanced:
        _count('walk_empty' if stop == 'end' else 'walk_stopped')
    return False


async def _project_owner(owner_id: str) -> bool:
    from utils.batch_pipeline.serving import serving_for_stage
    from utils.sync.stage import current_stage

    tries = _busy.get(owner_id, 0)
    # Taken on every try: a wake that arrived during a retry wait is served by that retry, and its
    # receipt time must not be left behind for a later wake to be timed from.
    received = _received.pop(owner_id, None)

    def started() -> None:
        # On the worker thread, as the walk begins: the wait for a drain slot and a thread is over.
        if tries:
            _count('walk_retried')
            return
        _count('walk_started')
        if received is not None:
            WAKE_START.observe(max(0.0, time.monotonic() - received))

    try:
        service = await run_blocking(batch_serving_executor(), serving_for_stage, current_stage())
        # A retry (the claim was busy) peeks the claim before the merge drain; the last try drains as before.
        options = {'claim_first': True} if 0 < tries < len(BUSY_RETRY_DELAYS) else {}
        walk = await service.drain_settled_async(owner_id, origin='wake', started=started, **options)
    except Exception:
        _busy.pop(owner_id, None)
        _count('walk_error')
        raise
    if not _settle(walk):
        _busy.pop(owner_id, None)
        return False
    if tries >= len(BUSY_RETRY_DELAYS):
        # The holder of the claim, or the sweep, writes the row; the wake has done what a hint can.
        _busy.pop(owner_id, None)
        _count('walk_gave_up')
        logger.info('event=batch_commit_wake outcome=gave_up tries=%d', tries + 1)
        return False
    _busy[owner_id] = tries + 1
    return True


def request(owner_ids: list[str]) -> int:
    """Ask for one walk per admitted owner. Must be called on the event loop. Returns the owners accepted."""
    _count('received', len(owner_ids))
    admitted = [owner_id for owner_id in owner_ids if enabled(owner_id)]
    if not admitted:
        return 0
    _count('accepted', len(admitted))
    coalescer = wakes()
    now = time.monotonic()
    for owner_id in admitted:
        if owner_id in _received or len(_received) < MAX_TIMED_OWNERS:
            _received.setdefault(owner_id, now)
        coalescer.request(owner_id)
    logger.info('event=batch_commit_wake outcome=requested owners=%d', len(admitted))
    return len(admitted)


def note_maintenance_commit(owner_id: str, projector) -> bool:
    """A serving-side pass committed rows of ``owner_id``: no worker sends a wake for those.

    For an admitted owner, hand the owner to this process's drain so the rows are written when the
    pass ends instead of when a sweep page reaches them. Called on a worker thread; the hand-over is
    the projector's own thread-safe request. Returns whether the drain was asked.
    """
    if projector is None or not enabled(owner_id):
        return False
    projector.request_drain(owner_id, reason='targeted_wake')
    _count('maintenance_commit')
    return True
