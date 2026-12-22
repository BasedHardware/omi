"""Read-only inventory of reachable batch work, independent of free GPU slots.

Count units, not owner visits. A single read-only snapshot contains the ready
links, control rings and authority projections. The live scheduler remains the
only lease authority. No tokens, cursor changes or policy writes are staged.
"""

from collections import Counter, defaultdict
import math
import time

from google.cloud.firestore import FieldFilter

from config import batch_pipeline_protected_share as protected
from config.batch_pipeline import Priority, SCHEDULER_SHARDS, scheduler_control_key
from config.batch_pipeline_pendant_journal import stage_name
from config.batch_pipeline_providers import provider_config
from database import batch_pipeline_privacy as privacy, privacy_check_metrics
from database.batch_pipeline_policy import check_unit_privacy
from database.batch_pipeline_reads import read_snapshot
from database.batch_pipeline_store import is_admissible_ready
from utils.batch_pipeline.capacity import within_unit_ceiling
from utils.batch_pipeline.queue_transaction import probe_queue_head

# One attempt per 300 s fleet lease. At most 17 count reads (16,385 index
# entries including sentinel), 16,384 projected jobs and 8,192 projected
# point reads, including absent documents. The coordination lease is separate.
INTERVAL = 300
MAX_ROWS = 16_384
MAX_POINTS = 8_192
# The projected authority walk can exceed 25s on large queues. Keep its
# existing read limits and allow one throttled queue tick plus the next walk
# before expiring a complete census, including during asynchronous renewal.
TIMEOUT = 90
# Bounded idle probe: reads the 64 control shards plus active queue prefixes, skipping
# privacy/duration-blocked FIFOs at their head and stopping as soon as either limit is met.
IDLE_PROBE_TIMEOUT = 15.0
IDLE_PROBE_MAX_POINTS = 1_024
IDLE_PROBE_HEAD_BATCH = 64
# Bounded census when the due count exceeds MAX_ROWS (SCA-5987): walk the active ring
# heads and stop at this many reachable units. The HPA saturates at maxReplicas x target
# (12 x 41 = 492), so any count at or above it scales identically. Reads stay inside
# the census Budget (MAX_POINTS point reads plus the bounded count aggregation).
# FRESH and RECENT rings are walked before DEEP, so idle-only DEEP work, which the HPA
# does not size on, can never fill the cap before the foreground count is complete.
BOUNDED_MAX_UNITS = 1_024
CENSUS_TTL = INTERVAL + TIMEOUT + 90
CAPACITY_TTL = TIMEOUT + 90  # first walk can finish just after a throttled refresh
PRIORITIES = (Priority.FRESH, Priority.RECENT, Priority.DEEP)
REASONS = ('privacy', 'pool_duration', 'behind_privacy', 'behind_pool_duration', 'shard_backoff', 'unlinked')
JOB_FIELDS = (
    'segment_id',
    'owner_id',
    'owner_key',
    'priority',
    'next',
    'state',
    'available_at',
    'merge_pending',
    'compute_decision.outcome',
    'last_policy_hold.reason',
    'duration_seconds',
    'capture_at',
    'capture_time_trust',
    'privacy_generation',
    'journal_generation',
    'conversation_id',
    'capture_source_conversation_id',
    'conversation_ids',
    'policy_parts.scheduler',
    'projection_binding.target_conversation_id',
    'projection_binding.source',
    'projection_binding.client_device_id',
    'projection_binding.is_locked',
    'projection_binding.privacy_generation',
)
AUTHORITY_FIELDS = (
    'wipe_status',
    'data_protection_level',
    'migration_status',
    'private_cloud_sync_enabled',
    'blocked',
    'purging',
    'generation',
    'state',
    'deleted',
    'sync_merged_into',
    'record_lane_owner',
    'uses_custom_stt',
)


class Incomplete(Exception):
    """Missing evidence must never look like an empty queue."""


class RowBudget(Incomplete):
    """More due rows than one full census may read; use the bounded ring census."""


