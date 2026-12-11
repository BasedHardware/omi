"""One overflow rule for every recording (SCA-5986): waited GPU units move, oldest first, into
bounded vendor slots; the breaker reads latency against audio length (synthetic only)."""

import asyncio
from copy import deepcopy
import json
from unittest.mock import Mock

import fakeredis
from google.api_core.exceptions import Aborted, DeadlineExceeded
import pytest

from config import batch_pipeline_vendor_health as health_config
from database import batch_pipeline_intake
from database.batch_pipeline_privacy import BatchPrivacyBlocked, BatchPrivacyReason
from database.batch_pipeline_store import AGED_READY_SCAN_LIMIT
from database import sync_ledger  # noqa: F401  # warm legacy_dark's lazy ledger import outside the call budget
from testing.pipeline_sim.store import CustomerData, SimStore
from utils.batch_pipeline import admission  # noqa: F401  # warm its fair-use/backfill imports
from utils.batch_pipeline import overflow_pump as pump
from utils.batch_pipeline import vendor_health as vh
from utils.batch_pipeline import vendor_route_contracts as contracts
from utils.batch_pipeline import vendor_route_metrics as metrics
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.batch_pipeline.provider_stt import ProviderSttStage, SLOT_RETRY_SECONDS
from utils.batch_pipeline.provider_stt_admission import PENDING
from utils.batch_pipeline.scheduler import Scheduler
from utils.observability.reasons import VendorAttemptOutcome, VendorHealthReason

OWNERS = ('synthetic-owner-a', 'synthetic-owner-b', 'synthetic-owner-c')
ENTER = 1200.0
NOW = 10_000.0


class Clock:
    def __init__(self, now=NOW):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PERCENT', '100')
    for name in (
        'BATCH_VENDOR_OVERFLOW_ENABLED',
        'BATCH_VENDOR_OVERFLOW_ENTER_SECONDS',
        'RECORD_DRAIN_PRIVACY_DEFER_SECONDS',
        health_config.THRESHOLDS_ENV,
    ):
        monkeypatch.delenv(name, raising=False)
    pump.PUMP_SCAN.reset()  # The resume cursor is process-local; each test starts at the head.


def health(clock=None, *, shared=None, limits=None, enabled=True):
    settings = health_config.HealthSettings(
        health_config.Thresholds(),
        {service: health_config.Thresholds(max_in_flight=limit) for service, limit in (limits or {}).items()},
        {},
    )
    return vh.VendorHealthService(
        shared=shared if shared is not None else vh.MemoryStore(),
        settings=lambda: settings,
        enabled=lambda: enabled,
        clock=clock or Clock(),
        background=False,
    )


class Outbox:
    def __init__(self):
        self.enqueued, self.woken = [], []

    def enqueue(self, dedupe_key, owner_id, payload, available_at, *, tx=None, now):
        assert tx is not None, 'the outbox row commits with the move'
        self.enqueued.append(dedupe_key)
        from database.outbox import EnqueueResult

        return EnqueueResult(dedupe_key, False, f'wake-{dedupe_key}')

    def wake(self, row_id, wake_token):
        self.woken.append(row_id)


@pytest.fixture
def store():
    customer = CustomerData()
    for owner in OWNERS:
        customer.add_user(owner)
        customer.add_conversation(owner, f'conv-{owner}')
    return SimStore(customer)


def gpu_unit(store, segment_id, owner, *, enqueued_at, priority=Priority.FRESH, stamp='en', capture_at=None):
    work = WorkItem(
        segment_id,
        owner,
        capture_at if capture_at is not None else enqueued_at - 60.0,
        f'gs://synthetic/audio/{segment_id}',
        30.0,
        priority,
        conversation_id=f'conv-{owner}',
        privacy_generation=0,
        requires_compute_admission=True,
    )
    binding = ProjectionBinding(owner, f'bp_{segment_id}', f'content-{segment_id}', (segment_id,), language='en')
    outcome = batch_pipeline_intake.admit(
        store, [work], binding, enqueued_at, namespace=store.namespace, overflow_language=stamp
    )
    assert outcome['outcome'] == 'batch'
    return store.get('jobs', segment_id)


def run(store, outbox, h, *, now=NOW, vendors=('modulate', 'soniox'), in_cohort=lambda job: True):
    return pump.run_pass(store, outbox, h, now=now, vendors_for=lambda language: vendors, in_cohort=in_cohort)


# --- the move ----------------------------------------------------------------------------------------


def test_admission_stamps_gpu_units_only_when_asked(store):
    stamped = gpu_unit(store, 's1', OWNERS[0], enqueued_at=100.0)
    assert stamped['overflow_language'] == 'en' and stamped['overflow_due_at'] == 100.0 + ENTER
    unstamped = gpu_unit(store, 's2', OWNERS[1], enqueued_at=100.0, stamp=None)
    assert 'overflow_language' not in unstamped and 'overflow_due_at' not in unstamped


def test_units_that_may_never_move_do_not_fill_the_scan(store):
    # A large unstamped backlog older than every stamped unit (legacy-on or GPU-only owners, or units
    # admitted before this build) must not hide the stamped unit behind it from a bounded scan.
    for index in range(AGED_READY_SCAN_LIMIT + 20):
        gpu_unit(store, f'old-{index}', OWNERS[1], enqueued_at=NOW - ENTER - 5000, capture_at=float(index), stamp=None)
    gpu_unit(store, 'stamped', OWNERS[0], enqueued_at=NOW - ENTER - 10)
    result = run(store, Outbox(), health(), vendors=('modulate',))
    assert (result.scanned, result.moved) == (1, 1)
    assert store.get('jobs', 'stamped')['state'] == PENDING


def test_waited_units_move_oldest_first_across_priorities_into_free_slots(store):
    gpu_unit(store, 'fresh-new', OWNERS[0], enqueued_at=NOW - ENTER - 10, priority=Priority.FRESH)
    gpu_unit(store, 'deep-old', OWNERS[1], enqueued_at=NOW - ENTER - 900, priority=Priority.DEEP)
    gpu_unit(store, 'recent-mid', OWNERS[2], enqueued_at=NOW - ENTER - 300, priority=Priority.RECENT)
    gpu_unit(store, 'too-young', OWNERS[0], enqueued_at=NOW - ENTER + 30, priority=Priority.DEEP)
    outbox, h = Outbox(), health(limits={'modulate': 2})
    before = metrics.OVERFLOW_DIVERTED.labels(provider='modulate', priority='deep')._value.get()
    result = run(store, outbox, h, vendors=('modulate',))
    assert result.moved == 2 and result.scanned == 3
    assert outbox.enqueued == ['deep-old', 'recent-mid'] == outbox.woken  # oldest first, any priority
    for segment_id in ('deep-old', 'recent-mid'):
        moved = store.get('jobs', segment_id)
        assert moved['state'] == PENDING and moved['merge_pending'] is True
        assert moved['stt_route'] == {
            'stt_route': 'provider',
            'provider_reason': 'none',
            'provider_service': 'modulate',
            'language': 'en',
        }
        assert moved['policy']['stt_route'] == 'provider' and moved['policy']['provider_service'] == 'modulate'
        assert moved['requires_compute_admission'] is False and 'compute_decision' not in moved
        assert moved['provider_eligible_at'] == NOW and moved['provider_eligibility_source'] == 'gpu_overflow'
        assert 'overflow_language' not in moved and 'overflow_due_at' not in moved  # never rescanned
        assert moved['vendor_overflow']['language'] == 'en'
    assert store.get('jobs', 'fresh-new')['state'] == 'ready'  # no slot left: it waits for the GPU
    assert h.free_slots('modulate') == 0
    assert metrics.OVERFLOW_DIVERTED.labels(provider='modulate', priority='deep')._value.get() == before + 1
    # The GPU never sees a moved unit; the waiting one is still leasable.
    leased = [lease.item.segment_id for lease in Scheduler(store).pull(NOW, limit=8)]
    assert 'deep-old' not in leased and 'recent-mid' not in leased and 'fresh-new' in leased


