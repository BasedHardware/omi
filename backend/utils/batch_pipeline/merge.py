"""Ordered durable result log. Projection consumers must use stable segment IDs."""

from collections import Counter, OrderedDict
from collections.abc import Callable, Iterator
import logging
import math
import threading
import time
from typing import Any, TypeGuard

from google.api_core.exceptions import Aborted, FailedPrecondition, GoogleAPICallError

from config.batch_pipeline import (
    MERGE_GONE_HEAD_SECONDS,
    MERGE_STALE_HEAD_SECONDS,
    merge_catch_up_depth,
    merge_head_wait_seconds,
    merge_stale_head_skip,
    provider_backlog_held,
    provider_merge_membership_enabled,
    recovered_merge_release_enabled,
)
from config import batch_pipeline_ambient as ambient, reliability_experiments
from config.policy.kill_switches import kill_switch
from config.record_drain import capture_age_priority
from config.record_latency import record_fresh_merge_enabled
from database import batch_pipeline_allowance_hold as allowance_hold
from database.batch_engine_pin import read_pin
from database.batch_pipeline_privacy import BatchPrivacyBlocked, BatchPrivacyReason
from database.batch_pipeline_projection_outbox import arm as arm_projection
from database.batch_pipeline_store import Store
from database.batch_pipeline_queue_flow import result_queue
from utils.observability.queue_flow import record_queue_rows
from utils.batch_pipeline import backlog_release, backlog_release_checks, free_ready, merge_wait
from utils.batch_pipeline.deleted_merge_head import foreground_after, next_live_result
from utils.batch_pipeline.result_protocol import merge_markers
from utils.batch_pipeline.held_terminal import held_without_recovery
from utils.batch_pipeline.correctness_metrics import record as record_correctness
from utils.batch_pipeline.scheduler import owner_key, requeue_due_retry
from utils.batch_pipeline.vendor_route_contracts import CUT_FIELD
from utils.batch_pipeline.metrics import QueueMetrics
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

# A missing head-wait index falls back to strict order; retry the query after this.
HEAD_WAIT_UNAVAILABLE_RETRY_SECONDS = 300
# Pending fresh rows read per probe (the query cap); an owner rarely has more in flight.
FRESH_PROBE_ROWS = 32
# Ready rows scanned when a blocked record sibling hides independent work.
RECORD_SIBLING_PROBE_ROWS = FRESH_PROBE_ROWS + 128
# Pending rows a stale-head skip reads ahead of its row; more refuses the skip.
STALE_HEAD_PAGE_ROWS = 128
# Per lease-waiting state, the clock that must be 30+ min old: due that long, or a lease
# that expired that long ago. Lease-ending paths reset lease_until to 0, so ready/retry
# rows use available_at. Any other unready state may be about to finish.
_STARVED_CLOCKS = {'ready': 'available_at', 'retry': 'available_at', 'leased': 'lease_until'}
# Content siblings a recovery wake may release with the recovered unit.
RELEASE_SIBLINGS_MAX = 32
# Stale-head promotion (see OrderedMerge._promote_stale_heads).
STALE_HEAD_SWITCH = 'BATCH_PIPELINE_MERGE_STALE_HEAD_PROMOTE_ENABLED'
# Due retry rows one blocked commit promotes; later drains take the rest.
STALE_HEAD_PROMOTE_ROWS = 8
# Process-wide promotion transactions per second, and the burst a quiet process may spend.
STALE_HEAD_PROMOTE_RATE = 2.0
STALE_HEAD_PROMOTE_BURST = 16
# A row is promoted at most this many times; after that recovery and the head wait own it.
STALE_HEAD_PROMOTIONS_PER_ROW = 3
# Owners whose promotion stopped at a bound are continued on later drains: bounded and expiring.
STALE_OWNERS_TRACKED = 1024
STALE_OWNER_TTL_SECONDS = 600.0
_HEAD_STATES = frozenset({'ready', 'leased', 'retry', 'record_pending', 'privacy_blocked'})
_FRESH_FIRST_HEAD_STATES = _HEAD_STATES | {'result_ready'}
_RELEASE_HEAD_STATES = _FRESH_FIRST_HEAD_STATES | {'held'}
_GONE_HEAD_STATES = _HEAD_STATES | {'dead', 'provider_pending', 'vendor_held'}
# Aged GPU results may cross the depth cap one at a time per owner.
GPU_DEPTH_HOLD_AGE_SECONDS = 6 * 3600
GPU_AGED_RELEASE_INTERVAL_SECONDS = 60
# Refill the per-watermark release budget after one full cooldown-sized window.
GPU_AGED_RELEASES_PER_PROJECTION_WATERMARK_MAX = 16
GPU_AGED_RELEASE_BUDGET_WINDOW_SECONDS = (
    GPU_AGED_RELEASE_INTERVAL_SECONDS * GPU_AGED_RELEASES_PER_PROJECTION_WATERMARK_MAX
)
GPU_AGED_RELEASE_SWITCH = 'BATCH_PIPELINE_MERGE_AGED_GPU_RELEASE_ENABLED'
QUEUED_GPU_FRESH_BYPASS_SWITCH = 'BATCH_PIPELINE_MERGE_QUEUED_GPU_FRESH_BYPASS_ENABLED'
_WAIT_BUCKETS = (60, 120, 300, 600, 1800)
# Unready states that may still produce a result within the head wait however old the row is:
# a unit in a vendor call, and a privacy fence that an account action can lift at any moment.
_GONE_EXEMPT_STATES = frozenset({'provider_running', 'privacy_blocked'})
# Owners whose last refused commit was waiting out the head wait, and when that wait ends.
WAIT_DUE_TRACKED = 4096
# Pending rows a gone-head skip reads ahead of the earliest ready row; more keeps the wait.
GONE_HEAD_PAGE_ROWS = 32
# The held-provider GPU bypass has its own bounded capture-order scan.
HELD_GPU_PAGE_ROWS = 160
HELD_GPU_MAX_PAGES = 8
HELD_GPU_RECORDINGS = 5


class HeadWaitUnavailable(Exception):
    """The head-wait query has no serving index; the merge keeps strict order."""


class _FreshGateReadError(Exception):
    def __init__(self, error: GoogleAPICallError):
        self.error = error


def _wait_bucket(seconds: float) -> str:
    return next((f'lt{bound}' for bound in _WAIT_BUCKETS if seconds < bound), f'ge{_WAIT_BUCKETS[-1]}')


def _catch_up(job: dict) -> bool:
    # Only rows classified at admission; record-lane and older rows keep the plain order.
    if job.get('fresh_capture') is False:
        return True
    # Provider rows admitted before provider admission stamped the class are backlog by now:
    # without this they would commit in plain order ahead of the owner's fresh rows.
    return (
        job.get('fresh_capture') is None
        and (job.get('stt_route') or {}).get('stt_route') == 'provider'
        and provider_merge_membership_enabled()
    )


def _backlog_held(job: dict) -> bool:
    """Metered release checks payment in read(). Legacy release must check it here."""
    # Independent of the membership switch: rows it stamped stay eligible for the head wait
    # after it is turned off, so the hold must outlive it (2026-11-13, 1,700 commits a minute
    # an hour after the switch went off).
    return (
        (job.get('stt_route') or {}).get('stt_route') == 'provider'
        and job.get('fresh_capture') is not True
        and (provider_backlog_held() or not backlog_release.paid_owner(job.get('owner_id', '')))
    )


def _ready_since(row: dict) -> float | None:
    """When the row became ready. A provider row settled before provider settle stamped
    ``ready_at`` carries a settle instant on its intent."""
    if row.get('ready_at') is not None:
        return row['ready_at']
    if (row.get('stt_route') or {}).get('stt_route') == 'provider' and provider_merge_membership_enabled():
        return (row.get('provider_intent') or {}).get('settled_at')
    return None


def _ready_gpu(row: dict) -> bool:
    return (
        row.get('merge_pending') is True
        and row.get('state') == 'result_ready'
        and not row.get('shadow')
        and not _backlog_held(row)
        and (row.get('stt_route') or {}).get('stt_route') in (None, 'parakeet')
    )


def _held_gpu_rows(fetch_page: Callable[..., list[dict]], key: str) -> Iterator[dict]:
    cursor = None
    for _ in range(HELD_GPU_MAX_PAGES):
        page = fetch_page(key, HELD_GPU_PAGE_ROWS, after=cursor)
        yield from page
        if len(page) < HELD_GPU_PAGE_ROWS:
            return
        last = page[-1]
        cursor = (last['capture_at'], last['segment_id'])


def _fresh_pick(
    rows: list[dict], now: float, wait: float, *, skip_gone: bool = False, timed: bool = True
) -> tuple[dict | None, dict | None]:
    """The earliest pending fresh row once ready. If it is not, and a ready fresh
    row has waited ``wait`` behind it, the earliest ready one (the bounded head
    wait among fresh rows; the skipped row appends later as late_capture).

    ``skip_gone`` (gone-head skip, rule commit_wake): the earliest ready one also when every
    earlier row is gone (``_gone``), without the wait. ``timed`` false leaves out the wait-based
    pick: for a caller whose own gate has already refused it."""
    if not rows:
        return None, None
    if rows[0].get('state') == 'result_ready':
        return rows[0], None
    ready = [row for row in rows if row.get('state') == 'result_ready']
    # A provider row settled while the ready_at stamp was off (or had it removed) carries a
    # settle instant on its intent. Reading only ready_at left such rows behind an unready
    # earlier fresh row until ready_at was restored.
    waited = max((now - since for row in ready if (since := _ready_since(row)) is not None), default=None)
    if timed and wait > 0 and waited is not None and waited >= _ambient_wait(ready[0], wait):
        earlier = [row['segment_id'] for row in rows[: rows.index(ready[0])]]
        return ready[0], {'segment_ids': earlier, 'state': rows[0].get('state'), 'waited': waited}
    if skip_gone and wait > 0 and ready:
        ahead = rows[: rows.index(ready[0])]
        reasons = [_gone(row, now, wait) for row in ahead]
        if all(reasons):
            return ready[0], {
                'segment_ids': [row['segment_id'] for row in ahead],
                'state': rows[0].get('state'),
                'waited': waited or 0.0,
                'gone': reasons[0],
            }
    return None, None