def due_rows(client, namespace, now, transaction, timeout):
    # Include non-admissible ready links: their position can affect reachability.
    deadline = time.monotonic() + timeout
    query = (
        client.collection(f'{namespace}_jobs')
        .where(filter=FieldFilter('state', '==', 'ready'))
        .where(filter=FieldFilter('available_at', '<=', now))
        .limit(MAX_ROWS + 1)
    )
    # A saturated fleet pays only the bounded aggregation. The count also
    # catches a stream ending early without an RPC error in the same snapshot.
    expected = query.count().get(transaction=transaction, retry=None, timeout=timeout)[0][0].value
    if type(expected) is float and expected == 0:
        expected = 0
    if type(expected) is not int or expected < 0:
        raise Incomplete('invalid count')
    if expected > MAX_ROWS:
        raise RowBudget('row budget')
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise Incomplete('deadline')
    scanned = 0
    for doc in query.select(JOB_FIELDS).stream(transaction=transaction, retry=None, timeout=remaining):
        scanned += 1
        if scanned > expected:
            raise Incomplete('extra row')
        yield doc
    if scanned != expected:
        raise Incomplete('partial stream')


class Budget:
    def __init__(self, *, timeout: float | None = None, max_points: int | None = None):
        self.deadline = time.monotonic() + (TIMEOUT if timeout is None else timeout)
        self.max_points = MAX_POINTS if max_points is None else max_points
        self.rows = self.points = 0
        # True when the census fell back to the bounded ring walk (a lower bound, capped).
        self.bounded = False

    def timeout(self, ceiling):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise Incomplete('deadline')
        return min(ceiling, remaining)


class _NeedProjection(Exception):
    pass


class _Snapshot:
    """Batch missing authority reads across queues. A cache lives for one snapshot only."""

    def __init__(self, view, budget):
        self.client, self.transaction, self.budget = view.client, view.transaction, budget
        self.cache = {}
        self.pending = set()

    def load(self, references, fields):
        refs = list(set(references) - self.cache.keys())
        if self.budget.points + len(refs) > self.budget.max_points:
            raise Incomplete('point budget')
        for start in range(0, len(refs), 256):
            batch = refs[start : start + 256]
            self.budget.points += len(batch)
            for doc in self.client.get_all(
                batch, field_paths=fields, transaction=self.transaction, retry=None, timeout=self.budget.timeout(10)
            ):
                self.cache[doc.reference] = doc
            if not self.cache.keys() >= set(batch):
                raise Incomplete('partial batch')

    def read(self, reference, *, token=False):
        if reference not in self.cache:
            self.pending.add(reference)
            raise _NeedProjection
        return self.cache[reference]

    def check_privacy(self, uid, conversation_ids=(), expected_generation=None):
        # Reuse the live fence including tombstones and redirects. Supply a
        # snapshot reader, bypassing all decision caches and token minting.
        return privacy.live_walk(
            self.client,
            None,
            uid,
            privacy.privacy_owner_key(uid),
            self.read,
            conversation_ids=conversation_ids,
            expected_generation=expected_generation,
            snapshots={},
            live_conversations_out=None,
            live_user_out=None,
            deletion_snapshot=None,
            privacy_snapshot=None,
            walk_out=None,
            verified_out=None,
            live_version_out=None,
        )

    probe_write_privacy = check_privacy

    def check_journal(self, uid, generation):
        if generation is not None:
            ref = self.client.collection('pendant_journal_' + stage_name()).document(privacy.privacy_owner_key(uid))
            state = self.read(ref).to_dict() or {}
            if state.get('generation') != generation or state.get('state') != 'open':
                raise privacy.BatchPrivacyBlocked('recording_privacy_changed')


def _gate(tx, job, ceiling):
    duration = job['duration_seconds']
    if type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0:
        raise Incomplete('invalid duration')
    try:
        probe_queue_head(tx, job)
        if (job.get('policy_parts') or {}).get('scheduler') is None:
            check_unit_privacy(tx, job)
    except privacy.BatchPrivacyBlocked:
        return 'privacy'
    return None if within_unit_ceiling(duration, ceiling) else 'pool_duration'