def test_the_next_vendor_with_a_slot_takes_the_unit(store):
    gpu_unit(store, 's1', OWNERS[0], enqueued_at=NOW - ENTER - 10)
    gpu_unit(store, 's2', OWNERS[1], enqueued_at=NOW - ENTER - 5)
    h = health(limits={'modulate': 1, 'soniox': 1})
    assert run(store, Outbox(), h).moved == 2
    services = [store.get('jobs', s)['stt_route']['provider_service'] for s in ('s1', 's2')]
    assert services == ['modulate', 'soniox']


def test_a_unit_behind_its_owner_head_moves_and_the_fifo_stays_linked(store):
    # The head may not move (unstamped); the waited unit behind it still does, so one owner's burst
    # never limits a pass to its head.
    gpu_unit(store, 'first', OWNERS[0], enqueued_at=NOW - ENTER - 100, capture_at=1.0, stamp=None)
    gpu_unit(store, 'second', OWNERS[0], enqueued_at=NOW - ENTER - 50, capture_at=2.0)
    gpu_unit(store, 'third', OWNERS[0], enqueued_at=NOW - ENTER + 600, capture_at=3.0)  # too young
    queue_key = f"{int(Priority.FRESH)}_{store.get('jobs', 'first')['owner_key']}"
    assert run(store, Outbox(), health(limits={'modulate': 1}), vendors=('modulate',)).moved == 1
    assert store.get('jobs', 'second')['state'] == PENDING
    assert store.get('jobs', 'first')['next'] == 'third'  # spliced out after its predecessor
    queue = store.get('queues', queue_key)
    assert (queue['head'], queue['tail']) == ('first', 'third')
    leased = [lease.item.segment_id for lease in Scheduler(store).pull(NOW, limit=4)]
    assert 'second' not in leased and 'first' in leased


def test_the_tail_moves_and_the_queue_tail_follows(store):
    gpu_unit(store, 'first', OWNERS[0], enqueued_at=NOW - ENTER - 100, capture_at=1.0, stamp=None)
    gpu_unit(store, 'last', OWNERS[0], enqueued_at=NOW - ENTER - 50, capture_at=2.0)
    assert run(store, Outbox(), health(), vendors=('modulate',)).moved == 1
    queue = store.get('queues', f"{int(Priority.FRESH)}_{store.get('jobs', 'first')['owner_key']}")
    assert (queue['head'], queue['tail']) == ('first', 'first')
    assert store.get('jobs', 'first')['next'] == ''
    gpu_unit(store, 'after', OWNERS[0], enqueued_at=NOW, capture_at=3.0)  # appends after the new tail
    assert store.get('jobs', 'first')['next'] == 'after'


def test_an_emptied_queue_leaves_the_ring(store):
    gpu_unit(store, 'only', OWNERS[0], enqueued_at=NOW - ENTER - 100)
    assert run(store, Outbox(), health()).moved == 1
    assert Scheduler(store).pull(NOW, limit=4) == []
    # The owner's next upload rejoins the ring as usual.
    gpu_unit(store, 'later', OWNERS[0], enqueued_at=NOW)
    assert [lease.item.segment_id for lease in Scheduler(store).pull(NOW, limit=4)] == ['later']


@pytest.mark.parametrize('case', ['unstamped', 'compute_allowed', 'deferred', 'out_of_cohort', 'unlinked', 'leased'])
def test_units_outside_the_rule_never_move(store, case):
    gpu_unit(store, 'u', OWNERS[0], enqueued_at=NOW - ENTER - 100, stamp=None if case == 'unstamped' else 'en')
    if case == 'compute_allowed':
        store.run(lambda tx: tx.put('jobs', 'u', {**tx.get('jobs', 'u'), 'compute_decision': {'outcome': 'allowed'}}))
    if case == 'deferred':
        # Waiting counts from when it became runnable again, not from admission.
        store.run(lambda tx: tx.put('jobs', 'u', {**tx.get('jobs', 'u'), 'available_at': NOW - 30}))
    if case == 'unlinked':
        # Not the head and no ready predecessor links to it: a stale index row never moves.
        queue_key = f"{int(Priority.FRESH)}_{store.get('jobs', 'u')['owner_key']}"
        store.run(lambda tx: tx.put('queues', queue_key, {**tx.get('queues', queue_key), 'head': 'someone-else'}))
    if case == 'leased':
        assert Scheduler(store).pull(NOW - 1, limit=1)
    h = health()
    outbox = Outbox()
    result = run(store, outbox, h, in_cohort=(lambda job: False) if case == 'out_of_cohort' else (lambda job: True))
    assert result.moved == 0 and outbox.enqueued == []
    job = store.get('jobs', 'u')
    assert job['state'] in {'ready', 'leased'}
    assert h.free_slots('modulate') == health_config.DEFAULT_MAX_IN_FLIGHT['modulate']  # no slot leaked
    # A row the pump read but could not move leaves the scan: re-dated to its wait's end, or unstamped.
    if case == 'deferred':
        assert job['overflow_due_at'] == NOW - 30 + ENTER and job['overflow_language'] == 'en'
    if case == 'out_of_cohort':
        assert 'overflow_due_at' not in job and 'overflow_language' not in job


# --- the merge class of a moved unit -------------------------------------------------------------------

HOUR = 3600.0
# The suite's clock starts at 10,000 s, so the vendor route's bar (a day by default) is set to an hour.
PROVIDER_BAR = 'BATCH_PIPELINE_PROVIDER_FRESH_CAPTURE_LAG_SECONDS'


def late_unit(store, segment_id, lag):
    # Admitted ``lag`` after its capture ended, then waited for the GPU past the threshold.
    enqueued_at = NOW - ENTER - 100
    return gpu_unit(
        store,
        segment_id,
        OWNERS[0],
        enqueued_at=enqueued_at,
        priority=Priority.RECENT,
        capture_at=enqueued_at - 30.0 - lag,
    )


