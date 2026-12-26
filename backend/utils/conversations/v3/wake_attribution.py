"""Who wakes the builder, and what each delivery of its task did (SCA-6050 Phase 0, observation only).

``omi_conversations_v3_wakes_total{source, result}`` counts every create attempt of a builder task
(``triggers.enqueue``) and of a summary stage task (``triggers.enqueue_summary``) once, by the call site
that asked for it. The ``instant_live_text`` follow-up (``-late-``) is its own attempt under
``late_follow_up``. ``result`` is ``created`` (this call made the task), ``deduped`` (Cloud Tasks
refused the name: a same-minute or same-name task exists or ran recently) or ``error`` (the create
raised; the caller's existing handling applies). SCA-6050 Phase 1 (``CONVERSATIONS_V3_WAKE_COALESCE=on``)
adds two: ``skipped``, a wake never attempted that would have been with coalescing off (a builder pass's later
ordinary wakes), and ``coalesced``, a write to owed work whose epoch-and-slot name Cloud Tasks refused (the
write joined that task; its follow-up, if any, is a ``late_follow_up`` attempt and an ``owed_late`` delivery).

``omi_conversations_v3_late_follow_up_presence_total{decision}`` counts, once per follow-up block entered, what
the owner's listen presence said (``utils.stt.demand_presence.owner_presence``): ``would_skip`` (every live
session hides the transcript; the follow-up is still enqueued), ``skipped`` (the same, with suppression on: no
follow-up), ``visible``, ``unknown``, ``no_entry``, ``stale``, ``error``, ``unconfigured`` (each: enqueued) or
``disabled`` (measurement switched off: enqueued, nothing read).

``omi_conversations_v3_deliveries_total{name_class, outcome, writes, c1_cohort}`` counts every delivery of the
reconcile route by its delivery class, how the route answered, and which Firestore writes the
delivery committed: ``0``, ``lease_only`` (only the builder or summary lease claim, renewal or release,
see ``database.conversations_v3_leases``), ``work`` (any other document write) or ``unknown`` (the
write probe is off or not installed, so the delivery could not be measured). Every label is a closed
set; nothing here reads or writes Firestore. Outline recovery uses the validated task stage for its
class so it can keep the same deduplication name. Other deliveries use the shape of the task name.
"""

import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from functools import cache

from prometheus_client import Counter, Histogram

from utils.conversations.v3.metrics import safe_metric

# The call sites that create a builder or summary task. Closed: a unit test scans every production call
# of triggers.enqueue/changed/enqueue_pending/enqueue_summary for a literal from this set.
WAKE_SOURCES = frozenset(
    {
        # Producers outside the builder
        'speech_write',  # database/conversations.py update_conversation_segments (live speech)
        'audio_rearm',  # database/conversations.py audio_files landed on a reconciled recording
        'sync_assign',  # utils/conversations/lifecycle.py sync intake assignment
        'batch_commit',  # triggers.committed_sync_assignment after a batch projection commit
        'finish_landed',  # triggers._wake_held_finish (a held End's post-commit wake)
        'native_ready',  # triggers.wake_native_manual_ready (native record ready or re-armed)
        'manual_end',  # a user's End: live cut, manual cut, Finish acknowledgement, consumed record
        'manual_end_retry',  # manual_cuts.wake retry ladder (experiment)
        'playback_rebuild',  # record projection / sync playback rebuild re-arm
        'beside_deletion',  # database/conversations_v3_beside_deletion.py: a neighbour's notes are owed again
        'finalize',  # service.recording_short_path: a recording conversation completed through finalization
        'summary_open',  # unopened.promote: an explicit GUI open releases a deferred first summary
        'outline_open',  # routers/conversations.py hands off recovery when an explicit detail open finds a busy builder
        # The builder's own continuations (service.py)
        'self_group',  # one wake per unfinished group after a committed pass
        'self_hold',  # a held manual-end cut's wait ends
        'self_settle',  # a held older stretch's settlement deadline
        'self_race',  # a raced or moved pass retries at the next minute
        'self_tail',  # pending work left after the pass chain
        'self_unvisited',  # paged pass: windows the page did not reach
        'self_backoff',  # paged pass parked behind a backoff
        'self_transcribing',  # an ended conversation still waits on transcription
        'self_end_tail',  # an End's tail rewrite is due
        'on_open',  # the on-open pass schedules a background pass
        # Summary and processing stages
        'processing_retry',  # a summary settled or was busy outside the builder's drain
        'created_retry',  # conversation-created fanout delivery retry
        'summary_handoff',  # drain_processing hands an owed summary to its own task
        'sweep',  # the */5 sweep re-wakes an owner or re-creates a summary task
        # The instant_live_text '-late-' follow-up of a refused write-driven wake
        'late_follow_up',
        # triggers.enqueue_continuation: a delivery that settled a summary, then spent its pass budget
        'budget_continuation',
    }
)
WAKE_RESULTS = ('created', 'deduped', 'error', 'skipped', 'coalesced')