def _can_splice(tx, previous, job, now, ceiling):
    # Protected discovery may bypass a parked FIFO, but only through a
    # writable predecessor. It does not consume the ordinary service share.
    if not protected.eligible(job, now) or not within_unit_ceiling(job['duration_seconds'], ceiling):
        return False
    try:
        check_unit_privacy(tx, previous)
        check_unit_privacy(tx, job)
    except privacy.BatchPrivacyBlocked:
        return False
    return True


def classify(tx, jobs, queue, control, now, ceiling, protect):
    """Yield None for more projections, then counts for this FIFO (key None means reachable).

    Suspend at the current link so a long queue never replays an already checked prefix.
    """
    result = Counter()
    first = next(iter(jobs.values()))
    priority = first['priority']
    key = f"{priority}_{first['owner_key']}"
    ring = control.get('rings', {}).get(str(priority), [])
    prefix = f'p{priority}_'
    linked = key in ring and control.get(prefix + 'active') is True
    if not linked or not queue.get('head'):
        result['unlinked'] = sum(is_admissible_ready(j, now) for j in jobs.values())
        yield result
        return
    available = control[prefix + 'batch_available_at']
    backed_off = available > now
    service = control[prefix + 'service']
    if not math.isfinite(available) or not math.isfinite(service) or service < 0:
        raise Incomplete('invalid service')
    seen = set()
    current = queue['head']
    previous = blocked = None
    while current:
        if current in seen or current not in jobs:
            raise Incomplete('broken FIFO')
        job = jobs[current]
        try:
            if blocked:
                reason = 'behind_' + blocked
                if (
                    protect
                    and priority in (Priority.RECENT, Priority.DEEP)
                    and _can_splice(tx, previous, job, now, ceiling)
                ):
                    reason = None
            else:
                reason = blocked = _gate(tx, job, ceiling)
        except _NeedProjection:
            yield None
            continue
        seen.add(current)
        if is_admissible_ready(job, now):
            result[reason or ('shard_backoff' if backed_off else None)] += 1
        previous, current = job, job['next']
    if previous is None or previous['segment_id'] != queue['tail']:
        raise Incomplete('tail mismatch')
    result['unlinked'] += sum(is_admissible_ready(jobs[k], now) for k in jobs.keys() - seen)
    yield result


def _census(view, budget, now):
    rows = due_rows(view.client, view.namespace, now, view.transaction, budget.timeout(TIMEOUT))
    try:
        first = next(rows, None)
    except RowBudget:
        # The count alone exceeded MAX_ROWS (no row was streamed). Count reachable heads
        # in the same snapshot, bounded, instead of publishing nothing (SCA-5987).
        budget.bounded = True
        return _walk_rings(view, budget, now, backoff=True, stop=_bounded_stop)
    groups = defaultdict(dict)
    seen = set()
    for doc in () if first is None else _chain(first, rows):
        budget.rows += 1
        if budget.rows > MAX_ROWS:
            raise Incomplete('row budget')
        job = doc.to_dict()
        if doc.id in seen or job['state'] != 'ready' or type(job['priority']) is not int:
            raise Incomplete('invalid or duplicate ready link')
        seen.add(doc.id)
        priority = Priority(job['priority'])
        if priority == Priority.BACKLOG:
            continue
        owner = job['owner_key']
        if doc.id != job['segment_id'] or owner != privacy.privacy_owner_key(job['owner_id']):
            raise Incomplete('invalid link identity')
        groups[priority, owner][doc.id] = job

    tx = _Snapshot(view, budget)
    queues = view.client.collection(f'{view.namespace}_queues')
    control = view.client.collection(f'{view.namespace}_control')
    tx.load((queues.document(f'{int(p)}_{o}') for p, o in groups), ['head', 'tail'])
    tx.load(
        (control.document(scheduler_control_key(o)) for _, o in groups),
        ['rings'] + [f'p{int(p)}_{field}' for p in PRIORITIES for field in ('active', 'batch_available_at', 'service')],
    )
    ceiling, protect = provider_config().max_unit_seconds, protected.enabled()
    totals = {p: Counter() for p in PRIORITIES}
    pending = []
    for (p, owner), jobs in groups.items():
        queue = tx.read(queues.document(f'{int(p)}_{owner}')).to_dict() or {}
        shard = tx.read(control.document(scheduler_control_key(owner))).to_dict() or {}
        pending.append((p, classify(tx, jobs, queue, shard, now, ceiling, protect)))
    while pending:
        budget.timeout(TIMEOUT)
        waiting = []
        for p, walk in pending:
            counts = next(walk)
            if counts is None:
                waiting.append((p, walk))
            else:
                totals[p].update(counts)
        tx.load(tx.pending, AUTHORITY_FIELDS)
        tx.pending.clear()
        pending = waiting
    return totals