def test_a_moved_unit_carries_the_vendor_routes_merge_class(store):
    """2026-12-06: every sampled moved unit uploaded over ten minutes after capture (6,864) kept the
    GPU class, was transcribed by the vendor and held with the provider backlog; none merged."""
    from utils.batch_pipeline.merge import _backlog_held

    assert late_unit(store, 'hour-late', HOUR)['fresh_capture'] is False  # the GPU lane's ten-minute bar
    gpu_unit(store, 'on-time', OWNERS[1], enqueued_at=NOW - ENTER - 50)
    assert run(store, Outbox(), health()).moved == 2
    late, on_time = store.get('jobs', 'hour-late'), store.get('jobs', 'on-time')
    # What provider admission stamps for the same upload: fresh for the merge, backfill for conflicts.
    assert late['state'] == PENDING and late['fresh_capture'] is True and late['late_upload'] is True
    assert on_time['fresh_capture'] is True and 'late_upload' not in on_time
    assert not _backlog_held(late) and not _backlog_held(on_time)


def test_a_unit_the_merge_would_hold_stays_on_the_gpu(store, monkeypatch):
    monkeypatch.setenv(PROVIDER_BAR, '3600')
    late_unit(store, 'past-the-bar', 2 * HOUR)
    h, outbox = health(), Outbox()
    result = run(store, outbox, h)
    assert (result.moved, result.settled) == (0, 1) and outbox.enqueued == []
    job = store.get('jobs', 'past-the-bar')
    # Out of the scan and still the GPU's, where its result is not held.
    assert job['state'] == 'ready' and 'overflow_language' not in job and job['fresh_capture'] is False
    assert h.free_slots('modulate') == health_config.DEFAULT_MAX_IN_FLIGHT['modulate']  # no slot leaked
    assert [lease.item.segment_id for lease in Scheduler(store).pull(NOW, limit=1)] == ['past-the-bar']