def _vendor_may_arrive(job: dict, state: str, now: float, wait: float) -> bool:
    """A vendor-route unit that may still settle within the wait, however long ago it was admitted.

    A held unit is sent again at ``vendor_hold.redrive_at``: due within the wait (or with no clock to
    say) keeps the wait. A pending unit made eligible within the last ``MERGE_GONE_HEAD_SECONDS`` (a
    redrive, a slot wait) was requeued recently, like a lease-waiting row on its own clock."""
    if state == 'vendor_held':
        hold = job.get('vendor_hold')
        due = hold.get('redrive_at') if isinstance(hold, dict) else None
        return not _number(due) or due - now <= wait
    if state == 'provider_pending':
        eligible = job.get('provider_eligible_at')
        return _number(eligible) and now - eligible < MERGE_GONE_HEAD_SECONDS
    return False


def _number(value) -> TypeGuard[float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _queued_gpu_head(job: dict, now: float) -> bool:
    available = job.get('available_at')
    return (
        job.get('state') == 'ready'
        and (job.get('stt_route') or {}).get('stt_route') in (None, 'parakeet')
        and _number(available)
        and available <= now
    )


def _awaits_cut(job: dict) -> bool:
    return job.get('state') in ('provider_pending', 'quarantined') and bool(job.get(CUT_FIELD))


def _passed_by_siblings(job: dict) -> bool:
    """Later pieces of its recording go on without it: it is held, waits on deleted time, or was deleted."""
    retired = job.get('state') == 'privacy_blocked' and job.get('merge_pending') is False
    return retired or _awaits_cut(job) or held_without_recovery(job)


def _gone(job: dict, now: float, wait: float) -> str | None:
    """Why an unready pending row cannot get its result within the head wait, or None.

    ``dead``: a terminal row that still holds its place. ``not_due``: queued or retrying, and not
    leasable for longer than the wait, or waiting on deleted time. ``aged``: admitted
    ``MERGE_GONE_HEAD_SECONDS`` ago and still without a result; a row in a lease-waiting state must
    also have sat that long on its own clock
    (``_STARVED_CLOCKS``: due that long, or its lease expired that long ago), so a row that was
    requeued, released or leased recently keeps the wait, and so does a vendor-route unit about to
    be sent again (``_vendor_may_arrive``). A row on a GPU now, in a vendor call, or
    privacy-blocked is never gone: it may finish, or be released, inside the wait."""
    state = job.get('state')
    if state == 'result_ready' or not isinstance(state, str) or state in _GONE_EXEMPT_STATES:
        return None
    if state == 'dead':
        return 'dead'
    if _awaits_cut(job):
        return 'not_due'
    clock = job.get(_STARVED_CLOCKS[state]) if state in _STARVED_CLOCKS else None
    if state in ('ready', 'retry') and _number(clock) and clock - now > wait:
        return 'not_due'
    if state in _STARVED_CLOCKS and not (_number(clock) and now - clock >= MERGE_GONE_HEAD_SECONDS):
        return None
    if _vendor_may_arrive(job, state, now, wait):
        return None
    if _number(job.get('enqueued_at')) and now - job['enqueued_at'] >= MERGE_GONE_HEAD_SECONDS:
        return 'aged'
    return None


def _gone_ahead(page: list[dict], now: float, wait: float) -> dict | None:
    """The owner's earliest ready pending row and the gone rows captured before it, from a pending page.

    None when nothing is ahead of it, when any row ahead may still arrive, or when the page ends
    before a ready row (a longer backlog keeps the wait)."""
    ahead: list[dict] = []
    for job in page:
        if job.get('state') == 'result_ready':
            if not ahead:
                return None
            return {
                'candidate': job['segment_id'],
                'ahead': [row['segment_id'] for row in ahead],
                'reason': _gone(ahead[0], now, wait),
            }
        if _gone(job, now, wait) is None:
            return None
        ahead.append(job)
    return None


def _promotable(row: dict, now: float) -> bool:
    """A due retry whose promotion cannot cycle.

    Worker failures and lease expiries charge an attempt, and an allowance hold parks. An
    admission refusal refunds its attempt (``Scheduler.defer``), so a non-allowance policy
    hold or an unevaluated refusal stays with recovery and the head wait, as before."""
    if row.get('state') != 'retry' or row.get('available_at', math.inf) > now:
        return False
    if row.get('stale_head_promotions', 0) >= STALE_HEAD_PROMOTIONS_PER_ROW:
        return False
    decision = row.get('compute_decision') or {}
    if decision.get('outcome') == 'held':
        return allowance_hold.enabled() and allowance_hold.eligible(row)
    return bool(decision) or not row.get('admission_refusals')


def _aged_priority(job: dict, now: float) -> int:
    """The stored class, lowered by capture age the way record intake classifies (never raised)."""
    age = now - job.get('capture_at', math.nan) - (job.get('duration_seconds') or 0)
    return max(int(job['priority']), int(capture_age_priority(age)))


class _TokenBucket:
    def __init__(self, rate: float, burst: int, clock=time.monotonic):
        self.rate, self.burst, self.clock = rate, float(burst), clock
        self.tokens, self.at = float(burst), clock()
        self.lock = threading.Lock()

    def take(self) -> bool:
        with self.lock:
            now = self.clock()
            self.tokens = min(self.burst, self.tokens + (now - self.at) * self.rate)
            self.at = now
            if self.tokens < 1:
                return False
            self.tokens -= 1
            return True

    def empty(self) -> bool:
        with self.lock:
            return min(self.burst, self.tokens + (self.clock() - self.at) * self.rate) < 1


_PROMOTIONS = _TokenBucket(STALE_HEAD_PROMOTE_RATE, STALE_HEAD_PROMOTE_BURST)


def _awaiting_projection(tx, owner: dict) -> int:
    """Committed rows not yet projected. A missing watermark row never holds a commit."""
    sequence = owner.get('log_sequence', 0)
    projected = owner.get('projection_watermark')
    if not projected:
        return sequence
    done = tx.get('results', projected).get('log_sequence')
    return sequence - done if done else 0


def _ambient_wait(row: dict, wait: float) -> float:
    # Older unbound jobs retain the original wait. The strict-order kill
    # switch (zero) also closes the accelerated path.
    if row.get('projection_binding') and ambient.fresh_job(row) and ambient.fast_merge():
        return min(wait, ambient.HEAD_WAIT_SECONDS)
    return wait


def _record_sibling_pending(tx, job: dict) -> bool:
    """Every merge route preserves the immutable native recording's unit order."""
    return _native_predecessor(tx, job) is not None


def _starved(job: dict, now: float) -> bool:
    """Admitted 30+ min ago and waiting 30+ min for a lease: it will not finish within the head wait."""
    state = job.get('state')
    field = _STARVED_CLOCKS.get(state) if isinstance(state, str) else None
    if field is None:
        return False
    for value in (job.get('enqueued_at'), job.get(field)):
        if not isinstance(value, (int, float)) or isinstance(value, bool) or now - value < MERGE_STALE_HEAD_SECONDS:
            return False
    return True


def _only_starved_ahead(tx, key: str, row: dict, now: float) -> bool:
    """Every pending row captured before ``row`` is starved. A full page refuses."""
    position = (row['capture_at'], row['segment_id'])
    for job in tx.pending_page(key, STALE_HEAD_PAGE_ROWS + 1):
        if (job['capture_at'], job['segment_id']) >= position:
            return True
        if not _starved(job, now):
            return False
    return False


def _native_predecessor(tx, job: dict, *, force_order: bool = False) -> dict | None:
    """First unsettled sibling in binding order. None clears the gate, {} fails closed."""
    if not force_order and not record_fresh_merge_enabled() and not ambient.fresh_job(job):
        return None
    binding = job.get('projection_binding') or {}
    if binding.get('native_record') is not True:
        return None
    siblings = binding.get('segment_ids') or ()
    if not isinstance(siblings, (list, tuple)) or job['segment_id'] not in siblings:
        return {}
    for sibling in siblings:
        if sibling == job['segment_id']:
            return None
        previous = tx.get('jobs', sibling)
        if previous.get('state') != 'committed' and not _passed_by_siblings(previous):
            return previous if previous.get('segment_id') == sibling else {}
    return {}


def _reserved_recording(job: dict) -> bool:
    """All that an account moved to the Go engine still commits here."""
    binding = job.get('projection_binding') or {}
    return (
        binding.get('native_record') is True
        and binding.get('record_origin') is True
        and job.get('record_lane_owner') in ('batch_live_v1', 'batch_sync_v1')
        and binding.get('target_conversation_id') == job.get('conversation_id')
    )


def _eligible_predecessor(previous: dict, fresh: dict, owner_id: str, key: str) -> bool:
    # A fresh unit can pull only its own ready dependency, never unrelated backlog.
    result = previous.get('result')
    return (
        fresh.get('fresh_capture') is True
        and previous.get('fresh_capture') is False
        and previous.get('merge_pending') is True
        and previous.get('state') == 'result_ready'
        and not previous.get('shadow')
        and not previous.get('source_alias_fallback')
        and not _backlog_held(previous)
        and previous.get('owner_key') == fresh.get('owner_key') == key
        and previous.get('owner_id') == fresh.get('owner_id') == owner_id
        and previous.get('projection_binding') == fresh.get('projection_binding')
        and previous.get('conversation_id') == fresh.get('conversation_id')
        and previous.get('record_lane_owner') == fresh.get('record_lane_owner')
        and previous.get('privacy_generation') == fresh.get('privacy_generation')
        and isinstance(result, dict)
        and result.get('segment_id') == previous['segment_id']
        and bool(result.get('result_uri'))
    )


class OrderedMerge:
    def __init__(
        self,
        store: Store,
        *,
        metrics: QueueMetrics | None = None,
        commit_source: str = 'ordered_merge',
        head_wait_seconds: float | None = None,
        catch_up_depth: int | None = None,
        release_facts: Any = None,
    ):
        self.store = store
        # What the backlog gate checks about an account and a piece before it releases one.
        self.release_facts = release_facts if release_facts is not None else backlog_release_checks.LiveFacts()
        self.metrics = metrics
        self.commit_source = commit_source
        # None reads BATCH_PIPELINE_MERGE_HEAD_WAIT_SECONDS on every commit.
        self.head_wait_seconds = head_wait_seconds
        # None reads BATCH_PIPELINE_MERGE_CATCH_UP_DEPTH on every commit.
        self.catch_up_depth = catch_up_depth
        self._head_wait_retry_at = 0.0
        self._fresh_first_retry_at = 0.0
        self._fresh_tx_retry_at = 0.0
        # Backoff for a backlog-hold probe alone: it must not switch the depth hold off.
        self._backlog_probe_retry_at = 0.0
        # Owners whose last commit attempt found them at the projection depth
        # cap with rows pending. Maintenance re-offers them by owner: a held
        # backlog can fill the global result_ready page and hide them.
        self.held_owners: set[str] = set()
        self._marked_after: str | None = None
        # Owners whose last promotion stopped at a bound: LRU-capped, entries expire.
        self._stale_owners: OrderedDict[str, float] = OrderedDict()
        self._stale_lock = threading.Lock()
        # Owners (head-wait timer, rule commit_wake) whose last commit attempt was refused only because a
        # ready row had not yet waited out the head wait, and the instant that wait ends.
        self._wait_due: OrderedDict[str, float] = OrderedDict()
        self._wait_lock = threading.Lock()

    def _head_wait(self) -> float:
        if time.monotonic() < self._head_wait_retry_at:
            return 0.0
        return self.head_wait_seconds if self.head_wait_seconds is not None else merge_head_wait_seconds()

    def _note_wait(self, owner_id: str, due_at: float | None, *, accelerated: bool = False) -> None:
        """Remember (or forget) when the owner's longest-waiting ready row has waited out the head wait."""
        timed = due_at is not None and (accelerated or merge_wait.timer_on(owner_id))
        kept = due_at if timed else None
        with self._wait_lock:
            self._wait_due.pop(owner_id, None)
            if kept is None:
                return
            self._wait_due[owner_id] = kept
            while len(self._wait_due) > WAIT_DUE_TRACKED:
                self._wait_due.popitem(last=False)

    def wait_due(self, owner_id: str) -> float | None:
        """Epoch seconds at which the owner's refused commit is worth trying again, taken once.

        Set only when the last ``commit_next`` for the owner committed nothing because a ready row
        was still inside the head wait, and either accelerated or admitted by commit_wake."""
        with self._wait_lock:
            return self._wait_due.pop(owner_id, None)

    def _probe_gone_ahead(self, key: str, now: float, wait: float) -> dict | None:
        """Read the owner's earliest pending rows once, outside the commit transaction (``_gone_ahead``).

        A failed read is not an error of the commit it would have sped up: the wait simply runs."""
        try:
            page = self.store.run(lambda tx: tx.pending_page(key, GONE_HEAD_PAGE_ROWS + 1))
        except Exception as error:
            logger.warning(
                'event=batch_merge outcome=gone_head_probe_retry source=%s exception_type=%s count=1',
                self.commit_source,
                type(error).__name__,
            )
            return None
        return _gone_ahead(page, now, wait)

    def _catch_up_depth(self) -> int:
        if time.monotonic() < self._fresh_first_retry_at:
            return 0
        return self.catch_up_depth if self.catch_up_depth is not None else merge_catch_up_depth()

    def release_hold(self, key: str, *, force: bool = False) -> None:
        """Clear an owner's durable hold marker once it is below the depth cap (or has nothing pending)."""
        depth = self._catch_up_depth()

        def clear(tx):
            mark = tx.get('merge_holds', key)
            if mark.get('held') and (force or not depth or _awaiting_projection(tx, tx.get('owners', key)) < depth):
                tx.put('merge_holds', key, {**mark, 'held': False})

        self.store.run(clear)

    def marked_page(self, limit: int = 50) -> list[tuple[str, str | None]]:
        """The next page of durable hold markers; the cursor rotates so every
        marked owner is reached however many stay held."""
        page = self.store.held_merge_owners(limit, after=self._marked_after)
        self._marked_after = page[-1][0] if len(page) >= limit else None
        return page

    def reoffer_marked(self, drain, limit: int = 50) -> None:
        """Leader maintenance: re-offer owners holding durable markers, which an
        in-memory set loses on restart and the global ready page can hide."""
        for key, owner_id in self.marked_page(limit):
            try:
                if owner_id:
                    drain(owner_id)
                self.release_hold(key, force=not owner_id)
            except Exception as error:
                # One fenced or failing owner must not starve the rest of the page.
                logger.warning(
                    'event=batch_merge action=held_reoffer outcome=retry source=%s exception_type=%s count=1',
                    self.commit_source,
                    type(error).__name__,
                )

    def _head_wait_unavailable(self) -> None:
        self._head_wait_retry_at = time.monotonic() + HEAD_WAIT_UNAVAILABLE_RETRY_SECONDS
        logger.warning('event=batch_merge outcome=head_wait_unavailable source=%s count=1', self.commit_source)
        record_fallback(
            component='firestore_read',
            from_mode='head_wait',
            to_mode='strict_order',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return None

    def release_set(self, segment_id: str) -> list[str]:
        """The recovered unit first, then its content's other units (bounded).

        A recovery wake passes this to ``commit_next(release=...)``. Only rows
        still pending and ready are ever committed from it."""
        job = self.store.run(lambda tx: tx.get('jobs', segment_id))
        siblings = (job.get('projection_binding') or {}).get('segment_ids') or []
        return [segment_id, *[sid for sid in siblings if sid != segment_id][:RELEASE_SIBLINGS_MAX]]

    def _next_release(self, key: str, release: list[str]) -> str | None:
        """Drop release rows that are not this owner's pending, ready rows; return the first that is."""
        while release:
            segment = release[0]
            job = self.store.run(lambda tx: tx.get('jobs', segment))
            if job.get('owner_key') == key and job.get('merge_pending') and job.get('state') == 'result_ready':
                return segment
            release.pop(0)
        return None

    def _stale_pending(self, owner_id: str) -> bool:
        with self._stale_lock:
            marked = self._stale_owners.get(owner_id)
            if marked is not None and time.monotonic() - marked > STALE_OWNER_TTL_SECONDS:
                del self._stale_owners[owner_id]
                marked = None
            return marked is not None

    def _mark_stale(self, owner_id: str, more: bool) -> None:
        with self._stale_lock:
            self._stale_owners.pop(owner_id, None)
            if more:
                self._stale_owners[owner_id] = time.monotonic()
                while len(self._stale_owners) > STALE_OWNERS_TRACKED:
                    self._stale_owners.popitem(last=False)

    def _promote_stale_heads(self, owner_id: str, stale: dict[str, dict], now: float) -> None:
        """Requeue (or allowance-park) the owner's due retry rows through recovery's transition.

        Recovery requeues due retries oldest-first, 100 per pass. Behind a large
        backlog that runs days late (prod 2026-11-18: 1.07M due retries, the oldest
        94 h overdue), so an owner's retry head held every newer recording in the
        head wait. Each row is re-verified in its own transaction, keeps its
        admission identity and drops to the service class its capture age earns.
        Protected-share eligibility is not consulted: like recovery's ordinary
        oldest-due page this is a plain requeue, and lease admission rechecks it."""
        if _PROMOTIONS.empty():
            # Skip the probe read while the process budget is spent; the owner stays marked.
            self._mark_stale(owner_id, True)
            return
        key = owner_key(owner_id)
        rows = dict(stale)
        try:
            rows.update((row['segment_id'], row) for row in self.store.fresh_pending(key, FRESH_PROBE_ROWS))
        except GoogleAPICallError as error:
            logger.warning(
                'event=batch_merge outcome=stale_head_probe_retry source=%s exception_type=%s count=1',
                self.commit_source,
                type(error).__name__,
            )
        due = sorted(
            (row for row in rows.values() if _promotable(row, now)),
            key=lambda row: (row.get('capture_at', 0), row['segment_id']),
        )
        more = len(due) > STALE_HEAD_PROMOTE_ROWS
        outcomes: Counter = Counter()
        for row in due[:STALE_HEAD_PROMOTE_ROWS]:
            if not _PROMOTIONS.take():
                more = True
                break
            segment_id = row['segment_id']

            def promote(tx, segment_id=segment_id):
                job = tx.get('jobs', segment_id)
                if not job or job.get('owner_key') != key or not job.get('merge_pending') or not _promotable(job, now):
                    return None
                job['stale_head_promotions'] = job.get('stale_head_promotions', 0) + 1
                if (job.get('compute_decision') or {}).get('outcome') == 'held':
                    return 'allowance_parked' if allowance_hold.park(tx, job, now) else None
                return requeue_due_retry(tx, job, now, priority=_aged_priority(job, now))

            try:
                outcome = self.store.run(promote)
            except BatchPrivacyBlocked:
                # Recovery's disposition for the same refusal: privacy cleanup owns the row.
                try:
                    if not self.store.quarantine_fenced(segment_id, now):
                        continue
                    outcome = 'privacy_fenced'
                except Exception as error:
                    logger.warning(
                        'event=batch_merge outcome=stale_head_fence_retry source=%s exception_type=%s count=1',
                        self.commit_source,
                        type(error).__name__,
                    )
                    continue
            except Exception as error:
                # Recovery still owns the row; this only leaves it waiting there.
                logger.warning(
                    'event=batch_merge outcome=stale_head_promote_retry source=%s exception_type=%s count=1',
                    self.commit_source,
                    type(error).__name__,
                )
                continue
            if outcome:
                outcomes[outcome] += 1
                if self.metrics and outcome != 'privacy_fenced':
                    try:
                        self.metrics.record(outcome)
                    except Exception:
                        pass
        self._mark_stale(owner_id, more)
        for outcome, count in outcomes.items():
            logger.info(
                'event=batch_merge outcome=stale_head_promoted action=%s source=%s count=%d',
                outcome,
                self.commit_source,
                count,
            )

    def commit_next(
        self,
        owner_id: str,
        now: float,
        *,
        release: list[str] | None = None,
        waiting: dict | None = None,
        held_lane: float | None = None,
    ) -> dict | None:
        """Commit the owner's next result-log row, or return None.

        ``release`` (a recovery wake's ``release_set``, consumed in place):
        when strict order, fresh-first and the head wait commit nothing, the
        first still-pending ready row in it commits at once. Recovered units
        already waited out quarantine and recovery, so the set skips the head
        wait; only the recovered unit also passes the catch-up depth hold. The
        body, late marking and chain are the same as every other commit.

        A due ``retry`` row read at the owner's head is promoted before the
        head wait, so it runs (or parks) now instead of blocking newer rows.

        Gone-head skip (rule commit_wake): a ready row skips the head wait when every earlier pending
        row is gone (``_gone``); the skipped rows append later as late_capture, as after the wait.

        Head-wait timer (rule commit_wake): a call that commits nothing only because a ready row is still inside
        the head wait leaves the instant that wait ends for ``wait_due``. ``waiting`` is this
        method's own argument for that: callers leave it out.

        Held-speech lane: when all of that commits nothing, a listed account may release one piece through the
        backlog gate. The account opens it, whatever its front piece looks like. ``held_lane`` (when the call
        began) is this method's own argument too."""
        if waiting is None:
            waiting, began, fenced = {}, time.monotonic(), None
            # By class, not through the instance: a caller's wrapper around this method has no ``waiting``.
            try:
                entry = OrderedMerge.commit_next(self, owner_id, now, release=release, waiting=waiting)
            except BatchPrivacyBlocked as error:
                entry, fenced = None, error
            if entry is None and kill_switch('BATCH_PIPELINE_BACKLOG_RELEASE_METER_ENABLED', log=False):
                refusal = backlog_release.hint(self.store, owner_key(owner_id), now)
                if refusal is None:
                    entry = OrderedMerge.commit_next(self, owner_id, now, waiting=waiting, held_lane=began)
                elif waiting.get('held_backlog'):
                    backlog_release.REFUSED.labels(refusal).inc()
            if entry is None and fenced is not None:
                raise fenced
            self._note_wait(
                owner_id,
                None if entry is not None else waiting.get('due_at'),
                accelerated=bool(waiting.get('accelerated')),
            )
            return entry
        key = owner_key(owner_id)
        wait = self._head_wait()
        rule: dict = {}

        def gone_rule() -> bool:
            # Read once, and only by an attempt that found something to wait behind.
            if 'gone' not in rule:
                rule['gone'] = wait > 0 and merge_wait.skip_on(owner_id)
            return rule['gone']

        def wait_until(since: float, delay: float = wait) -> None:
            if delay < wait:
                waiting['accelerated'] = True
            waiting['due_at'] = min(waiting.get('due_at', math.inf), since + delay)

        depth = self._catch_up_depth()
        # False while the fresh query is backing off: then nothing probes, and a held
        # backlog stays held instead of falling back to the plain order.
        fresh_query = time.monotonic() >= max(self._fresh_first_retry_at, self._backlog_probe_retry_at)
        blocked: dict = {}
        bypass: dict = {}
        skipped_wait: dict = {}
        fresh_first: dict = {}
        released: dict = {}
        held: dict = {}
        aged_gpu: dict = {}
        head: dict = {}
        # Retry rows read at the owner's strict or fresh head (see _promote_stale_heads).
        stale: dict[str, dict] = {}
        gate = {'determined': True, 'fresh_check_clear': False, 'gone_first': False}
        backlog: dict = {}
        progress: dict = {}  # Of the account's release, as this transaction read it.
        metered = kill_switch('BATCH_PIPELINE_BACKLOG_RELEASE_METER_ENABLED', log=False)

        def gated(row: dict) -> bool:
            return _backlog_held(row) or backlog_release_checks.queued_behind(progress, row)

        def later_gpu(parts: bool = False) -> list[dict]:
            """The first ready GPU row that is not itself held; with ``parts``, the first one of a few recordings."""
            rows: dict = {}
            for row in _held_gpu_rows(self.store.ready_pending, key):
                if _ready_gpu(row) and not gated(row):
                    binding = row.get('projection_binding') or {}
                    own = binding.get('native_record') is True and binding.get('target_conversation_id')
                    rows.setdefault(own or row['segment_id'], row)
                    if not parts or not own or len(rows) >= HELD_GPU_RECORDINGS:
                        break
            return list(rows.values())

        def commit(
            tx,
            waiter: dict | None = None,
            fresh: dict | None = None,
            skipped: dict | None = None,
            exact: str | None = None,
            tx_fresh: bool = False,
            skip_wait: bool = False,
            allow_aged_gpu: bool = False,
            skip_gone: dict | None = None,
            require_queued_gpu_head: bool = False,
            gpu_behind_held: tuple[str, float] | None = None,
            past_held_head: bool = False,
            deleted_head: str | None = None,
        ):
            blocked.clear()  # Firestore may retry this callback.
            bypass.clear()
            skipped_wait.clear()
            fresh_first.clear()
            released.clear()
            held.clear()
            aged_gpu.clear()
            head.clear()
            gate['determined'] = True  # Reset on every transaction retry.
            gate['fresh_check_clear'] = False
            gate['gone_first'] = False
            owner = tx.get('owners', key)
            progress.clear()
            progress[backlog_release_checks.FIELD] = owner.get(backlog_release_checks.FIELD)
            pin = read_pin(owner)
            records_only = pin.engine in ('go', 'to_python') and pin.permits_reserved_recording(owner)
            gate['engine_fenced'] = not pin.merges_python and not records_only
            if gate['engine_fenced']:
                return None
            # Terminal quarantine atomically removes merge_pending; it never
            # enters this success log or the projection predecessor chain.
            candidate = next_live_result(tx, owner_id, key, deleted_head) if deleted_head else tx.first_pending(key)
            if candidate and candidate.get('shadow'):
                return None
            if require_queued_gpu_head and (not candidate or not _queued_gpu_head(candidate, now)):
                return None
            if candidate and candidate['state'] == 'retry':
                stale[candidate['segment_id']] = candidate
            if candidate and candidate.get('source_alias_fallback') and candidate.get('state') == 'result_ready':
                if records_only:
                    gate['engine_fenced'] = True
                    return None
                from database.batch_pipeline_source_fallback import merge_ready

                return merge_ready(tx, candidate, now)
            if deleted_head and candidate and (_catch_up(candidate) or gated(candidate)):
                # The usual foreground query can select the deleted head again.
                if not fresh_query:
                    return None
                resolved, fresh = foreground_after(tx, owner_id, key, candidate)
                if not resolved or (fresh and not depth and not gated(candidate)):
                    return None
            over_cap = bool(depth and candidate and _awaiting_projection(tx, owner) >= depth)
            if require_queued_gpu_head and not over_cap:
                return None
            if candidate:
                head['catch_up'] = _catch_up(candidate)
                head['backlog'] = gated(candidate)
                head['queued'] = backlog_release_checks.queued_behind(progress, candidate)
            # When the ordinary GPU backlog head is already ready, the
            # depth hold alone would let it take the next log position.
            # Give a ready foreground head the same transactional selection
            # as a held head. Never open or debit the provider gate here.
            if (
                candidate
                and candidate.get('projection_binding')
                and candidate['state'] == 'result_ready'
                and _catch_up(candidate)
                and not _backlog_held(candidate)
                and wait > 0
                and depth > 0
                and ambient.late(candidate)
                and ambient.fast_merge()
                and not (tx_fresh or waiter or exact or gpu_behind_held or fresh or deleted_head)
                and fresh_query
                and time.monotonic() >= self._fresh_tx_retry_at
                and kill_switch('BATCH_PIPELINE_MERGE_TX_FRESH_GATE_ENABLED', log=False)
            ):
                try:
                    foreground = tx.fresh_first_pending(key)
                except FailedPrecondition:
                    self._fresh_tx_retry_at = time.monotonic() + HEAD_WAIT_UNAVAILABLE_RETRY_SECONDS
                    record_fallback(
                        component='firestore_read',
                        from_mode='fresh_tx_gate',
                        to_mode='capture_order',
                        reason='unavailable',
                        outcome='degraded',
                        log=logger,
                    )
                    foreground = None
                if (
                    foreground
                    and foreground['state'] == 'result_ready'
                    and ambient.fresh_job(foreground)
                    and _native_predecessor(tx, foreground, force_order=True) is None
                ):
                    fresh = foreground
            if tx_fresh:
                if not candidate or not (
                    _catch_up(candidate) or gated(candidate) or candidate['state'] != 'result_ready'
                ):
                    return None
                try:
                    first = tx.fresh_first_pending(key)
                    fresh = tx.fresh_first_ready_pending(key)
                    gate['fresh_check_clear'] = fresh is None
                except Aborted:
                    # Contention belongs to the transaction's own retry (or to the caller when
                    # retries are off), never to the gate's read fallback.
                    raise
                except GoogleAPICallError as error:
                    # Only query errors get probe-style handling; commit writes still raise.
                    raise _FreshGateReadError(error) from error
                if first is not None and first['state'] == 'retry':
                    stale[first['segment_id']] = first
                if fresh is None and not (metered and gated(candidate)):
                    return None
                if fresh is not None and (
                    first is None
                    or first['segment_id'] != fresh['segment_id']
                    or not (_catch_up(candidate) or gated(candidate))
                ):
                    since = _ready_since(fresh)
                    if since is None:
                        # The probe can measure a later ready row's wait and pick this row.
                        gate['determined'] = False
                        return None
                    delay = _ambient_wait(fresh, wait)
                    if delay <= 0 or now - since < delay:
                        # No committable fresh row; a held backlog head may use its own lane.
                        if not (metered and gated(candidate)):
                            if wait > 0:
                                wait_until(since, delay)
                                if first is not None and _gone(first, now, wait):
                                    # Gone-head skip: decided after this transaction, where the rule
                                    # is read with no transaction open.
                                    gate['gone_first'] = True
                            return None
                        fresh = None
                    else:
                        skipped = {
                            'segment_ids': [],
                            'state': first.get('state') if first else None,
                            'waited': now - since,
                        }
            if gpu_behind_held is not None:
                segment_id, waited = gpu_behind_held
                held_head = past_held_head and bool(candidate) and gated(candidate)
                if not candidate or (_gone(candidate, now, wait) != 'dead' and not held_head):
                    return None
                # The outside ready page only nominates a row. Require it to be
                # in the bounded pending prefix so a concurrent insert/redrive
                # ahead of it is checked in this same transaction.
                for row in _held_gpu_rows(tx.pending_page, key):
                    if row['segment_id'] == segment_id:
                        if not _ready_gpu(row):
                            return None
                        break
                    if _gone(row, now, wait) == 'dead' or gated(row):
                        continue
                    earlier = _native_predecessor(tx, row, force_order=True) if head.get('queued') else None
                    if not (earlier and gated(earlier)):  # Else a part whose earlier part may stay held for good.
                        return None
                else:
                    return None
                bypass.update(head_state=candidate['state'], waited=waited)
                if held_head:
                    bypass['held_head'] = True
                candidate = row
            elif exact is not None:
                # Recovered release: the wake's row must still be this owner's
                # pending, ready row. It appends at the tail like any commit;
                # anything it passes appends later, as late_capture if behind.
                current = tx.get('jobs', exact)
                if current.get('shadow'):
                    return None
                if not (
                    current.get('owner_key') == key
                    and current.get('merge_pending')
                    and current.get('state') == 'result_ready'
                ):
                    return None
                if candidate and candidate.get('segment_id') != exact:
                    released['head_state'] = candidate['state']
                else:
                    released['head_state'] = 'held' if over_cap else 'ready'
                # Only the recovered unit itself (it already waited out
                # quarantine and recovery) passes the catch-up depth hold;
                # its content siblings keep it, so a wake cannot pile up to
                # 33 rows past the cap ahead of a later fresh row.
                released['recovered'] = current.get('recovery_state') == 'recovered'
                candidate = current
            elif (
                over_cap
                and waiter is None
                and fresh is None
                # A held backlog head, ready or not, is not a depth hold: no marker, no re-offer.
                and candidate is not None
                and not gated(candidate)
            ):
                # At the depth cap with rows pending, whatever the head's state:
                # maintenance re-offers this owner, and the durable marker
                # (owner key only) survives a restart.
                held['over_cap'] = True
                if not tx.get('merge_holds', key).get('held'):
                    tx.put('merge_holds', key, {'held': True, 'held_at': now})
            if fresh is not None:
                # Fresh-first (David's fresh bar, 2026-10-20): the selected fresh
                # row must still be pending and ready behind a catch-up head;
                # it commits ahead of that backlog, which appends later as
                # late_capture through the unchanged body below.
                current = tx.get('jobs', fresh['segment_id'])
                if not (
                    candidate
                    and (
                        _catch_up(candidate)
                        or gated(candidate)
                        or _record_sibling_pending(tx, candidate)
                        or (tx_fresh and candidate['state'] != 'result_ready')
                    )
                    and current.get('merge_pending')
                    and current.get('state') == 'result_ready'
                    and (
                        current.get('fresh_capture') is True
                        or (_record_sibling_pending(tx, candidate) and not over_cap and not gated(current))
                    )
                ):
                    return None
                if skipped is not None:
                    # Every skipped earlier fresh row must still be unready;
                    # otherwise the next drain commits them in capture order.
                    for earlier in skipped['segment_ids']:
                        row = tx.get('jobs', earlier)
                        if row.get('merge_pending') and row.get('state') == 'result_ready':
                            return None
                        if skipped.get('gone') and row.get('merge_pending') and _gone(row, now, wait) is None:
                            return None  # It may arrive within the wait after all: keep the wait.
                    if skipped.get('gone'):
                        skipped_wait.update(head_state=skipped['state'], waited=skipped['waited'], gone=skipped['gone'])
                    else:
                        bypass.update(head_state=skipped['state'], waited=skipped['waited'])
                fresh_first.update(head_state=candidate['state'])
                candidate = current
            elif candidate and candidate['state'] != 'result_ready':
                if waiter is None:
                    blocked.update(
                        head_state=candidate['state'],
                        catch_up=_catch_up(candidate),
                        starved=_starved(candidate, now),
                        queued_gpu=_queued_gpu_head(candidate, now),
                        gone=_gone(candidate, now, wait) if wait > 0 else None,
                    )
                    return None
                # Bounded head wait (David, 2026-10-20): the probed waiter must
                # still be pending and ready; then release the owner's ready
                # rows in capture order. The bypassed head later appends as
                # late_capture through the unchanged body below.
                current = tx.get('jobs', waiter['segment_id'])
                since = _ready_since(waiter)
                if since is None or not (
                    current.get('merge_pending')
                    and current.get('state') == 'result_ready'
                    and _ready_since(current) == since
                ):
                    return None
                (skipped_wait if skip_wait else bypass).update(head_state=candidate['state'], waited=now - since)
                head_segment = candidate['segment_id']
                try:
                    candidate = tx.first_ready_pending(key)
                except FailedPrecondition as error:
                    raise HeadWaitUnavailable from error
                if not skip_wait and now - since < wait:
                    # A short wait belongs to this ready result only. A
                    # different head may have settled since discovery.
                    if not candidate or now - since < max(_ambient_wait(current, wait), _ambient_wait(candidate, wait)):
                        return None
                if skip_wait and skip_gone is not None:
                    # The rows ahead were read outside this transaction (no lock on the owner's
                    # other pending rows). Here: the same earliest ready row, the head this
                    # transaction read is one of them, and each is still pending and still gone.
                    if not (
                        candidate
                        and candidate['segment_id'] == skip_gone['candidate']
                        and head_segment in skip_gone['ahead']
                    ):
                        return None
                    for earlier in skip_gone['ahead']:
                        row = tx.get('jobs', earlier)
                        if row.get('merge_pending') and _gone(row, now, wait) is None:
                            return None  # It may arrive within the wait after all: keep the wait.
                    skipped_wait['gone'] = skip_gone['reason']
                elif skip_wait and not (
                    # A native recording unit whose earlier units are settled,
                    # behind nothing but starved rows; anything else keeps the wait.
                    candidate
                    and (candidate.get('projection_binding') or {}).get('native_record') is True
                    and _native_predecessor(tx, candidate, force_order=True) is None
                    and _only_starved_ahead(tx, key, candidate, now)
                ):
                    return None
            if not candidate or candidate['state'] != 'result_ready':
                return None
            # Check the final selection, including fresh-first and recovery
            # bypasses. The Go session log never appends to this Python log.
            if records_only and not _reserved_recording(candidate):
                gate['engine_fenced'] = True
                return None
            head['visited_ready'] = result_queue(candidate)
            # Preserve native sibling order even with the fresh-merge rollout off.
            previous = _native_predecessor(
                tx, candidate, force_order=require_queued_gpu_head or past_held_head or bool(deleted_head)
            )
            if previous and fresh_first and not over_cap and _eligible_predecessor(previous, candidate, owner_id, key):
                candidate = previous
                head['visited_ready'] = result_queue(candidate)
            elif previous is not None:
                blocked.update(
                    head_state='record_sibling',
                    sibling=True,
                    segment_id=candidate['segment_id'],
                    cursor=owner.get('record_sibling_cursor'),
                )
                return None
            if not fresh_first and gated(candidate):
                # Not a depth hold: no marker, no re-offer. The fresh probe below still runs.
                # A recovered unit is held too: recovery does not make an old capture fresh.
                held['backlog'] = True
                return None
            aged_gpu_release = False
            if over_cap and not fresh_first and not released.get('recovered') and _catch_up(candidate):
                # Keep the owner's unprojected log short so a fresh row lands
                # near the projection head.
                route = (candidate.get('stt_route') or {}).get('stt_route')
                if route in (None, 'parakeet'):
                    since = _ready_since(candidate)
                    age_source = 'ready_at' if since is not None else 'enqueued_at'
                    if since is None:
                        since = candidate.get('enqueued_at')
                    if since is not None:
                        held['gpu_age'] = max(0.0, now - since)
                        held['gpu_age_source'] = age_source
                        projection_watermark = owner.get('projection_watermark')
                        prior_release_watermark_present = 'aged_gpu_release_projection_watermark' in owner
                        same_projection_watermark = (
                            prior_release_watermark_present
                            and projection_watermark == owner.get('aged_gpu_release_projection_watermark')
                        )
                        # Before the count was added, a matching marker represented one release.
                        releases_at_watermark = (
                            owner.get('aged_gpu_release_count_at_projection_watermark', 1)
                            if same_projection_watermark
                            else 0
                        )
                        budget_window_started_at = owner.get('aged_gpu_release_budget_window_started_at')
                        if same_projection_watermark and budget_window_started_at is None:
                            # Existing owner records predate the refill clock. Anchor their current
                            # budget window to the last durable cooldown so they cannot stay capped.
                            budget_window_started_at = (
                                owner.get('next_aged_gpu_release_at', now) - GPU_AGED_RELEASE_INTERVAL_SECONDS
                            )
                        if not same_projection_watermark:
                            budget_window_started_at = now
                        elif now - budget_window_started_at >= GPU_AGED_RELEASE_BUDGET_WINDOW_SECONDS:
                            releases_at_watermark = 0
                            budget_window_started_at = now
                        held['gpu_release_count'] = releases_at_watermark + 1
                        held['gpu_release_budget_window_started_at'] = budget_window_started_at
                        held['gpu_release_eligible'] = (
                            held['gpu_age'] >= GPU_DEPTH_HOLD_AGE_SECONDS
                            and kill_switch(GPU_AGED_RELEASE_SWITCH, log=False)
                            and now >= owner.get('next_aged_gpu_release_at', 0)
                            and releases_at_watermark < GPU_AGED_RELEASES_PER_PROJECTION_WATERMARK_MAX
                        )
                        aged_gpu_release = allow_aged_gpu and held['gpu_release_eligible']
                if not aged_gpu_release:
                    held['catch_up'] = True
                    return None
            return append(tx, owner, candidate, aged_gpu_release)

        def append(tx, owner: dict, candidate: dict, aged_gpu_release: bool = False) -> dict | None:
            job = tx.get('jobs', candidate['segment_id'])
            markers = merge_markers(job)
            if markers is None:
                return None
            existing = tx.get('results', job['segment_id'])
            if existing:
                raise RuntimeError('result log exists for pending job; reconciliation required')
            watermark = owner.get('watermark')
            position = {'capture_at': job['capture_at'], 'segment_id': job['segment_id']}
            late = bool(
                watermark
                and (position['capture_at'], position['segment_id'])
                <= (watermark['capture_at'], watermark['segment_id'])
            )
            tail = owner.get('log_tail', watermark['segment_id'] if watermark else None)
            entry = {
                **position,
                'protocol_version': job['protocol_version'],
                'owner_key': key,
                'owner_id': job['owner_id'],
                'conversation_id': job.get('conversation_id'),
                'privacy_generation': job.get('privacy_generation'),
                'previous_segment_id': tail,
                'late_capture': late,
                'log_sequence': owner.get('log_sequence', 0) + 1,
                'result': job['result'],
                'committed_at': now,
                'projection_state': 'pending',
                'fresh_capture': job.get('fresh_capture') is True,
            }
            entry.update(markers)
            entry.update(arm_projection(entry, now))
            if job.get('recovery_state') == 'recovered' or (job.get('stt_route') or {}).get('stt_route') == 'provider':
                entry['recovery_version'] = 1
            if bypass:
                entry['head_wait_bypass'] = True
            if skipped_wait.get('gone'):
                entry['gone_head_skip'] = True
            if fresh_first:
                entry['fresh_first'] = True
            if released:
                entry['recovered_release'] = True
            if (open_gate := backlog.get('gate')) is not None:
                backlog['refusal'] = backlog_release.spend(tx, open_gate)
                if backlog['refusal']:
                    return None
                entry['backlog_release'] = True  # Whatever its age or clock: a released piece is transcript-only.
            if aged_gpu_release:
                entry['aged_gpu_release'] = True
            tx.put('results', job['segment_id'], entry)
            job.update(state='committed', merge_pending=False)
            tx.put('jobs', job['segment_id'], job)
            if aged_gpu_release:
                owner['next_aged_gpu_release_at'] = now + GPU_AGED_RELEASE_INTERVAL_SECONDS
                owner['aged_gpu_release_projection_watermark'] = owner.get('projection_watermark')
                owner['aged_gpu_release_count_at_projection_watermark'] = held['gpu_release_count']
                owner['aged_gpu_release_budget_window_started_at'] = held['gpu_release_budget_window_started_at']
                aged_gpu.update(age=held['gpu_age'], age_source=held['gpu_age_source'])
            owner.pop('record_sibling_cursor', None)
            owner.update(
                watermark=watermark if late else position,
                log_tail=job['segment_id'],
                log_sequence=entry['log_sequence'],
                revision=owner.get('revision', 0) + 1,
            )
            tx.put('owners', key, owner)
            return entry

        def commit_held(tx) -> dict | None:
            backlog.clear()  # Firestore may retry this callback.
            owner = tx.get('owners', key)
            pin = read_pin(owner)
            records_only = pin.engine in ('go', 'to_python') and pin.permits_reserved_recording(owner)
            if not pin.merges_python and not records_only:
                return None

            def clock() -> float:
                # Sample after the gate read on every attempt: its latency, earlier transactions
                # and retries all count toward heartbeat age and reach, using the injected clock.
                return now + (time.monotonic() - (held_lane or 0))

            def placement(row: dict) -> str | None:
                if records_only and not _reserved_recording(row):
                    return 'engine'  # The Go session log takes it, or it waits for the account to move back.
                if merge_markers(tx.get('jobs', row['segment_id'])) is None or tx.get('results', row['segment_id']):
                    return 'not_ready'  # The append below would refuse it, and the account with it.
                return None if _native_predecessor(tx, row, force_order=True) is None else 'order'

            open_gate, backlog['refusal'] = backlog_release.read(
                tx, key, owner_id, clock, self.commit_source, store=self.store
            )
            if open_gate is None:
                return None
            backlog['refusal'] = backlog_release.projection_refusal(tx, owner, depth, owner_key=key, owner_id=owner_id)
            if backlog['refusal']:
                return None
            candidate, backlog['refusal'] = backlog_release.pick(
                tx, open_gate, owner, key, owner_id, clock, self.release_facts, placement=placement, store=self.store
            )
            if candidate is None:
                if backlog['refusal'] == 'passed_over':
                    tx.put('owners', key, owner)
                return None
            backlog['gate'] = open_gate
            return append(tx, owner, candidate)

        if held_lane is not None:
            entry = None
            for _ in range(backlog_release_checks.TRANSACTIONS_PER_COMMIT):
                try:
                    entry = self.store.run(commit_held)
                except BatchPrivacyBlocked:
                    entry, backlog['refusal'] = None, 'privacy'
                if backlog.get('refusal') == free_ready.UNREAD and free_ready.unpaid.read(self.store, owner_id, now):
                    continue  # Too long a read for the transaction. The next one finds its answer.
                if entry is not None or backlog.get('refusal') != 'passed_over':
                    break
            if backlog.get('refusal'):
                backlog_release.REFUSED.labels(backlog['refusal']).inc()
            if entry is not None:
                backlog_release.COMMITTED.inc()
                backlog_release.TOKENS_GRANTED.inc()
                backlog_release.ALLOWLIST_HITS.inc()
                if backlog['gate'].free:
                    backlog_release.FREE_COMMITTED.inc()
                record_correctness('committed', source=self.commit_source)
                if self.metrics:
                    self.metrics.record('committed')
            return entry

        fenced: BatchPrivacyBlocked | None = None
        try:
            entry = self.store.run(commit)
        except BatchPrivacyBlocked as error:
            entry, fenced = None, error
        if gate.get('engine_fenced'):
            return None
        strict_blocked, strict_catch_up = dict(blocked), bool(held.get('catch_up'))
        strict_held_backlog = bool(held.get('backlog'))
        # A piece the release left held may stay for good. The account's later uploads must pass it, gate open or not.
        strict_queued = bool(head.get('queued'))
        waiting['held_backlog'] = strict_held_backlog
        strict_gpu_age = held.get('gpu_age')
        strict_gpu_age_source = held.get('gpu_age_source')
        strict_gpu_eligible = held.get('gpu_release_eligible', False)
        fresh_probe_succeeded = gate['fresh_check_clear']
        # A held backlog row at or behind the head needs the fresh probe even when the depth
        # hold is switched off: a ready head is refused, and behind an unready one the head
        # wait would pick a held row and commit nothing.
        backlog_probe = fresh_query and bool(
            held.get('backlog') or (head.get('backlog') and (strict_blocked or fenced))
        )
        if fenced is None and held.get('over_cap'):
            self.held_owners.add(owner_id)
        else:
            self.held_owners.discard(owner_id)
        # Keep the existing fresh probe ahead of any deleted-head retry.
        can_probe = fenced is None or (depth and head.get('catch_up')) or backlog_probe
        if fenced and not can_probe and fenced.reason != BatchPrivacyReason.CONVERSATION_DELETED:
            raise fenced
        depth_probe = bool(depth and (strict_catch_up or strict_blocked.get('catch_up') or fenced))
        gone_only = False
        sibling_probe = bool(strict_blocked.get('sibling') and fresh_query)
        probe = entry is None and can_probe and (backlog_probe or depth_probe or sibling_probe)
        if (
            probe
            and not sibling_probe
            and kill_switch('BATCH_PIPELINE_MERGE_TX_FRESH_GATE_ENABLED', log=False)
            and time.monotonic() >= self._fresh_tx_retry_at
        ):
            try:
                entry = self.store.run(lambda tx: commit(tx, tx_fresh=True))
                # The strict transaction ran before this fresh-work transaction, so
                # carry its conclusive empty result into both aged-release paths.
                fresh_probe_succeeded = gate['fresh_check_clear']
                probe = not gate['determined']
                if not probe and entry is None and gate['gone_first'] and gone_rule():
                    # Gone-head skip: the gate refused only for the wait and the first fresh row is
                    # gone. The probe reads every earlier fresh row and may take the skip, and
                    # nothing else: the gate has already refused the wait-based pick.
                    probe = gone_only = True
            except _FreshGateReadError as failure:
                if isinstance(failure.error, FailedPrecondition):
                    self._fresh_tx_retry_at = time.monotonic() + HEAD_WAIT_UNAVAILABLE_RETRY_SECONDS
                    logger.warning(
                        'event=batch_merge outcome=fresh_tx_gate_unavailable source=%s count=1', self.commit_source
                    )
                    record_fallback(
                        component='firestore_read',
                        from_mode='fresh_tx_gate',
                        to_mode='fresh_first',
                        reason='unavailable',
                        outcome='degraded',
                        log=logger,
                    )
                else:
                    logger.warning(
                        'event=batch_merge outcome=fresh_tx_gate_retry source=%s exception_type=%s count=1',
                        self.commit_source,
                        type(failure.error).__name__,
                    )
                    probe = False
            except BatchPrivacyBlocked:
                probe = False
                fresh_first.clear()
                bypass.clear()
        if (
            entry is None
            and can_probe
            and (any(_promotable(row, now) for row in stale.values()) or self._stale_pending(owner_id))
            and kill_switch(STALE_HEAD_SWITCH, log=False)
        ):
            self._promote_stale_heads(owner_id, stale, now)
        if probe:
            # A catch-up row heads the owner. Probe for a ready fresh row
            # outside the strict transaction (no transactional query lock);
            # only a ready one opens a second, re-verifying transaction.
            probe_completed = False
            try:
                if sibling_probe:
                    # Existing ready-head query/index, widened only for a blocked group.
                    cursor = strict_blocked.get('cursor') or {}
                    after = (
                        (cursor['capture_at'], cursor['segment_id'])
                        if (cursor.get('head') == strict_blocked['segment_id'])
                        else None
                    )
                    page = self.store.ready_pending(key, RECORD_SIBLING_PROBE_ROWS, after=after)

                    def independent(tx):
                        over_depth = bool(depth and _awaiting_projection(tx, tx.get('owners', key)) >= depth)
                        return [
                            row
                            for row in page
                            if not _record_sibling_pending(tx, row)
                            and not gated(row)
                            and (row.get('fresh_capture') is True or not over_depth)
                        ]

                    pending = self.store.run(independent)
                    pending.sort(
                        key=lambda row: (row.get('fresh_capture') is not True, row['capture_at'], row['segment_id'])
                    )
                    if not pending:
                        # Persist progress only for a full blocked page. The hint
                        # never authorizes a commit and clears on commit or exhaustion.
                        def remember(tx):
                            tx.check_privacy(owner_id)
                            current = tx.get('owners', key)
                            if len(page) >= RECORD_SIBLING_PROBE_ROWS:
                                current['record_sibling_cursor'] = {
                                    'head': strict_blocked['segment_id'],
                                    'capture_at': page[-1]['capture_at'],
                                    'segment_id': page[-1]['segment_id'],
                                }
                            else:
                                current.pop('record_sibling_cursor', None)
                            tx.put('owners', key, current)

                        self.store.run(remember)
                else:
                    pending = self.store.fresh_pending(key, FRESH_PROBE_ROWS)
                probe_completed = True
            except FailedPrecondition:
                # Without the fresh query a catch-up hold would also hold fresh
                # rows: take the plain order now and retry the query later. A probe made only
                # for a backlog hold backs off on its own clock: the depth hold stays on for
                # every owner, and the held backlog stays held.
                retry_at = time.monotonic() + HEAD_WAIT_UNAVAILABLE_RETRY_SECONDS
                if depth_probe:
                    self._fresh_first_retry_at = retry_at
                else:
                    self._backlog_probe_retry_at = retry_at
                logger.warning(
                    'event=batch_merge outcome=fresh_first_unavailable source=%s count=1', self.commit_source
                )
                record_fallback(
                    component='firestore_read',
                    from_mode='fresh_first',
                    to_mode='ordered_merge',
                    reason='unavailable',
                    outcome='degraded',
                    log=logger,
                )
                self.held_owners.discard(owner_id)
                return OrderedMerge.commit_next(self, owner_id, now, release=release, waiting=waiting)
            except GoogleAPICallError as error:
                # A transient probe read keeps the strict result; the next drain probes again.
                logger.warning(
                    'event=batch_merge outcome=fresh_first_probe_retry source=%s exception_type=%s count=1',
                    self.commit_source,
                    type(error).__name__,
                )
                pending = []
            fresh, skipped = (None, None) if gone_only else _fresh_pick(pending, now, wait)
            if fresh is None and gone_rule():
                fresh, skipped = _fresh_pick(pending, now, wait, skip_gone=True, timed=not gone_only)
            if fresh is None and wait > 0 and not gone_only:
                waits = [
                    since
                    for row in pending
                    if row.get('state') == 'result_ready' and (since := _ready_since(row)) is not None
                ]
                if waits:
                    earliest = next(row for row in pending if row.get('state') == 'result_ready')
                    wait_until(min(waits), _ambient_wait(earliest, wait))
            fresh_probe_succeeded = (
                probe_completed
                and len(pending) < FRESH_PROBE_ROWS
                and not any(row.get('state') == 'result_ready' for row in pending)
            )
            if len(pending) >= FRESH_PROBE_ROWS and not any(row.get('state') == 'result_ready' for row in pending):
                # The probe sees one page. A full page with no ready row may hide ready rows
                # behind it; nothing commits for this owner through the pick until one clears.
                logger.warning(
                    'event=batch_merge outcome=fresh_probe_full_no_ready source=%s count=1', self.commit_source
                )
            if fresh is not None:
                try:
                    entry = self.store.run(lambda tx: commit(tx, fresh=fresh, skipped=skipped))
                except BatchPrivacyBlocked:
                    # A fence on that fresh row refuses only it; the head wait
                    # below still releases the owner's other ready rows.
                    entry = None
                    fresh_first.clear()
                    bypass.clear()
        if entry is None and fenced is not None:
            deleted = fenced.conversation_id
            if fenced.reason != BatchPrivacyReason.CONVERSATION_DELETED or not deleted:
                raise fenced
            entry = self.store.run(lambda tx: commit(tx, deleted_head=deleted))
            if entry is None:
                raise fenced
            logger.info('event=batch_merge outcome=past_deleted_head source=%s count=1', self.commit_source)
        if entry is None and release and recovered_merge_release_enabled():
            # Recovery wake: commit the recovered unit (then its content's
            # ready siblings) now instead of after the head wait or the depth
            # hold. Run 18: 46 of 54 wakes advanced no row; held recovered
            # units waited 65-86 s for the head wait plus a maintenance tick.
            segment = self._next_release(key, release)
            if segment is not None:
                try:
                    entry = self.store.run(lambda tx: commit(tx, exact=segment))
                    if entry is not None and entry['segment_id'] == segment:
                        release.pop(0)  # Committed: the next call need not re-read it.
                except BatchPrivacyBlocked:
                    # A fence refuses only this row; strict order commits nothing here.
                    release.pop(0)
                    entry = None
                    released.clear()
        if entry is None and strict_gpu_eligible and fresh_probe_succeeded:
            # Give fresh work and recovery their usual first opportunity. Recheck the
            # capture-order head and the owner's durable cooldown in the commit transaction.
            try:
                entry = self.store.run(lambda tx: commit(tx, allow_aged_gpu=True))
            except BatchPrivacyBlocked:
                return None
        if (
            entry is None
            and (
                strict_queued
                or strict_held_backlog
                and wait > 0
                and reliability_experiments.enabled(reliability_experiments.GPU_PAST_HELD_HEAD_FLAG_KEY, owner_id)
            )
            and fresh_query
            and fresh_probe_succeeded
        ):
            # Rule gpu_past_held_head: a ready head held as provider backlog lets a GPU result that
            # has waited the head wait pass it, through the same in-transaction prefix check as a
            # dead head. Fresh discovery must clear the way; depth, siblings and privacy still decide.
            # A piece an account's release left held is such a head too, with or without the rule: before the release
            # it left in plain order, and nothing waited behind it. There a recording whose own earlier part stays
            # held is stepped over as well.
            try:
                ready_gpu = later_gpu(strict_queued)
            except GoogleAPICallError as error:
                logger.warning(
                    'event=batch_merge outcome=held_gpu_probe_retry source=%s exception_type=%s count=1',
                    self.commit_source,
                    type(error).__name__,
                )
                ready_gpu = []
            for gpu in ready_gpu:
                since = _ready_since(gpu)
                if since is not None and now - since < wait:
                    wait_until(since)
                elif since is not None:
                    nominated = (gpu['segment_id'], now - since)
                    try:
                        entry = self.store.run(lambda tx: commit(tx, gpu_behind_held=nominated, past_held_head=True))
                    except BatchPrivacyBlocked:
                        self.held_owners.discard(owner_id)
                        return None
                    if held.get('catch_up'):
                        self.held_owners.add(owner_id)
                if entry is not None or not blocked.get('sibling'):
                    break
        if entry is None and strict_blocked and wait > 0:
            # The strict transaction issues no head-wait query. Probe outside
            # it so a blocked owner takes no extra transactional query lock;
            # only an expired wait opens a second, re-verifying transaction.
            # Every early return below is strict order's result: the head is not ready.
            try:
                waiter = self.store.longest_ready_pending(key)
            except FailedPrecondition:
                return self._head_wait_unavailable()
            except GoogleAPICallError as error:
                # A transient probe read must not fail a drain strict order would finish.
                logger.warning(
                    'event=batch_merge outcome=head_wait_probe_retry source=%s exception_type=%s count=1',
                    self.commit_source,
                    type(error).__name__,
                )
                return None
            if not waiter and provider_merge_membership_enabled():
                # Provider rows settled before the ready_at stamp never match that probe. The
                # owner's earliest ready row stands in; its intent carries when it settled.
                try:
                    waiter = self.store.run(lambda tx: tx.first_ready_pending(key))
                except FailedPrecondition:
                    return self._head_wait_unavailable()
                except GoogleAPICallError as error:
                    logger.warning(
                        'event=batch_merge outcome=head_wait_probe_retry source=%s exception_type=%s count=1',
                        self.commit_source,
                        type(error).__name__,
                    )
                    return None
            if not waiter or (since := _ready_since(waiter)) is None:
                return None
            waited = now - since
            delay = _ambient_wait(waiter, wait)
            skip_wait = waited < delay
            canary = bool(strict_blocked.get('starved') and merge_stale_head_skip(owner_id))
            skip_gone = None
            if skip_wait and not canary and strict_blocked.get('gone') and gone_rule():
                skip_gone = self._probe_gone_ahead(key, now, wait)
            if skip_wait:
                wait_until(since, delay)
                if not canary and skip_gone is None:
                    return None
            try:
                entry = self.store.run(
                    lambda tx: commit(
                        tx, waiter, skip_wait=skip_wait, allow_aged_gpu=fresh_probe_succeeded, skip_gone=skip_gone
                    )
                )
            except BatchPrivacyBlocked:
                # An owner-wide fence (often the reason the head is blocked)
                # also refuses the successor; strict order commits nothing here.
                self.held_owners.discard(owner_id)
                return None
            except HeadWaitUnavailable:
                return self._head_wait_unavailable()
            held_backlog = bool(held.get('backlog'))
            if entry is None and self.metrics and 'gpu_age' in held:
                self.metrics.gpu_depth_held_age.labels(*self.metrics.scope, held['gpu_age_source']).observe(
                    held['gpu_age']
                )
            if not skip_wait and held and not held_backlog:
                # The released ready row is catch-up and the owner is at depth.
                self.held_owners.add(owner_id)
            queued_gpu_bypass = (
                not skip_wait
                and strict_blocked.get('queued_gpu')
                and held.get('catch_up')
                and kill_switch(QUEUED_GPU_FRESH_BYPASS_SWITCH, log=False)
            )
            if (
                entry is None
                and not skip_wait
                and (held_backlog or queued_gpu_bypass)
                and fresh_query
                and kill_switch('BATCH_PIPELINE_MERGE_TX_FRESH_GATE_ENABLED', log=False)
                and time.monotonic() >= self._fresh_tx_retry_at
            ):
                # The head wait can select held provider stock or a catch-up result at the
                # depth cap. Re-select fresh after the same wait. For queued GPU heads, check
                # the head and depth again in case the job or projection has advanced.
                require_queued_gpu_head = not held_backlog
                try:
                    entry = self.store.run(
                        lambda tx: commit(tx, tx_fresh=True, require_queued_gpu_head=require_queued_gpu_head)
                    )
                except BatchPrivacyBlocked:
                    return None
                except _FreshGateReadError as failure:
                    if isinstance(failure.error, FailedPrecondition):
                        self._fresh_tx_retry_at = time.monotonic() + HEAD_WAIT_UNAVAILABLE_RETRY_SECONDS
                        record_fallback(
                            component='firestore_read',
                            from_mode='fresh_tx_gate',
                            to_mode='strict_order',
                            reason='unavailable',
                            outcome='degraded',
                            log=logger,
                        )
                    logger.warning(
                        'event=batch_merge outcome=blocked_fresh_gate_retry source=%s exception_type=%s count=1',
                        self.commit_source,
                        type(failure.error).__name__,
                    )
            if entry is None and held_backlog and strict_blocked.get('gone') == 'dead':
                # Provider backlog cannot use the ordinary head-wait commit.
                # Look for GPU work without opening a transaction on a miss.
                try:
                    gpu = next(iter(later_gpu()), None)
                except GoogleAPICallError as error:
                    logger.warning(
                        'event=batch_merge outcome=held_gpu_probe_retry source=%s exception_type=%s count=1',
                        self.commit_source,
                        type(error).__name__,
                    )
                    gpu = None
                if gpu is not None:
                    try:
                        entry = self.store.run(lambda tx: commit(tx, gpu_behind_held=(gpu['segment_id'], waited)))
                    except BatchPrivacyBlocked:
                        self.held_owners.discard(owner_id)
                        return None
                    if held.get('catch_up') and not skip_wait:
                        self.held_owners.add(owner_id)
            if skip_wait and entry is None:
                return None  # A refused skip keeps the ordinary wait without recording a hold.
        if entry is None and self.metrics and strict_gpu_age is not None:
            self.metrics.gpu_depth_held_age.labels(*self.metrics.scope, strict_gpu_age_source).observe(strict_gpu_age)
        if entry is None and head.get('visited_ready'):
            record_queue_rows(head['visited_ready'], 'noop')
        if entry:
            record_correctness('committed', source=self.commit_source)
            if self.metrics:
                self.metrics.record('committed')
                if aged_gpu:
                    self.metrics.gpu_aged_releases.labels(*self.metrics.scope).inc()
                    self.metrics.gpu_aged_release_age.labels(*self.metrics.scope, aged_gpu['age_source']).observe(
                        aged_gpu['age']
                    )
            if fresh_first:
                head_state = (
                    fresh_first['head_state'] if fresh_first['head_state'] in _FRESH_FIRST_HEAD_STATES else 'other'
                )
                logger.info(
                    'event=batch_merge outcome=fresh_first source=%s head_state=%s count=1',
                    self.commit_source,
                    head_state,
                )
            if released:
                head_state = released['head_state'] if released['head_state'] in _RELEASE_HEAD_STATES else 'other'
                logger.info(
                    'event=batch_merge outcome=recovered_release source=%s head_state=%s count=1',
                    self.commit_source,
                    head_state,
                )
            if bypass:
                head_state = bypass['head_state'] if bypass['head_state'] in _HEAD_STATES else 'other'
                logger.info(
                    'event=batch_merge outcome=%s source=%s head_state=%s wait_bucket=%s count=1',
                    'gpu_past_held_head' if bypass.get('held_head') else 'head_wait_bypass',
                    self.commit_source,
                    head_state,
                    _wait_bucket(bypass['waited']),
                )
            if skipped_wait.get('gone'):
                head_state = skipped_wait['head_state']
                merge_wait.gone_head_skip(skipped_wait['gone'], self.commit_source)
                logger.info(
                    'event=batch_merge outcome=gone_head_skip source=%s head_state=%s reason=%s wait_bucket=%s count=1',
                    self.commit_source,
                    head_state if head_state in _GONE_HEAD_STATES else 'other',
                    skipped_wait['gone'],
                    _wait_bucket(skipped_wait['waited']),
                )
            elif skipped_wait:
                head_state = skipped_wait['head_state'] if skipped_wait['head_state'] in _HEAD_STATES else 'other'
                logger.info(
                    'event=batch_merge outcome=stale_head_skip source=%s head_state=%s wait_bucket=%s count=1',
                    self.commit_source,
                    head_state,
                    _wait_bucket(skipped_wait['waited']),
                )
        return entry

    def committed_result(self, segment_id: str) -> dict:
        """Idempotent re-read after a lost commit reply; no external side effects."""
        return self.store.run(lambda tx: tx.get('results', segment_id))