def _chain(first, rest):
    yield first
    yield from rest


def _bounded_stop(totals):
    return sum(counts[None] for counts in totals.values()) >= BOUNDED_MAX_UNITS


def sample(store, now, budget):
    with privacy_check_metrics.mode_scope('shadow'):
        return read_snapshot(store, lambda view: _census(view, budget, now), budget)


def _validate_link(doc, priority, queue_key):
    if not doc.exists:
        raise Incomplete('missing ready link')
    job = doc.to_dict() or {}
    if job.get('state') != 'ready' or type(job.get('priority')) is not int or job['priority'] != int(priority):
        raise Incomplete('invalid ready link')
    owner = job.get('owner_key')
    owner_id = job.get('owner_id')
    if (
        doc.id != job.get('segment_id')
        or not isinstance(owner, str)
        or not isinstance(owner_id, str)
        or owner != privacy.privacy_owner_key(owner_id)
        or queue_key != f'{int(priority)}_{owner}'
    ):
        raise Incomplete('invalid link identity')
    return job


def _within_limits(view, budget, now, *, max_ahead: int, max_deep: int) -> bool:
    """True iff primary-FIFO claimable admissible ready work stays strictly below both limits.

    Missing/broken links or budget exhaustion raise ``Incomplete`` so callers fail closed.
    """
    if max_ahead <= 0 or max_deep <= 0:
        return False

    def stop(totals):
        ahead = totals[Priority.FRESH][None] + totals[Priority.RECENT][None]
        return ahead >= max_ahead or totals[Priority.DEEP][None] >= max_deep

    return not stop(_walk_rings(view, budget, now, backoff=False, stop=stop))