WAKES = Counter(
    'omi_conversations_v3_wakes_total',
    'Builder and summary task create attempts by the call site that asked (closed source enum) and '
    'whether Cloud Tasks created the task, refused its name as a duplicate, or the create raised; skipped '
    'counts wakes Phase 1 coalescing left out, coalesced the owed writes it folded into an existing task',
    ['source', 'result'],
)


def wake(source, result):
    """Count one create attempt. Never raises; an unlisted source is counted as ``invalid``."""
    safe_metric(lambda: WAKES.labels(source if source in WAKE_SOURCES else 'invalid', result).inc())


PRESENCE_DECISIONS = (
    'would_skip',
    'skipped',
    'visible',
    'unknown',
    'no_entry',
    'stale',
    'error',
    'unconfigured',
    'disabled',
)

LATE_FOLLOW_UP_PRESENCE = Counter(
    'omi_conversations_v3_late_follow_up_presence_total',
    'instant_live_text follow-ups of refused write-driven wakes by the owner\'s listen presence: would_skip '
    '(every live session hides the transcript, still enqueued), skipped (suppressed), or why it was not hidden',
    ['decision'],
)


def presence(decision):
    """Count one follow-up's presence decision. Never raises; an unlisted decision is counted as ``invalid``."""
    safe_metric(lambda: LATE_FOLLOW_UP_PRESENCE.labels(decision if decision in PRESENCE_DECISIONS else 'invalid').inc())


# Task-name shapes from triggers.enqueue / enqueue_summary. Cloud Tasks usually sends the short task id in
# X-CloudTasks-TaskName, though some callers/harnesses pass the full task resource name; accept both.
# The order matters: a wake_key or a late follow-up is appended to a base name.
_OWNER = r'conversations-v3-[0-9a-f]{32}'
_HEX = r'[0-9a-f]{32}'
_TASK_RESOURCE_PREFIX = re.compile(r'projects/[^/]+/locations/[^/]+/queues/[^/]+/tasks/([^/]+)')
NAME_CLASSES = (
    ('late', re.compile(rf'{_OWNER}-\d+-late-\d+')),
    ('owed_late', re.compile(rf'{_OWNER}-owed-\d+-\d+-late-\d+')),  # SCA-6050 C1: an owed write's follow-up
    ('wake', re.compile(rf'{_OWNER}-.+-wake-{_HEX}')),
    ('finish', re.compile(rf'{_OWNER}-finish-landed-{_HEX}')),
    ('native', re.compile(rf'{_OWNER}-native-(ready|rearm)-{_HEX}-\d+')),
    ('end', re.compile(rf'{_OWNER}-\d+-end-{_HEX}')),
    ('settle', re.compile(rf'{_OWNER}-settle-\d+')),
    # SCA-6050 Phase 1: a write's wake for owed work (C1) and a paged pass's coalesced continuation (C3).
    ('owed', re.compile(rf'{_OWNER}-owed-\d+-\d+')),
    ('unvisited', re.compile(rf'{_OWNER}-\d+-unvisited')),
    ('backoff', re.compile(rf'{_OWNER}-backoff-\d+')),
    ('continue', re.compile(rf'{_OWNER}-continue-{_HEX}')),  # triggers.enqueue_continuation
    ('minute', re.compile(rf'{_OWNER}-\d+')),
    ('stage', re.compile(r'conversations-v3-summary-[0-9a-f]{32}-[0-9a-f]{16}-\d+-\d+-\d+-\d+')),
)
DELIVERY_NAME_CLASSES = tuple(name for name, _ in NAME_CLASSES) + ('outline_open', 'unknown')


def name_class(task_name):
    """The closed class of a reconcile task's name (short id or Cloud Tasks resource name); ``unknown`` otherwise."""
    if not isinstance(task_name, str) or len(task_name) > 500:
        return 'unknown'
    resource_match = _TASK_RESOURCE_PREFIX.fullmatch(task_name)
    short_name = resource_match.group(1) if resource_match else task_name
    for name, pattern in NAME_CLASSES:
        if pattern.fullmatch(short_name):
            return name
    return 'unknown'


# What the route answered: the builder or summary outcome, a 409 retry, or a raised error.
DELIVERY_OUTCOMES = frozenset(
    {
        'committed',
        'stored',
        'backoff',
        'blocked',
        'raced',
        'done',
        'memory_owed',
        'busy',
        'deferred',
        'budget_yield',
        'continued',  # a budget yield after a settled summary, answered 200 with the task re-created at once
        'retry',
        'error',
        'other',
    }
)
DELIVERY_WRITES = ('0', 'lease_only', 'work', 'unknown')

DELIVERIES = Counter(
    'omi_conversations_v3_deliveries_total',
    'Reconcile task deliveries by delivery class, route outcome and committed Firestore writes '
    '(0, lease_only = only lease claim/renew/release, work = any other write, unknown = probe off)',
    ['name_class', 'outcome', 'writes', 'c1_cohort'],
)