def test_without_merge_membership_the_gpu_class_decides(store, monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_PROVIDER_MERGE_MEMBERSHIP_ENABLED', 'false')
    late_unit(store, 'hour-late', HOUR)
    assert run(store, Outbox(), health()).moved == 0
    assert store.get('jobs', 'hour-late')['fresh_capture'] is False


def test_with_the_backlog_released_a_late_unit_moves_as_catch_up(store, monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_PROVIDER_BACKLOG_RELEASE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_BACKLOG_RELEASE_METER_ENABLED', 'false')
    monkeypatch.setenv(PROVIDER_BAR, '3600')
    late_unit(store, 'past-the-bar', 2 * HOUR)
    assert run(store, Outbox(), health()).moved == 1
    job = store.get('jobs', 'past-the-bar')
    assert job['state'] == PENDING and job['fresh_capture'] is False and 'late_upload' not in job


def test_rows_that_cannot_move_never_hold_the_scan_prefix(store):
    # After a ramp-down, a prefix of stamped rows now outside the cohort must not starve the
    # included row behind it: each pass takes the rows it could not move out of the scan.
    for index in range(AGED_READY_SCAN_LIMIT + 20):
        gpu_unit(store, f'excluded-{index}', OWNERS[1], enqueued_at=NOW - ENTER - 5000, capture_at=float(index))
    gpu_unit(store, 'included', OWNERS[0], enqueued_at=NOW - ENTER - 10)
    in_cohort = lambda job: job['owner_id'] == OWNERS[0]  # noqa: E731
    h = health()
    first = run(store, Outbox(), h, in_cohort=in_cohort)
    # SCA-7909: rows that left the scan do not end the pass; it reads on within STUCK_SCAN_PAGES.
    assert (first.scanned, first.settled, first.moved) == (AGED_READY_SCAN_LIMIT + 21, AGED_READY_SCAN_LIMIT + 20, 1)
    assert store.get('jobs', 'included')['state'] == PENDING
    assert run(store, Outbox(), h, in_cohort=in_cohort).scanned == 0  # nothing left to re-read
    assert store.get('jobs', 'excluded-0')['state'] == 'ready'  # still the GPU's


def test_rows_whose_move_raises_never_hold_the_scan_prefix(store, monkeypatch):
    # 2026-12-09 (#27881): the privacy fence refuses every write to a blocked owner's row, so the
    # move raises and no settle can take the row out. A page of them must not hide the units behind,
    # even with the privacy defer switched off (its kill switch).
    monkeypatch.setenv('RECORD_DRAIN_PRIVACY_DEFER_SECONDS', '0')
    for index in range(AGED_READY_SCAN_LIMIT + 20):
        gpu_unit(store, f'blocked-{index:03d}', OWNERS[1], enqueued_at=NOW - ENTER - 5000, capture_at=float(index))
    gpu_unit(store, 'behind', OWNERS[0], enqueued_at=NOW - ENTER - 10)
    store.customer.block_privacy(OWNERS[1])
    h = health(limits={'modulate': 4})
    first = run(store, Outbox(), h, vendors=('modulate',))
    assert (first.scanned, first.settled, first.moved) == (AGED_READY_SCAN_LIMIT + 21, 0, 1)
    assert store.get('jobs', 'behind')['state'] == PENDING
    blocked = store.get('jobs', 'blocked-000')
    assert blocked['state'] == 'ready' and 'overflow_due_at' in blocked  # untouched, still the GPU's
    assert h.free_slots('modulate') == 3  # every failed move gave its slot back


def test_a_pass_reads_one_page_unless_a_move_raised(store, monkeypatch):
    for index in range(AGED_READY_SCAN_LIMIT + 20):
        gpu_unit(store, f'unit-{index:03d}', OWNERS[index % 3], enqueued_at=NOW - ENTER - 5000 + index)
    pages = []
    real = store.aged_ready
    monkeypatch.setattr(
        store, 'aged_ready', lambda now, limit, **cursor: pages.append(cursor) or real(now, limit, **cursor)
    )
    h = health(limits={'modulate': 2})
    for service in sorted(contracts.VENDOR_SERVICES - {'modulate'}):
        for slot in range(1000):
            if h.reserve_slot(service, f'elsewhere-{slot}') is None:
                break
    # Every slot runs out first: the rows left behind wait for a slot, they are not stuck.
    assert run(store, Outbox(), h, vendors=('modulate',)).moved == 2
    assert pages == [{}]


def test_rows_held_for_a_full_vendor_do_not_hide_rows_another_vendor_can_take(store):
    # SCA-7909: a candidate whose vendor is full is held, and the pass reads on for the vendor with a slot.
    for index in range(AGED_READY_SCAN_LIMIT + 5):
        gpu_unit(
            store, f'a-held-{index:03d}', OWNERS[1], enqueued_at=NOW - ENTER - 5000, capture_at=float(index), stamp='es'
        )
    gpu_unit(store, 'b-english', OWNERS[0], enqueued_at=NOW - ENTER - 10)
    vendors = {'es': ('soniox',), 'en': ('modulate',)}
    h = health(limits={'soniox': 1, 'modulate': 4})
    assert h.reserve_slot('soniox', 'elsewhere') is not None  # Soniox is full.
    result = pump.run_pass(store, Outbox(), h, now=NOW, vendors_for=vendors.get, in_cohort=lambda job: True)
    assert (result.moved, result.scanned) == (1, AGED_READY_SCAN_LIMIT + 6)
    assert store.get('jobs', 'b-english')['state'] == PENDING


def test_the_stuck_scan_is_bounded_and_the_next_pass_resumes_past_it(store, monkeypatch):
    monkeypatch.setenv('RECORD_DRAIN_PRIVACY_DEFER_SECONDS', '0')  # The stuck path: rows that stay.
    monkeypatch.setattr(pump, 'STUCK_SCAN_PAGES', 2)  # Read at pass time, like the page size.
    for index in range(2 * AGED_READY_SCAN_LIMIT + 5):
        gpu_unit(store, f'blocked-{index:03d}', OWNERS[1], enqueued_at=NOW - ENTER - 5000, capture_at=float(index))
    gpu_unit(store, 'behind', OWNERS[0], enqueued_at=NOW - ENTER - 10)
    store.customer.block_privacy(OWNERS[1])
    result = run(store, Outbox(), health())
    assert (result.scanned, result.moved) == (2 * AGED_READY_SCAN_LIMIT, 0)
    # SCA-7909: #27885 restarted every pass at the head; the cursor now carries past the stuck rows.
    second = run(store, Outbox(), health())
    assert (second.scanned, second.moved) == (6, 1)
    assert store.get('jobs', 'behind')['state'] == PENDING


def test_a_page_of_fenced_rows_whose_settle_fails_never_holds_the_scan(store, monkeypatch):
    """SCA-7909: non-candidates go to settle; a fenced settle raised, was not counted, and the pass stopped."""
    monkeypatch.setenv('RECORD_DRAIN_PRIVACY_DEFER_SECONDS', '0')  # The stuck path: rows that stay.
    for index in range(AGED_READY_SCAN_LIMIT + 20):
        gpu_unit(store, f'fenced-{index:03d}', OWNERS[1], enqueued_at=NOW - ENTER - 5000, capture_at=float(index))
    gpu_unit(store, 'behind', OWNERS[0], enqueued_at=NOW - ENTER - 10)
    store.customer.block_privacy(OWNERS[1])
    in_cohort = lambda job: job['owner_id'] == OWNERS[0]  # noqa: E731
    result = run(store, Outbox(), health(), in_cohort=in_cohort)
    assert (result.scanned, result.settled, result.moved) == (AGED_READY_SCAN_LIMIT + 21, 0, 1)
    assert store.get('jobs', 'behind')['state'] == PENDING
    assert store.get('jobs', 'fenced-000')['state'] == 'ready'


def test_a_unit_waiting_for_its_vendor_is_held_first_in_line(store):
    for index in range(3):
        gpu_unit(
            store, f'spanish-{index}', OWNERS[1], enqueued_at=NOW - ENTER - 5000, capture_at=float(index), stamp='es'
        )
    gpu_unit(store, 'english', OWNERS[0], enqueued_at=NOW - ENTER - 10)
    vendors = {'es': ('soniox',), 'en': ('modulate',)}
    h = health(limits={'soniox': 1, 'modulate': 4})
    assert h.reserve_slot('soniox', 'elsewhere') is not None  # Soniox is full.
    result = pump.run_pass(store, Outbox(), h, now=NOW, vendors_for=vendors.get, in_cohort=lambda job: True)
    assert result.moved == 1 and store.get('jobs', 'english')['state'] == PENDING
    assert pump.PUMP_SCAN.cursor is None  # The held Spanish units are first again on the next pass.
    assert all(store.get('jobs', f'spanish-{index}')['state'] == 'ready' for index in range(3))


def test_the_scan_cursor_splits_rows_due_at_the_same_instant(store):
    # One upload's units share a due time; the cursor is (due, segment id), so no page skips or repeats one.
    for index in range(5):
        gpu_unit(store, f'same-{index}', OWNERS[0], enqueued_at=NOW - ENTER - 100, capture_at=float(index))
    first = store.aged_ready(NOW, 2)
    second = store.aged_ready(NOW, 2, after=(first[-1]['overflow_due_at'], first[-1]['segment_id']))
    third = store.aged_ready(NOW, 2, after=(second[-1]['overflow_due_at'], second[-1]['segment_id']))
    assert [row['segment_id'] for row in first + second + third] == [f'same-{index}' for index in range(5)]


def blocked_head(store, count=AGED_READY_SCAN_LIMIT + 20):
    """``count`` due stamped units of an owner the privacy fence blocks, older than anything else."""
    segments = [f'blocked-{index:03d}' for index in range(count)]
    for index, segment in enumerate(segments):
        gpu_unit(store, segment, OWNERS[1], enqueued_at=NOW - ENTER - 5000, capture_at=float(index))
    store.customer.block_privacy(OWNERS[1])
    return segments


def spy_moves(store, monkeypatch):
    attempts = []
    real = pump.move_in_transaction

    def move(tx, segment_id, *args, **kwargs):
        attempts.append(segment_id)
        return real(tx, segment_id, *args, **kwargs)

    monkeypatch.setattr(pump, 'move_in_transaction', move)
    return attempts


def test_privacy_blocked_rows_leave_the_scan_on_the_first_pass(store, monkeypatch):
    # #27881, the lasting fix: a refused move takes the row out of the scan through the fence-exempt
    # overflow_due_at-only defer, so the next pass retries none of them.
    blocked = blocked_head(store)
    gpu_unit(store, 'behind', OWNERS[0], enqueued_at=NOW - ENTER - 10)
    before = {segment: deepcopy(store.get('jobs', segment)) for segment in blocked}
    first = run(store, Outbox(), health(limits={'modulate': 4}), vendors=('modulate',))
    assert (first.scanned, first.settled, first.moved, first.deferred) == (len(blocked) + 1, 0, 1, len(blocked))
    assert store.get('jobs', 'behind')['state'] == PENDING
    for segment in blocked:
        # Still ready, unattempted and stamped on the GPU ring: nothing but the due clock changed.
        assert store.get('jobs', segment) == {**before[segment], 'overflow_due_at': NOW + 900}

    gpu_unit(store, 'next', OWNERS[0], enqueued_at=NOW - ENTER - 5)
    attempts = spy_moves(store, monkeypatch)
    second = run(store, Outbox(), health(limits={'modulate': 4}), now=NOW + 5, vendors=('modulate',))
    assert (second.scanned, second.moved, second.deferred) == (1, 1, 0)
    assert attempts == ['next']  # zero failing transactions for the blocked rows

    # At the defer's end they are read once more; still blocked, they leave again for another window.
    attempts.clear()
    third = run(store, Outbox(), health(), now=NOW + 900, vendors=('modulate',))
    assert (third.moved, third.deferred) == (0, len(blocked))
    assert sorted(attempts) == blocked
    assert {store.get('jobs', segment)['overflow_due_at'] for segment in blocked} == {NOW + 1800}


def test_privacy_blocked_rows_that_cannot_move_leave_the_scan_too(store):
    # The settle is a job write the fence refuses as well (here the owner is outside the cohort now).
    blocked = blocked_head(store)
    gpu_unit(store, 'behind', OWNERS[0], enqueued_at=NOW - ENTER - 10)
    result = run(store, Outbox(), health(), vendors=('modulate',), in_cohort=lambda job: job['owner_id'] != OWNERS[1])
    assert (result.scanned, result.settled, result.moved, result.deferred) == (len(blocked) + 1, 0, 1, len(blocked))
    assert all(store.get('jobs', segment)['overflow_due_at'] == NOW + 900 for segment in blocked)
    assert all('overflow_language' in store.get('jobs', segment) for segment in blocked)


@pytest.mark.parametrize('error', [RuntimeError('transient'), Aborted('contention'), DeadlineExceeded('slow')])
def test_only_a_privacy_refusal_is_deferred(store, monkeypatch, error):
    gpu_unit(store, 'mover', OWNERS[0], enqueued_at=NOW - ENTER - 100)
    gpu_unit(store, 'settler', OWNERS[1], enqueued_at=NOW - ENTER - 100)

    def fails(*args, **kwargs):
        raise error

    monkeypatch.setattr(pump, 'move_in_transaction', fails)
    monkeypatch.setattr(pump, 'settle_in_transaction', fails)
    defer = Mock(return_value=True)
    monkeypatch.setattr(store, 'defer_privacy_blocked_overflow', defer)
    before = {segment: deepcopy(store.get('jobs', segment)) for segment in ('mover', 'settler')}
    result = run(store, Outbox(), health(), in_cohort=lambda job: job['segment_id'] == 'mover')
    assert (result.moved, result.settled, result.deferred) == (0, 0, 0)
    defer.assert_not_called()
    assert {segment: store.get('jobs', segment) for segment in before} == before


def test_a_refusal_the_fence_recheck_does_not_confirm_changes_nothing(store, monkeypatch):
    # The defer rechecks the fence in its own transaction: an owner it does not block is never written.
    gpu_unit(store, 'u', OWNERS[0], enqueued_at=NOW - ENTER - 100)
    before = deepcopy(store.get('jobs', 'u'))

    def refused(*args, **kwargs):
        raise BatchPrivacyBlocked(BatchPrivacyReason.RECORDING_PRIVACY_CHANGED.value)

    monkeypatch.setattr(pump, 'move_in_transaction', refused)
    result = run(store, Outbox(), health())
    assert (result.moved, result.deferred) == (0, 0)
    assert store.get('jobs', 'u') == before


def test_a_failed_defer_leaves_the_row_and_the_pass_goes_on(store, monkeypatch):
    blocked = blocked_head(store, 3)
    gpu_unit(store, 'behind', OWNERS[0], enqueued_at=NOW - ENTER - 10)
    monkeypatch.setattr(store, 'defer_privacy_blocked_overflow', Mock(side_effect=Aborted('contention')))
    result = run(store, Outbox(), health(), vendors=('modulate',))
    assert (result.moved, result.deferred) == (1, 0)
    assert all(store.get('jobs', segment)['overflow_due_at'] == NOW - 5000 for segment in blocked)


def test_the_move_rechecks_the_cohort_on_its_own_read(store):
    # The scan saw the owner inside the cohort; the transaction's fresh read no longer does.
    gpu_unit(store, 'u', OWNERS[0], enqueued_at=NOW - ENTER - 100)
    answers = iter([True, False])
    h = health(limits={'modulate': 1})
    result = run(store, Outbox(), h, vendors=('modulate',), in_cohort=lambda job: next(answers, False))
    assert (result.moved, result.settled) == (0, 1)
    job = store.get('jobs', 'u')
    assert job['state'] == 'ready' and 'overflow_due_at' not in job  # stays the GPU's, out of the scan
    assert h.free_slots('modulate') == 1


def test_kill_switch_no_slots_or_no_vendor_reads_nothing(store, monkeypatch):
    gpu_unit(store, 'u', OWNERS[0], enqueued_at=NOW - ENTER - 100)
    assert run(store, Outbox(), health(limits={'modulate': 1, 'soniox': 1}), vendors=()).moved == 0
    full = health(limits={'modulate': 1, 'soniox': 1})
    full.reserve_slot('modulate', 'other'), full.reserve_slot('soniox', 'other')
    assert run(store, Outbox(), full).scanned == 0  # no free slot: no Firestore read at all
    monkeypatch.setenv('BATCH_VENDOR_OVERFLOW_ENABLED', 'false')
    assert run(store, Outbox(), health()).scanned == 0
    assert store.get('jobs', 'u')['state'] == 'ready'


@pytest.mark.parametrize('make', [lambda: vh.MemoryStore(), lambda: vh.RedisStore(fakeredis.FakeRedis())])
def test_an_overlapping_pass_never_frees_the_slot_a_running_call_holds(store, monkeypatch, make):
    # Two pump passes overlap (one ran past the 5 s token) and both scanned unit u while it was ready.
    gpu_unit(store, 'u', OWNERS[0], enqueued_at=NOW - ENTER - 100)
    stale = [dict(store.get('jobs', 'u'))]  # the losing pass's scan, read before the winner's commit
    gpu_unit(store, 'v', OWNERS[1], enqueued_at=NOW - ENTER - 50)
    h = health(shared=make(), limits={'modulate': 1})
    assert run(store, Outbox(), h, vendors=('modulate',)).moved == 1  # the winner moves u
    assert store.get('jobs', 'u')['state'] == PENDING
    assert h.acquire_slot('modulate', 'u', adopt=True)  # the provider delivery adopts u's slot and starts its call
    monkeypatch.setattr(store, 'aged_ready', lambda now, limit: [dict(row) for row in stale])
    loser = run(store, Outbox(), h, vendors=('modulate',))  # the losing pass rolls back after that
    assert loser.moved == 0
    assert h.free_slots('modulate') == 0  # u's running call still holds the only slot
    assert h.reserve_slot('modulate', 'v') is None  # so v still waits at a limit of one
    assert store.get('jobs', 'v')['state'] == 'ready'


@pytest.mark.parametrize('make', [lambda: vh.MemoryStore(), lambda: vh.RedisStore(fakeredis.FakeRedis())])
def test_a_stale_rollback_never_deletes_a_successors_slot(store, monkeypatch, make):
    # Pass A reserves u, then stalls past the 600 s lease. Pass B reserves u afresh, moves it, and
    # the provider adopts the slot. A resumes, its move CAS fails, and its rollback must not free B's slot.
    gpu_unit(store, 'u', OWNERS[0], enqueued_at=NOW - ENTER - 100)
    gpu_unit(store, 'v', OWNERS[1], enqueued_at=NOW - ENTER - 50)
    clock = Clock(NOW)
    h = health(clock, shared=make(), limits={'modulate': 1})
    real_run = store.run
    later = NOW + vh.SLOT_LEASE_SECONDS + 1

    def stalled(fn):
        monkeypatch.setattr(store, 'run', real_run)
        clock.now = later  # A's reservation has lapsed
        assert run(store, Outbox(), h, now=later, vendors=('modulate',)).moved == 1  # B moves u
        assert h.acquire_slot('modulate', 'u', adopt=True)  # the provider adopts B's slot and starts its call
        return real_run(fn)  # A's move: u is no longer ready, so the CAS fails

    monkeypatch.setattr(store, 'run', stalled)
    assert run(store, Outbox(), h, vendors=('modulate',)).moved == 0  # pass A
    assert store.get('jobs', 'u')['state'] == PENDING
    assert h.free_slots('modulate') == 0  # B's live slot survived A's rollback
    assert h.reserve_slot('modulate', 'v') is None and store.get('jobs', 'v')['state'] == 'ready'


@pytest.mark.parametrize('make', [lambda: vh.MemoryStore(), lambda: vh.RedisStore(fakeredis.FakeRedis())])
def test_release_if_removes_only_the_matching_lease(make):
    slots = make()
    assert slots.take_slot('modulate', 'u', 100.1, 1, fresh=True)
    lease = 100.1 + vh.SLOT_LEASE_SECONDS
    slots.release_slot_if('modulate', 'u', lease + 1.0)
    assert slots.slots_in_use('modulate', 101.0) == 1  # another lease: kept
    slots.release_slot_if('modulate', 'u', lease)
    assert slots.slots_in_use('modulate', 101.0) == 0


def test_a_failed_move_gives_its_slot_back(store, monkeypatch):
    gpu_unit(store, 'u', OWNERS[0], enqueued_at=NOW - ENTER - 100)
    h = health(limits={'modulate': 1})

    def boom(*args, **kwargs):
        raise RuntimeError('synthetic transaction failure')

    monkeypatch.setattr(pump, 'unlink_ready_in_transaction', boom)
    assert run(store, Outbox(), h, vendors=('modulate',)).moved == 0
    assert h.free_slots('modulate') == 1 and store.get('jobs', 'u')['state'] == 'ready'


def test_a_moved_unit_runs_on_its_reserved_slot_and_gives_it_back(store):
    gpu_unit(store, 'u', OWNERS[0], enqueued_at=NOW - ENTER - 100)
    h = health(limits={'modulate': 1})
    assert run(store, Outbox(), h, vendors=('modulate',)).moved == 1
    calls = []

    class Artifacts:
        results = {}

        def fetch_audio(self, item):
            return b'synthetic-only'

        def persist_recovery_result(self, item, payload, token):
            uri = f'gs://synthetic/results/{item.segment_id}/{token}.enc'
            self.results[uri] = payload
            return uri

    def vendor(item, language, inspected, *, service):
        calls.append((service, language, h.free_slots('modulate')))
        return {
            'audio_seconds': inspected[1],
            'speech_seconds': 2.5,
            'speech_spans': inspected[2],
            'words': [{'word': 'synthetic', 'timestamp': [0.5, 1.0], 'speaker': 'SPEAKER_00'}],
            'diarization': {'turns': []},
            'words_provider': service,
            'language': 'en',
            'recovery_version': 1,
        }

    spans = [{'start': 0.5, 'end': 3.0}]
    stage = ProviderSttStage(
        store,
        Artifacts(),
        stt=vendor,
        allowed=lambda *_: True,
        inspect=lambda item, audio: (b'\0\0' * 16000 * 30, 30.0, spans),
        clock=Clock(NOW + 5),
        health=h,
        armed=lambda: True,
    )
    outcome = stage.run('u')
    assert (outcome.outcome, outcome.reason) == ('done', 'processed')
    assert calls == [('modulate', 'en', 0)]  # the pump's slot is the call's slot: no second take
    assert h.free_slots('modulate') == 1  # released at settle
    assert store.get('jobs', 'u')['state'] == 'result_ready'


# --- in-flight slots ---------------------------------------------------------------------------------


@pytest.mark.parametrize('make', [lambda: vh.MemoryStore(), lambda: vh.RedisStore(fakeredis.FakeRedis())])
def test_slots_bound_renew_release_and_lapse(make):
    store = make()
    assert store.take_slot('modulate', 'a', 100.0, 2)
    b = store.take_slot('modulate', 'b', 100.0, 2)
    assert b is not None
    assert not store.take_slot('modulate', 'c', 100.0, 2)
    assert store.take_slot('modulate', 'a', 101.0, 2)  # the holder renews; nothing is counted twice
    assert not store.take_slot('modulate', 'a', 101.0, 2, fresh=True)  # but a fresh take never adopts it
    assert store.slots_in_use('modulate', 101.0) == 2 and store.slots_in_use('soniox', 101.0) == 0
    store.release_slot_if('modulate', 'b', b)
    assert store.take_slot('modulate', 'c', 102.0, 2)
    # A holder that died gives its slot back at the lease.
    later = 101.5 + vh.SLOT_LEASE_SECONDS  # a (renewed at 101) has lapsed; c (taken at 102) has not
    assert store.slots_in_use('modulate', later) == 1
    assert store.take_slot('modulate', 'd', later, 2)


def test_slots_are_fleet_wide_across_pods():
    server = fakeredis.FakeServer()
    pods = [health(shared=vh.RedisStore(fakeredis.FakeRedis(server=server)), limits={'soniox': 2}) for _ in range(3)]
    taken = [pod.reserve_slot('soniox', f'unit-{i}') is not None for i, pod in enumerate(pods)]
    assert taken == [True, True, False]
    assert [pod.free_slots('soniox') for pod in pods] == [0, 0, 0]


def test_slots_fail_closed_without_shared_state_and_open_with_the_kill_switch():
    class Broken(vh.MemoryStore):
        def take_slot(self, *args, **kwargs):
            raise ConnectionError('synthetic redis outage')

        def slots_in_use(self, *args):
            raise ConnectionError('synthetic redis outage')

    broken = health(shared=Broken())
    assert broken.reserve_slot('modulate', 'u') is None and broken.free_slots('modulate') == 0
    off = health(shared=Broken(), enabled=False)
    assert off.reserve_slot('modulate', 'u') == vh.NO_LEASE and off.free_slots('modulate') == 0  # no pump when off
    assert health().reserve_slot('gpu', 'u') == vh.NO_LEASE


def test_default_and_configured_limits(monkeypatch):
    assert health_config.in_flight_limit('modulate', health_config.Thresholds()) == 16
    assert health_config.in_flight_limit('soniox', health_config.Thresholds()) == 6
    monkeypatch.setenv(health_config.THRESHOLDS_ENV, json.dumps({'vendors': {'soniox': {'max_in_flight': 3}}}))
    settings = health_config.settings()
    assert health_config.in_flight_limit('soniox', settings.for_vendor('soniox')) == 3
    assert health_config.in_flight_limit('modulate', settings.for_vendor('modulate')) == 16
    with pytest.raises(health_config.ThresholdsInvalid):
        health_config.parse_settings({'vendors': {'soniox': {'max_in_flight': 0}}})


# --- the provider stage waits for a slot ---------------------------------------------------------


class SlotHealth:
    def __init__(self, full=()):
        self.full, self.reserved, self.released = set(full), [], []

    def allows(self, service):
        return True, VendorHealthReason.HEALTHY

    def acquire_slot(self, service, member, **kwargs):
        return None if service in self.full else 1.0

    def release_reservation(self, service, member, lease):
        self.released.append(service)

    def reserve(self, service, seconds):
        self.reserved.append(service)
        return True, VendorHealthReason.HEALTHY


def _stage(store, h, now=NOW):
    return ProviderSttStage(store, None, health=h, clock=Clock(now), armed=lambda: True)


def test_all_vendors_full_waits_pending_without_hold_or_cap_spend(store):
    gpu_unit(store, 'u', OWNERS[0], enqueued_at=NOW - ENTER - 100)
    run(store, Outbox(), health())
    h = SlotHealth(full={'modulate', 'soniox'})
    job = store.get('jobs', 'u')
    outcome = _stage(store, h)._healthy('u', job, ['modulate', 'soniox'], {})
    assert (outcome.outcome, outcome.reason) == ('deferred', 'not_due')
    assert NOW + SLOT_RETRY_SECONDS <= outcome.available_at <= NOW + 2 * SLOT_RETRY_SECONDS
    assert h.reserved == [] and store.get('jobs', 'u')['state'] == PENDING  # never held, never capped


def test_a_full_vendor_passes_to_the_next_one_with_a_slot(store):
    gpu_unit(store, 'u', OWNERS[0], enqueued_at=NOW - ENTER - 100)
    h = SlotHealth(full={'modulate'})
    assert _stage(store, h)._healthy('u', store.get('jobs', 'u'), ['modulate', 'soniox'], {}) == 'soniox'
    assert h.reserved == ['soniox']


class NoAudio:
    def fetch_audio(self, item):
        raise AssertionError('a unit waiting for a slot must not read its audio')


class Audio:
    def fetch_audio(self, item):
        return b'synthetic'

    def recover_result(self, item, token):
        return None


def overflow_stage(store, clock, shared, artifacts, **kwargs):
    gpu_unit(store, 'u', OWNERS[0], enqueued_at=NOW - ENTER - 100)
    h = health(clock, shared=shared, limits={'modulate': 1})
    assert run(store, Outbox(), h, vendors=('modulate',)).moved == 1
    stage = ProviderSttStage(
        store,
        artifacts,
        health=h,
        allowed=lambda *_: True,
        clock=clock,
        armed=lambda: False,
        inspect=lambda *_: (b'synthetic', 30.0, [{'start': 0.0, 'end': 20.0}]),
        **kwargs,
    )
    return h, stage


async def run_inline(fn, *args):
    return fn(*args)


@pytest.mark.asyncio
@pytest.mark.parametrize('driver', ['sync', 'async'])
@pytest.mark.parametrize(
    'reason,quarantine_fails,expected',
    [
        (BatchPrivacyReason.CONVERSATION_DELETED, False, ('discarded', 'privacy_blocked')),
        (BatchPrivacyReason.CONVERSATION_REDIRECT_CYCLE, False, ('deferred', 'not_due')),
        (BatchPrivacyReason.CONVERSATION_DELETED, True, ('retry', 'dependency_warming')),
    ],
)
async def test_fetch_privacy_exit_releases_acquired_slot(
    store, monkeypatch, driver, reason, quarantine_fails, expected
):
    fetched = []
    calls = []

    class FencedAudio:
        def fetch_audio(self, item):
            fetched.append(item.segment_id)
            assert h.free_slots('modulate') == 0
            raise BatchPrivacyBlocked(reason)

    def quarantine(*_):
        if quarantine_fails:
            raise RuntimeError('synthetic quarantine failure')

    monkeypatch.setattr(store, 'quarantine_fenced', quarantine)
    h, stage = overflow_stage(store, Clock(), vh.MemoryStore(), FencedAudio(), stt=lambda *a, **k: calls.append(a))
    outcome = stage.run('u') if driver == 'sync' else await stage.run_async('u', run_inline)
    assert (outcome.outcome, outcome.reason) == expected
    assert fetched == ['u'] and calls == []
    assert 'provider_intent' not in store.get('jobs', 'u')
    assert h.reserve_slot('modulate', 'next') is not None


@pytest.mark.parametrize('make', [lambda: vh.MemoryStore(), lambda: vh.RedisStore(fakeredis.FakeRedis())])
def test_late_prepare_cleanup_does_not_release_a_successor(store, make):
    clock = Clock()

    class FencedAudio:
        def fetch_audio(self, item):
            clock.now += vh.SLOT_LEASE_SECONDS + 1
            assert h.reserve_slot('modulate', 'u') is not None
            raise BatchPrivacyBlocked(BatchPrivacyReason.CONVERSATION_REDIRECT_CYCLE)

    h, stage = overflow_stage(store, clock, make(), FencedAudio())
    assert stage.run('u').outcome == 'deferred'
    assert h.reserve_slot('modulate', 'next') is None


@pytest.mark.parametrize('make', [lambda: vh.MemoryStore(), lambda: vh.RedisStore(fakeredis.FakeRedis())])
def test_same_clock_adoption_and_renewal_fence_the_previous_owner(make):
    h = health(shared=make(), limits={'modulate': 1})
    pump_lease = h.reserve_slot('modulate', 'u')
    provider_lease = h.acquire_slot('modulate', 'u', adopt=True)
    assert pump_lease is not None and provider_lease is not None and pump_lease != provider_lease
    assert h.acquire_slot('modulate', 'u', expected_lease=pump_lease) is None
    renewed = h.acquire_slot('modulate', 'u', expected_lease=provider_lease)
    assert renewed is not None and renewed != provider_lease
    h.release_reservation('modulate', 'u', pump_lease)
    h.release_reservation('modulate', 'u', provider_lease)
    assert h.reserve_slot('modulate', 'next') is None
    h.release_reservation('modulate', 'u', renewed)
    assert h.reserve_slot('modulate', 'next') is not None


@pytest.mark.asyncio
async def test_cancelled_waiter_releases_plan_returned_by_executor(store):
    prepared = asyncio.Event()
    return_prepared = asyncio.Event()
    releasing = asyncio.Event()
    allow_release = asyncio.Event()
    calls = []
    h, stage = overflow_stage(store, Clock(), vh.MemoryStore(), Audio(), stt=lambda *a, **k: calls.append(a))

    async def run_sync(fn, *args):
        if fn == stage._release_call_slot:
            releasing.set()
            await allow_release.wait()
        result = fn(*args)
        if stage._prepare in args:
            prepared.set()
            await return_prepared.wait()
        return result

    delivery = asyncio.create_task(stage.run_async('u', run_sync))
    try:
        await asyncio.wait_for(prepared.wait(), timeout=5)
        delivery.cancel()
        return_prepared.set()
        await asyncio.wait_for(releasing.wait(), timeout=5)
        delivery.cancel()
        await asyncio.sleep(0)
        assert not delivery.done()
        assert h.reserve_slot('modulate', 'next') is None
    finally:
        return_prepared.set()
        allow_release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(delivery, timeout=5)
    assert calls == [] and h.reserve_slot('modulate', 'next') is not None


@pytest.mark.asyncio
async def test_duplicate_and_cancellation_leave_slot_while_vendor_unwinds(store):
    entered = asyncio.Event()
    finish = asyncio.Event()
    calls = []

    async def vendor(*args, **kwargs):
        calls.append(kwargs['service'])
        entered.set()
        await finish.wait()

    h, stage = overflow_stage(store, Clock(), vh.MemoryStore(), Audio(), stt_async=vendor)
    delivery = asyncio.create_task(stage.run_async('u', run_inline))
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        duplicate = await stage.run_async('u', run_inline)
        assert (duplicate.outcome, duplicate.reason) == ('deferred', 'lease_held')
        delivery.cancel()
        await asyncio.sleep(0)
        assert not delivery.done()
        assert calls == ['modulate'] and h.reserve_slot('modulate', 'next') is None
    finally:
        finish.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(delivery, timeout=5)
    assert h.reserve_slot('modulate', 'next') is not None


@pytest.mark.parametrize('armed', [True, False], ids=['armed', 'unarmed'])
def test_a_unit_with_no_free_slot_waits_before_reading_its_audio(store, armed):
    # Every delivery that would call a vendor needs its slot, armed routing or not, and a slot wait
    # costs no download, decode or inspection.
    gpu_unit(store, 'u', OWNERS[0], enqueued_at=NOW - ENTER - 100)
    h = health(limits={'modulate': 1, 'soniox': 1})
    assert run(store, Outbox(), h, vendors=('modulate',)).moved == 1
    # Let the pump lease expire, then occupy both slots with unrelated work.
    h.clock.now += vh.SLOT_LEASE_SECONDS
    assert h.reserve_slot('modulate', 'other') and h.reserve_slot('soniox', 'other')
    stage = ProviderSttStage(
        store, NoAudio(), allowed=lambda *_: True, health=h, clock=Clock(NOW + 5), armed=lambda: armed
    )
    outcome = stage.run('u')
    assert (outcome.outcome, outcome.reason) == ('deferred', 'not_due')
    assert NOW + 5 + SLOT_RETRY_SECONDS <= outcome.available_at <= NOW + 5 + 2 * SLOT_RETRY_SECONDS
    assert store.get('jobs', 'u')['state'] == PENDING and 'provider_intent' not in store.get('jobs', 'u')


def test_a_unit_that_left_the_stage_leaves_unowned_reservation_to_expire(store):
    gpu_unit(store, 'u', OWNERS[0], enqueued_at=NOW - ENTER - 100)
    h = health(limits={'modulate': 1})
    assert run(store, Outbox(), h, vendors=('modulate',)).moved == 1 and h.free_slots('modulate') == 0
    store.run(lambda tx: tx.put('jobs', 'u', {**tx.get('jobs', 'u'), 'state': 'committed'}))  # purged or settled
    outcome = ProviderSttStage(store, NoAudio(), health=h, clock=Clock(NOW + 5)).run('u')
    assert (outcome.outcome, outcome.reason) == ('done', 'superseded')
    assert h.free_slots('modulate') == 0
    h.clock.now += vh.SLOT_LEASE_SECONDS
    assert h.free_slots('modulate') == 1


def test_serving_slots_fail_closed_without_a_shared_store():
    serving = vh.VendorHealthService(shared=None, fleet_slots=True, background=False)
    assert serving.reserve_slot('modulate', 'u') is None and serving.free_slots('modulate') == 0
    assert vh.VendorHealthService(shared=None, background=False).reserve_slot('modulate', 'u') is not None


def test_a_serving_service_without_redis_grants_no_slot_or_pump_token(monkeypatch):
    # Redis client creation fails on two pods: neither may grant slots or pace the pump locally.
    from database import redis_connection

    def unavailable(*args, **kwargs):
        raise ConnectionError('synthetic redis configuration failure')

    monkeypatch.setattr(redis_connection, 'create_bounded_redis_client', unavailable)
    pods = []
    for _ in range(2):
        monkeypatch.setattr(vh, '_service', None)
        pods.append(vh.get_vendor_health())
    assert pods[0] is not pods[1] and all(pod.shared is None for pod in pods)
    for pod in pods:
        assert pod.reserve_slot('modulate', 'u') is None and pod.free_slots('modulate') == 0
        assert pod.try_overflow_pump(pump.PUMP_INTERVAL_SECONDS) is False


def test_a_cap_refusal_gives_the_slot_back(store):
    class Capped(SlotHealth):
        def reserve(self, service, seconds):
            return False, VendorHealthReason.DAILY_CAP_REACHED

    gpu_unit(store, 'u', OWNERS[0], enqueued_at=NOW - ENTER - 100)
    run(store, Outbox(), health())
    h = Capped()
    outcome = _stage(store, h)._healthy('u', store.get('jobs', 'u'), ['modulate'], {})
    assert outcome.outcome == 'deferred' and store.get('jobs', 'u')['state'] == 'vendor_held'
    assert 'modulate' in h.released


# --- the length-aware breaker ------------------------------------------------------------------------


@pytest.mark.parametrize(
    'latency,audio,degraded,open_',
    [
        (35.0, 27.0, False, False),  # a 27 s unit is slow past 30 + 15 * 0.45 = 36.75 s
        (40.0, 27.0, True, False),
        (150.0, 27.0, True, True),  # open past 120 + 60 * 0.45 = 147 s
        (170.0, 600.0, False, False),  # a 10-minute unit: 180 s and 720 s
        (200.0, 600.0, True, False),
        (730.0, 600.0, True, True),
        (35.0, None, True, False),  # unknown length: the flat bounds
        (35.0, 0.0, True, False),
    ],
)
def test_latency_bounds_grow_with_audio_length(latency, audio, degraded, open_):
    fields = vh.increments(VendorAttemptOutcome.OK, latency, health_config.Thresholds(), audio)
    assert bool(fields.get('slow_degraded')) is degraded and bool(fields.get('slow_open')) is open_


def test_the_stage_feeds_the_unit_length_to_the_breaker():
    seen = []

    class Recorder:
        def allows(self, service):
            return True, VendorHealthReason.HEALTHY

        def record_attempt(self, service, outcome, *, latency_seconds=None, audio_seconds=None):
            seen.append((service, latency_seconds, audio_seconds))

    stage = ProviderSttStage(None, None, health=Recorder(), armed=lambda: True)
    stage._record_attempt('modulate', VendorAttemptOutcome.OK, 40.0, 600.0)
    assert seen == [('modulate', 40.0, 600.0)]


def test_per_audio_minute_bounds_are_validated():
    with pytest.raises(health_config.ThresholdsInvalid):
        health_config.parse_settings({'latency_open_per_audio_min_s': 1.0, 'latency_degraded_per_audio_min_s': 2.0})
    settings = health_config.parse_settings({'vendors': {'modulate': {'latency_degraded_per_audio_min_s': 20}}})
    assert settings.for_vendor('modulate').latency_degraded_per_audio_min_s == 20.0


@pytest.mark.parametrize('priority', [Priority.BACKLOG, Priority.DEEP])
def test_idle_release_never_buys_an_overflow_slot(store, priority):
    gpu_unit(store, 'idle', OWNERS[0], enqueued_at=NOW - ENTER - 100, priority=Priority.DEEP)

    def stage_idle_job(tx):
        job = tx.get('jobs', 'idle')
        job['priority'] = priority
        if priority == Priority.DEEP:
            job['idle_backlog'] = {'period': '2026-11'}
        tx.put('jobs', 'idle', job)

    store.run(stage_idle_job)
    outbox = Outbox()
    result = run(store, outbox, health(), in_cohort=lambda _: pytest.fail('idle job reached vendor selection'))
    assert result.settled == 1 and result.moved == 0
    assert not outbox.enqueued
    assert 'overflow_due_at' not in store.get('jobs', 'idle')