def _walk_rings(view, budget, now, *, backoff, stop):
    """Count reachable admissible ready units on active scheduler rings, head-first.

    One read-only snapshot. Skips any FIFO at the first privacy- or duration-blocked
    link (its head is counted under that reason) and, with ``backoff``, any FIFO whose
    shard priority is backed off. Returns per-priority counters (key None means
    reachable) as soon as ``stop(totals)`` holds or every ring is walked.
    """
    totals = {p: Counter() for p in PRIORITIES}
    tx = _Snapshot(view, budget)
    ceiling = provider_config().max_unit_seconds
    control_col = view.client.collection(f'{view.namespace}_control')
    queues_col = view.client.collection(f'{view.namespace}_queues')
    jobs_col = view.client.collection(f'{view.namespace}_jobs')

    shard_refs = [control_col.document(f'scheduler_{index:02d}') for index in range(SCHEDULER_SHARDS)]
    fields = ['rings', *(f'p{int(p)}_active' for p in PRIORITIES)]
    if backoff:
        fields += [f'p{int(p)}_batch_available_at' for p in PRIORITIES]
    tx.load(shard_refs, fields)

    ring_entries = []
    seen_queues = set()
    for ref in shard_refs:
        control = tx.read(ref).to_dict() or {}
        rings = control.get('rings') or {}
        for priority in PRIORITIES:
            if control.get(f'p{int(priority)}_active') is not True:
                continue
            if backoff:
                available = control.get(f'p{int(priority)}_batch_available_at', 0.0)
                if type(available) not in (int, float) or not math.isfinite(available):
                    raise Incomplete('invalid backoff')
                if available > now:
                    continue
            for queue_key in rings.get(str(int(priority))) or ():
                if not isinstance(queue_key, str) or not queue_key:
                    raise Incomplete('invalid queue key')
                entry = (priority, queue_key)
                if entry not in seen_queues:
                    seen_queues.add(entry)
                    ring_entries.append(entry)

    def count(priority, job, reason=None):
        if is_admissible_ready(job, now):
            totals[priority][reason] += 1
        return reason is None and stop(totals)

    # One priority per batch, FRESH then RECENT then DEEP, each in shard order (SCA-5987):
    # a batch counts all its heads before following chains, so mixing priorities would
    # let DEEP heads fill the cap before a RECENT chain in the same batch is walked.
    batches = [
        entries[start : start + IDLE_PROBE_HEAD_BATCH]
        for priority in PRIORITIES
        for entries in ([entry for entry in ring_entries if entry[0] == priority],)
        for start in range(0, len(entries), IDLE_PROBE_HEAD_BATCH)
    ]
    for batch in batches:
        tx.load((queues_col.document(queue_key) for _, queue_key in batch), ['head', 'tail'])
        heads = []
        for priority, queue_key in batch:
            queue = tx.read(queues_col.document(queue_key)).to_dict() or {}
            head = queue.get('head')
            if head:
                if not isinstance(head, str):
                    raise Incomplete('invalid queue head')
                heads.append((priority, queue_key, head, queue.get('tail')))

        if not heads:
            continue
        budget.timeout(IDLE_PROBE_TIMEOUT)
        tx.load((jobs_col.document(head) for _, _, head, _ in heads), JOB_FIELDS)
        # Gate queue heads only (a parked FIFO always fails at its head; once a live head
        # is leased, any blocked successor becomes the head). Counting links behind a live
        # head without per-link authority walks is strictly conservative and avoids 3x RPCs.
        gated = {}
        pending = []
        for index, (priority, queue_key, head, _) in enumerate(heads):
            job = _validate_link(tx.read(jobs_col.document(head)), priority, queue_key)
            pending.append((index, job))
        while pending:
            budget.timeout(IDLE_PROBE_TIMEOUT)
            waiting = []
            for index, job in pending:
                try:
                    gated[index] = (job, _gate(tx, job, ceiling))
                except _NeedProjection:
                    waiting.append((index, job))
            if tx.pending:
                tx.load(tx.pending, AUTHORITY_FIELDS)
                tx.pending.clear()
            pending = waiting

        active = []
        for index, (priority, queue_key, head, tail) in enumerate(heads):
            job, blocked = gated[index]
            if blocked is not None:
                count(priority, job, blocked)
                continue
            if count(priority, job):
                return totals
            nxt = job.get('next')
            if nxt:
                if not isinstance(nxt, str):
                    raise Incomplete('invalid next link')
                active.append((priority, queue_key, nxt, tail, {head}))
            elif head != tail:
                raise Incomplete('tail mismatch')

        while active:
            budget.timeout(IDLE_PROBE_TIMEOUT)
            tx.load((jobs_col.document(current) for _, _, current, _, _ in active), JOB_FIELDS)
            next_active = []
            for priority, queue_key, current, tail, seen in active:
                if current in seen:
                    raise Incomplete('broken FIFO')
                job = _validate_link(tx.read(jobs_col.document(current)), priority, queue_key)
                if count(priority, job):
                    return totals
                nxt = job.get('next')
                if nxt:
                    if not isinstance(nxt, str):
                        raise Incomplete('invalid next link')
                    seen.add(current)
                    next_active.append((priority, queue_key, nxt, tail, seen))
                elif current != tail:
                    raise Incomplete('tail mismatch')
            active = next_active

    return totals


def within_limits(store, now, *, max_ahead: int, max_deep: int, budget: Budget | None = None) -> bool:
    probe_budget = Budget(timeout=IDLE_PROBE_TIMEOUT, max_points=IDLE_PROBE_MAX_POINTS) if budget is None else budget
    with privacy_check_metrics.mode_scope('shadow'):
        return read_snapshot(
            store,
            lambda view: _within_limits(view, probe_budget, now, max_ahead=max_ahead, max_deep=max_deep),
            probe_budget,
        )