C1_CONVERSATIONS = Counter(
    'omi_conversations_v3_c1_conversations_total',
    'First locks of live derived conversations with a single source cohort',
    ['c1_cohort'],
)
C1_WAKE = Histogram(
    'omi_conversations_v3_c1_wake_seconds',
    'Elapsed time from the triggering write wake to reconcile handler entry, including slot wait',
    ['c1_cohort'],
    buckets=(0.1, 0.5, 1, 2, 5, 10, 15, 20, 25, 30, 40, 50, 60, 75, 90, 120, 180, 300, 600, 1800),
)
C1_FINISH = Histogram(
    'omi_conversations_v3_c1_finish_seconds',
    'Elapsed time from conversation end to first committed lock on a settlement or backoff delivery',
    ['c1_cohort', 'delivery_class'],
    buckets=(
        1,
        5,
        10,
        15,
        30,
        60,
        90,
        120,
        180,
        240,
        300,
        360,
        420,
        480,
        600,
        900,
        1200,
        1800,
        3600,
        21600,
        86400,
    ),
)
C1_FINISH_EVENTS = Counter(
    'omi_conversations_v3_c1_finish_events_total',
    'First locks on scheduled wakes. Count every eligible lock, plus delayed or unmeasured when applicable',
    ['c1_cohort', 'delivery_class', 'event'],
)
C1_FINISH_DELAY = Counter(
    'omi_conversations_v3_c1_finish_delay_seconds_total',
    'Seconds from the scheduled wake to first committed lock, including dispatch, retries and builder work',
    ['c1_cohort', 'delivery_class'],
)
_FINISH_CLASSES = ('settle', 'backoff')
_finish_wake: ContextVar[tuple[str, int] | None] = ContextVar('v3_finish_wake', default=None)


@cache
def _initialize_cohorts():
    # A sparse histogram first scraped after its only observation has no increase.
    # Seed both arms on reconcile workers only, before the first canary wake.
    for cohort in ('on', 'passes'):
        C1_CONVERSATIONS.labels(cohort)
        C1_WAKE.labels(cohort)
        for kind in _FINISH_CLASSES:
            C1_FINISH.labels(cohort, kind)
            C1_FINISH_DELAY.labels(cohort, kind)
            for event in ('eligible', 'delayed', 'unmeasured'):
                C1_FINISH_EVENTS.labels(cohort, kind, event)


@contextmanager
def delivery(task_name, cohort, wake_ms):
    """Scope owner-wide settlement/backoff attribution to this request and its builder passes."""
    safe_metric(_initialize_cohorts)
    kind = name_class(task_name)
    # triggers.enqueue uses the same whole Unix second for the task suffix and schedule_at.
    # name_class has validated the numeric suffix, including on full task resource names.
    wake = (kind, int(task_name.rsplit('-', 1)[1])) if kind in _FINISH_CLASSES else None
    token = _finish_wake.set(wake)
    try:
        if cohort and wake_ms is not None and kind in ('minute', 'late', 'owed', 'owed_late'):
            elapsed = (time.time_ns() // 1_000_000 - wake_ms) / 1000
            if elapsed >= 0:
                safe_metric(lambda: C1_WAKE.labels(cohort).observe(elapsed))
        yield
    finally:
        _finish_wake.reset(token)


def first_lock(cohort, finished_at, committed_at):
    """Called under safe_metric after the projection commit, once per newly locked window."""
    C1_CONVERSATIONS.labels(cohort).inc()
    wake = _finish_wake.get()
    if wake is None:
        return

    kind, due = wake
    C1_FINISH_EVENTS.labels(cohort, kind, 'eligible').inc()
    committed = committed_at.timestamp()
    if not 0 < due <= committed:
        C1_FINISH_EVENTS.labels(cohort, kind, 'unmeasured').inc()
    elif committed > due:
        C1_FINISH_EVENTS.labels(cohort, kind, 'delayed').inc()
        C1_FINISH_DELAY.labels(cohort, kind).inc(committed - due)

    if finished_at and committed_at >= finished_at:
        C1_FINISH.labels(cohort, kind).observe((committed_at - finished_at).total_seconds())


def writes_class(tally):
    """``tally`` is a ``firestore_write_probe.DeliveryWrites`` or None (probe off or not installed)."""
    if tally is None:
        return 'unknown'
    try:
        total, lease = tally.total, tally.lease
    except Exception:  # an incomplete tally is not a measurement
        return 'unknown'
    if total == 0:
        return '0'
    return 'lease_only' if lease == total else 'work'


def delivered(task_name, outcome, tally, *, outline_open: bool = False, c1_cohort=None):
    """Count one reconcile delivery. Never raises."""

    def record():
        delivery_class = 'outline_open' if outline_open else name_class(task_name)
        DELIVERIES.labels(
            delivery_class,
            outcome if outcome in DELIVERY_OUTCOMES else 'other',
            writes_class(tally),
            c1_cohort or 'unknown',
        ).inc()

    safe_metric(record)
