"""GPU-capacity overflow: admission stamps; the legacy capacity fallback keeps its FRESH saturation sampler."""

import copy
from functools import partial
import json
from types import SimpleNamespace

import pytest

from config.batch_pipeline import Priority
from config.batch_pipeline_vendor_overflow import overflow_priorities, thresholds
from config.policy import BatchUnitPolicy
from database import batch_pipeline_store as bps
from tests.unit.test_batch_language_eligibility import admitted, upload
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from utils.batch_pipeline import intake_support
from utils.batch_pipeline import gpu_overflow, intake
from utils.batch_pipeline import route_selection as rs
from utils.batch_pipeline import vendor_route_contracts as c
from utils.batch_pipeline import vendor_route_metrics as m
from utils.batch_pipeline.provider_stt_admission import PENDING as PROVIDER_PENDING
from utils.sync.lanes import SyncLane
from utils.sync.legacy_dark import LegacySyncMode
from utils.observability.reasons import VendorHealthReason, VendorRouteReason as Reason

SUPPORTED = 'en'
UNSUPPORTED = 'ja'
UID = 'synthetic-owner-1'


def _route(price, *, failover_only=False):
    return {
        'price_usd_per_audio_hour': price,
        'daily_audio_hours_cap': None,
        'monthly_budget_usd': None,
        'failover_only': failover_only,
        'speaker_turns': 'discard',
    }


def _option(route):
    return {'route': route, 'quality_tier': 'accepted', 'quality_source': 'legacy_parity'}


# The Monday overflow table shape: GPU first where Parakeet serves, Modulate next, Soniox failover.
TABLE = {
    'schema_version': 1,
    'table_version': 'overflow-t1',
    'selection': 'ordered',
    'gpu_floor_percent': 0.0,
    'routes': {
        'gpu': _route(0.001),
        'modulate': _route(0.0434),
        'soniox': _route(0.1134, failover_only=True),
    },
    'rows': [
        {'language_class': 'gpu_supported', 'options': [_option('gpu'), _option('modulate'), _option('soniox')]},
        {'language_class': '*', 'options': [_option('modulate'), _option('soniox')]},
    ],
}


class Health:
    def __init__(self, down=()):
        self.down = set(down)

    def allows(self, service):
        if service in self.down:
            return False, VendorHealthReason.BREAKER_OPEN
        return True, VendorHealthReason.HEALTHY


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for name in (*c.FLAGS, 'BATCH_LEGACY_CAPACITY_FALLBACK_ENABLED'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(rs, '_tables', rs._TableCache())
    monkeypatch.setattr(rs, '_health', c.AlwaysHealthy())
    monkeypatch.setattr(gpu_overflow, '_overflows', {})


def _cohort(monkeypatch, table=TABLE):
    monkeypatch.setenv('BATCH_VENDOR_ROUTING_PERCENT', '100')
    monkeypatch.setenv('BATCH_VENDOR_ROUTE_TABLE', json.dumps(table))


def _select(language, *, uid=UID, eligible=True):
    return rs.select_route(language, byok=False, uid=uid, batch_percent=100.0, vendor_eligible=eligible)


# --- selection and the admission stamp (SCA-5986) --------------------------------------------------


def test_a_capable_unit_always_starts_on_gpu_and_is_stamped_for_overflow(monkeypatch):
    _cohort(monkeypatch)
    decision = _select(SUPPORTED)
    assert (decision.selected, decision.reason) == ('gpu', Reason.ORDERED)
    assert decision.route.stt_route == 'parakeet'
    assert rs.overflow_language(decision, SUPPORTED) == 'en'
    assert rs.overflow_vendors(SUPPORTED) == ('modulate',)  # Soniox is failover-only in this table


def test_the_stamp_and_vendors_skip_failover_only_and_unhealthy_vendors(monkeypatch):
    _cohort(monkeypatch)
    monkeypatch.setattr(rs, '_health', Health(down={'modulate'}))
    decision = _select(SUPPORTED)
    # Health is read when the unit has waited, not at admission: the stamp stays.
    assert rs.overflow_language(decision, SUPPORTED) == 'en'
    assert rs.overflow_vendors(SUPPORTED) == ()  # no healthy primary vendor: the unit waits for GPU
    table = copy.deepcopy(TABLE)
    table['table_version'] = 'overflow-soniox-only'
    table['rows'][0]['options'] = [_option('gpu'), _option('soniox')]  # Soniox is failover-only
    _cohort(monkeypatch, table)
    decision = _select(SUPPORTED)
    assert decision.table_version == 'overflow-soniox-only'
    assert rs.overflow_language(decision, SUPPORTED) is None


def test_floor_share_and_unsupported_languages_are_never_stamped(monkeypatch):
    _cohort(monkeypatch, {**copy.deepcopy(TABLE), 'gpu_floor_percent': 100.0})
    decision = _select(SUPPORTED)
    assert decision.reason is Reason.GPU_FLOOR and rs.overflow_language(decision, SUPPORTED) is None
    _cohort(monkeypatch)
    decision = _select(UNSUPPORTED)
    assert decision.selected == 'modulate' and rs.overflow_language(decision, UNSUPPORTED) is None


def test_no_stamp_outside_the_cohort_with_legacy_on_or_the_kill_switch(monkeypatch):
    monkeypatch.setenv('BATCH_VENDOR_ROUTE_TABLE', json.dumps(TABLE))
    decision = _select(SUPPORTED)
    assert decision.reason is Reason.NOT_IN_COHORT and rs.overflow_language(decision, SUPPORTED) is None
    _cohort(monkeypatch)
    decision = _select(SUPPORTED, eligible=False)
    assert decision.reason is Reason.NOT_IN_COHORT and rs.overflow_language(decision, SUPPORTED) is None
    monkeypatch.setenv('BATCH_VENDOR_ROUTING_ENABLED', 'false')
    decision = _select(SUPPORTED)
    assert decision.reason is Reason.KILL_SWITCH and rs.overflow_language(decision, SUPPORTED) is None


def test_the_builtin_table_never_stamps_or_names_an_overflow_vendor(monkeypatch):
    # An unset or unusable table serves today's routing: Modulate only where Parakeet cannot serve.
    _cohort(monkeypatch)
    monkeypatch.setattr(rs, 'current_table', lambda: (c.BUILTIN_TABLE, c.VendorRouteTableOutcome.BUILTIN))
    decision = _select(SUPPORTED)
    assert decision.selected == 'gpu' and decision.table_version == c.BUILTIN_TABLE.table_version
    assert rs.overflow_language(decision, SUPPORTED) is None
    assert rs.overflow_vendors(SUPPORTED) == ()


def test_cohort_is_rechecked_at_the_current_percent(monkeypatch):
    _cohort(monkeypatch)
    job = {'owner_id': UID, 'policy': {'batch_percent': 100.0}}
    assert rs.overflow_in_cohort(job) is True
    monkeypatch.setenv('BATCH_VENDOR_ROUTING_PERCENT', '0')  # a ramp rollback stops new moves
    assert rs.overflow_in_cohort(job) is False
    assert rs.overflow_in_cohort({'policy': {}}) is False  # malformed: never moves


@pytest.mark.parametrize(
    'raw,expected',
    [
        ('', {Priority.FRESH}),
        ('recent', {Priority.FRESH, Priority.RECENT}),
        (' FRESH, Deep ', {Priority.FRESH, Priority.DEEP}),
        ('fresh,recent,', {Priority.FRESH}),
        ('recent,unknown', {Priority.FRESH}),
        ('recent,backlog', {Priority.FRESH}),
    ],
)
def test_predecessor_priority_parser(monkeypatch, raw, expected):
    monkeypatch.setenv('BATCH_VENDOR_OVERFLOW_PRIORITIES', raw)
    assert overflow_priorities() == expected


@pytest.mark.parametrize(
    'saturated,healthy,in_cohort,floor,priority,enabled,expected_vendor,samples',
    [
        (True, True, True, 0, Priority.FRESH, True, 'modulate', 1),
        (True, True, True, 0, Priority.RECENT, True, 'modulate', 1),
        (False, True, True, 0, Priority.FRESH, True, 'none', 1),
        (True, False, True, 0, Priority.FRESH, True, 'none', 0),
        (True, True, False, 0, Priority.FRESH, True, 'none', 0),
        (True, True, True, 100, Priority.FRESH, True, 'none', 0),
        (True, True, True, 0, Priority.DEEP, True, 'none', 0),
        (True, True, True, 0, Priority.FRESH, False, 'none', 0),
    ],
)
def test_sync_predecessor_route_matrix(
    monkeypatch, saturated, healthy, in_cohort, floor, priority, enabled, expected_vendor, samples
):
    _cohort(monkeypatch, {**TABLE, 'gpu_floor_percent': floor})
    if not in_cohort:
        monkeypatch.setenv('BATCH_VENDOR_ROUTING_PERCENT', '0')
    monkeypatch.setenv('BATCH_VENDOR_OVERFLOW_PRIORITIES', 'fresh,recent')
    monkeypatch.setenv('BATCH_VENDOR_OVERFLOW_ENABLED', str(enabled).lower())
    monkeypatch.setattr(rs, '_health', Health(down=() if healthy else {'modulate'}))
    store, calls = MemoryStore(), []

    def backlog(sample_store, sample_priority):
        calls.append((sample_store, sample_priority))
        return saturated

    monkeypatch.setattr(gpu_overflow, 'saturated', backlog)
    route, provider, deferred = intake_support.select_intake_route(
        SUPPORTED,
        uid=UID,
        byok=False,
        policy=BatchUnitPolicy(batch_percent=100),
        mode=LegacySyncMode.DRAINING,
        vendor_table=True,
        store=store,
        priority=int(priority),
        sync_predecessor=True,
    )
    assert route.provider_service == expected_vendor
    assert provider is (expected_vendor != 'none')
    assert calls == [(store, int(priority))] * samples
    assert deferred is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'lane,recording_age_seconds,priority,sync_predecessor,saturated,expected_provider,expected_stamp',
    [
        (SyncLane.FRESH, 0, Priority.FRESH, True, True, True, False),
        (SyncLane.FRESH, 0, Priority.FRESH, True, False, False, False),
        (SyncLane.FRESH, 0, Priority.FRESH, False, True, False, True),
        pytest.param(SyncLane.FRESH, 750, Priority.RECENT, True, True, True, False, id='saturated-recent-fresh'),
        pytest.param(SyncLane.BACKFILL, 750, Priority.RECENT, True, True, False, True, id='saturated-recent-backfill'),
        pytest.param(SyncLane.BACKFILL, 86400, Priority.DEEP, True, True, False, False, id='idle-only-backfill'),
    ],
)
async def test_sync_predecessor_enqueue_boundary(
    monkeypatch, lane, recording_age_seconds, priority, sync_predecessor, saturated, expected_provider, expected_stamp
):
    _cohort(monkeypatch)
    monkeypatch.setenv('BATCH_VENDOR_OVERFLOW_PRIORITIES', 'fresh,recent')
    monkeypatch.setenv('BATCH_VENDOR_OVERFLOW_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_FRESH_GPU_PRIORITY_ENABLED', 'true')
    # upload() decodes one second starting at t=100.
    monkeypatch.setattr(
        intake, 'time', SimpleNamespace(time=lambda: 101 + recording_age_seconds, monotonic=intake.time.monotonic)
    )
    sampled_priorities = []

    def backlog(_store, sampled_priority):
        sampled_priorities.append(sampled_priority)
        return saturated

    monkeypatch.setattr(gpu_overflow, 'saturated', backlog)
    monkeypatch.setattr(intake, 'accept_upload', partial(intake.accept_upload, sync_predecessor=sync_predecessor))
    store, dispatches = MemoryStore(), []
    store.namespace = 'batch_pipeline_dev'
    admit = intake.admit

    def admit_staged_audio(store, items, *args, **kwargs):
        # The fixture stages synthetic bytes, so provide the reservation that its fake stager omits.
        from database.batch_pipeline_intake import artifact_id

        for item in items:
            store.rows['artifacts', artifact_id(item.segment_id, item.audio_uri)] = {
                'owner_id': item.owner_id,
                'privacy_generation': item.privacy_generation,
            }
        return admit(store, items, *args, **kwargs)

    monkeypatch.setattr(intake, 'admit', admit_staged_audio)

    def push_outbox(segment_id, uid, payload, ready_at, *, tx, now):
        dispatches.append((segment_id, payload, tx.get('jobs', segment_id)['state']))
        return SimpleNamespace(wake_token=None)

    async def fail_loud(error, *_):
        raise error

    monkeypatch.setattr(intake, '_upload_failure_response', fail_loud)
    monkeypatch.setattr(intake, 'outbox_for', lambda _: SimpleNamespace(enqueue=push_outbox))
    response, staged, _ = await upload(
        monkeypatch,
        user_language='en',
        single=True,
        mode='draining',
        batch_percent=100.0,
        stop_after_staging=False,
        store=store,
        lane=lane.value,
        recording_age_seconds=recording_age_seconds,
    )
    assert response.status_code == 202
    assert len(staged) == 1
    segment = staged[0].segment_id
    job = store.rows['jobs', segment]
    assert job['priority'] == int(priority)
    assert sampled_priorities == ([int(priority)] if sync_predecessor and lane is SyncLane.FRESH else [])
    assert job['state'] == (PROVIDER_PENDING if expected_provider else 'ready')
    assert job['requires_compute_admission'] is not expected_provider
    assert ('overflow_language' in job) is expected_stamp
    assert ('overflow_due_at' in job) is expected_stamp
    assert bool([key for key in store.rows if key[0] == 'queues']) is not expected_provider
    if expected_provider:
        assert job['stt_route']['provider_service'] == 'modulate'
        assert dispatches == [(segment, {'segment_id': segment}, PROVIDER_PENDING)]
    else:
        assert dispatches == []


# --- thresholds ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    'enter,expected',
    [
        (None, (1200.0, 600.0)),
        ('900', (900.0, 450.0)),  # exit is half of enter
        ('nan', (1200.0, 600.0)),
        ('5', (1200.0, 600.0)),  # out of range keeps the default
        ('999999', (1200.0, 600.0)),
    ],
)
def test_thresholds(monkeypatch, enter, expected):
    if enter is not None:
        monkeypatch.setenv('BATCH_VENDOR_OVERFLOW_ENTER_SECONDS', enter)
    assert thresholds() == expected


# --- the backlog signal ----------------------------------------------------------------------------

BUSY = 1000  # admissible fresh units waiting: above the default 300 gate


class Clock:
    def __init__(self):
        self.now = 10_000.0

    def __call__(self):
        return self.now


def _overflow(readings, clock):
    """GpuOverflow whose sample returns the next (age, waiting) reading synchronously; age None: empty."""
    samples = []

    def sample(now, cap):
        samples.append(now)
        reading = readings.pop(0)
        if isinstance(reading, Exception):
            raise reading
        age, waiting = reading
        return (None if age is None else now - age), waiting

    return GpuOverflow(sample, clock=clock, monotonic=clock, submit=lambda fn: fn()), samples


def _answers(overflow, clock, n):
    answers = []
    for _ in range(n):
        answers.append(overflow.saturated())
        clock.now += gpu_overflow.REFRESH_SECONDS
    return answers


GpuOverflow = gpu_overflow.GpuOverflow


def test_hysteresis_enters_at_enter_and_leaves_below_exit():
    clock = Clock()
    ages = [1199.0, 1200.0, 700.0, 600.0, 599.0, None]
    overflow, _ = _overflow([(age, BUSY) for age in ages], clock)
    assert _answers(overflow, clock, 6) == [False, True, True, True, False, False]
    assert m.GPU_OVERFLOW_ACTIVE.labels(priority='fresh')._value.get() == 0


@pytest.mark.parametrize(
    'enter,answers',
    [
        # Backlog age at each 30 s sample: 500, 700, 1200, 500, 350, 299.
        (None, [False, False, True, False, False, False]),  # default 1200: on at 1200, off below 600
        ('600', [False, True, True, True, True, False]),  # served 600: on at 600, off below 300
    ],
    ids=['default-1200', 'served-600'],
)
def test_the_served_ten_minutes_also_moves_the_saturation_sampler(monkeypatch, enter, answers):
    """The sampler behind the backend-sync FRESH-lane upload gate and the legacy capacity fallback
    reads the same setting: at 600 a class reads saturated from a 10-minute backlog (20 before) and
    stays so until the backlog is under 5 minutes (10 before). The 300-unit gate is unchanged."""
    if enter is not None:
        monkeypatch.setenv('BATCH_VENDOR_OVERFLOW_ENTER_SECONDS', enter)
    clock = Clock()
    ages = [500.0, 700.0, 1200.0, 500.0, 350.0, 299.0]
    overflow, _ = _overflow([(age, BUSY) for age in ages], clock)
    assert _answers(overflow, clock, 6) == answers
    quiet, _ = _overflow([(5000.0, 299)], Clock())  # fewer than 300 waiting: never saturated
    assert quiet.saturated() is False


def test_stuck_heads_are_not_a_backlog():
    # 11-01 18:01Z shape: 111 admissible fresh units, the oldest 42 h old, an idle ring.
    clock = Clock()
    overflow, _ = _overflow([(153_175.0, 111)] * 3, clock)
    assert _answers(overflow, clock, 3) == [False, False, False]


def test_saturation_ends_when_the_backlog_drains_below_half_the_gate():
    clock = Clock()
    overflow, _ = _overflow([(1500.0, 300), (1500.0, 150), (1500.0, 149)], clock)
    assert _answers(overflow, clock, 3) == [True, True, False]


def test_min_ready_units_is_tunable(monkeypatch):
    monkeypatch.setenv('BATCH_VENDOR_OVERFLOW_MIN_READY_UNITS', '50')
    clock = Clock()
    overflow, _ = _overflow([(1500.0, 111)], clock)
    assert overflow.saturated() is True


def test_one_read_per_refresh_window():
    clock = Clock()
    overflow, samples = _overflow([(1500.0, BUSY), (0.0, 0)], clock)
    assert [overflow.saturated() for _ in range(50)] == [True] * 50
    assert len(samples) == 1
    assert m.GPU_BACKLOG_AGE.labels(priority='fresh')._value.get() == 1500.0


def test_a_failed_read_answers_not_saturated():
    clock = Clock()
    overflow, _ = _overflow([(1500.0, BUSY), RuntimeError('firestore unavailable')], clock)
    assert overflow.saturated() is True
    clock.now += gpu_overflow.REFRESH_SECONDS
    assert overflow.saturated() is False


def test_an_unschedulable_read_answers_not_saturated():
    def refuse(fn):
        raise RuntimeError('executor shut down')

    overflow = GpuOverflow(lambda now, cap: (0.0, BUSY), submit=refuse)
    assert overflow.saturated() is False


def test_cold_process_answers_not_saturated_until_the_read_lands():
    pending = []
    overflow = GpuOverflow(lambda now, cap: (now - 5000.0, BUSY), submit=pending.append)
    assert overflow.saturated() is False
    assert overflow.saturated() is False and len(pending) == 1  # one read in flight, not two
    pending.pop()()
    assert overflow.saturated() is True


def test_store_binding_reads_the_fresh_priority_once_per_process(monkeypatch):
    asked = []

    class Store:
        def oldest_admissible_ready(self, priority, now):
            asked.append(('oldest', priority))
            return now - 5000.0

        def ready_for_capacity(self, priority, now, cap=None):
            asked.append(('count', priority))
            return BUSY

    monkeypatch.setattr(gpu_overflow, '_submit', lambda fn: fn())
    assert gpu_overflow.saturated(Store()) is True
    bound = gpu_overflow._overflows[Priority.FRESH]
    assert gpu_overflow.saturated(Store()) is True and gpu_overflow._overflows[Priority.FRESH] is bound
    fresh = int(Priority.FRESH)
    assert asked == [('oldest', fresh), ('count', fresh)]


def test_store_without_the_reads_never_saturates():
    assert gpu_overflow.saturated(SimpleNamespace(ready_for_capacity=lambda p, n: BUSY)) is False
    assert gpu_overflow._overflows == {}


def test_priority_samplers_have_independent_refresh_hysteresis_and_failures(monkeypatch):
    clock = Clock()
    reads = []
    readings = {Priority.FRESH: (1500.0, BUSY), Priority.RECENT: (700.0, BUSY)}
    pending = []

    class Store:
        def oldest_admissible_ready(self, priority, now):
            reads.append(('oldest', priority, now))
            reading = readings[priority]
            if isinstance(reading, Exception):
                raise reading
            return now - reading[0]

        def ready_for_capacity(self, priority, now, cap=None):
            reads.append(('count', priority, now))
            return readings[priority][1]

    monkeypatch.setattr(gpu_overflow, '_submit', pending.append)
    store = Store()
    assert gpu_overflow.saturated(store) is False
    fresh = gpu_overflow._overflows[Priority.FRESH]
    fresh._clock = fresh._monotonic = clock
    pending.pop()()
    assert gpu_overflow.saturated(store) is True
    assert gpu_overflow.saturated(store, Priority.RECENT) is False
    recent = gpu_overflow._overflows[Priority.RECENT]
    recent._clock = recent._monotonic = clock
    pending.pop()()
    assert fresh is not recent
    assert gpu_overflow.saturated(store, Priority.RECENT) is False  # cannot inherit FRESH's hysteresis
    assert len(reads) == 4 and not pending
    clock.now += gpu_overflow.REFRESH_SECONDS
    readings[Priority.FRESH] = RuntimeError('unavailable')
    readings[Priority.RECENT] = (1500.0, BUSY)
    assert gpu_overflow.saturated(store) is True  # serves its own cache during refresh
    assert gpu_overflow.saturated(store, Priority.RECENT) is False
    assert len(pending) == 2  # one in-flight sample per priority
    for refresh in pending[:]:
        refresh()
    pending.clear()
    assert gpu_overflow.saturated(store) is False
    assert gpu_overflow.saturated(store, Priority.RECENT) is True
    assert m.GPU_OVERFLOW_ACTIVE.labels(priority='fresh')._value.get() == 0
    assert m.GPU_OVERFLOW_ACTIVE.labels(priority='recent')._value.get() == 1
    assert m.GPU_BACKLOG_AGE.labels(priority='recent')._value.get() == 1500.0
    assert [priority for kind, priority, _ in reads if kind == 'oldest'] == [
        Priority.FRESH,
        Priority.RECENT,
        Priority.FRESH,
        Priority.RECENT,
    ]


@pytest.mark.parametrize('priority', [-1, 3, 'unknown', None])
def test_unsupported_overflow_priority_never_samples_or_creates_metrics(monkeypatch, priority):
    monkeypatch.setattr(gpu_overflow, '_submit', lambda fn: pytest.fail('invalid priority sampled'))
    store = SimpleNamespace(oldest_admissible_ready=int, ready_for_capacity=int)
    assert gpu_overflow.saturated(store, priority) is False
    assert gpu_overflow._overflows == {}
    before = set(m.GPU_OVERFLOW_ACTIVE._metrics)
    m.gpu_overflow(True, 1500.0, priority)
    diverted = set(m.OVERFLOW_DIVERTED._metrics)
    m.overflow_diverted('modulate', priority)
    assert set(m.OVERFLOW_DIVERTED._metrics) == diverted
    assert set(m.GPU_OVERFLOW_ACTIVE._metrics) == before
    assert before <= {('fresh',), ('recent',), ('deep',)}


# --- the store read --------------------------------------------------------------------------------

NOW = 50_000.0


def _job(enqueued_at, **overrides):
    job = {
        'state': 'ready',
        'merge_pending': True,
        'compute_decision': {'outcome': 'allowed'},
        'available_at': NOW - 1,
        'enqueued_at': enqueued_at,
    }
    job.update(overrides)
    return job


@pytest.mark.parametrize(
    'overrides,expected',
    [
        ({}, True),
        ({'compute_decision': {'outcome': 'unattempted'}}, True),
        ({'compute_decision': {'outcome': 'held', 'reason': 'allowance_exhausted'}}, False),
        ({'compute_decision': None, 'last_policy_hold': {'reason': 'allowance_exhausted'}}, False),
        ({'available_at': NOW + 60}, False),  # a deferred retry is not backlog yet
        ({'merge_pending': False}, False),
        ({'available_at': None}, False),
    ],
)
def test_admissible_ready_predicate(overrides, expected):
    assert bps.is_admissible_ready(_job(1.0, **overrides), NOW) is expected


class FakeQuery:
    def __init__(self, docs, log):
        self.docs, self.log = docs, log

    def where(self, field, op, value):
        self.log.append(('where', field, op, value))
        return self

    def order_by(self, field):
        self.log.append(('order_by', field))
        return self

    def limit(self, n):
        self.log.append(('limit', n))
        self.docs = self.docs[:n]
        return self

    def stream(self):
        return iter(SimpleNamespace(to_dict=lambda job=job: dict(job)) for job in self.docs)


class FakeClient:
    def __init__(self, docs):
        self.docs, self.log = docs, []

    def collection(self, name):
        self.log.append(('collection', name))
        return FakeQuery(self.docs, self.log)


def test_oldest_admissible_ready_skips_holds_and_deferred_rows():
    client = FakeClient(
        [
            _job(10.0, compute_decision={'outcome': 'held', 'reason': 'allowance_exhausted'}),
            _job(20.0, available_at=NOW + 300),
            _job(30.0),
            _job(40.0),
        ]
    )
    assert bps.oldest_admissible_ready(client, 'batch_pipeline_prod', 0, NOW) == 30.0
    assert client.log[:5] == [
        ('collection', 'batch_pipeline_prod_jobs'),
        ('where', 'priority', '==', 0),
        ('where', 'state', '==', 'ready'),
        ('order_by', 'enqueued_at'),
        ('limit', bps.ADMISSIBLE_READY_SCAN_LIMIT),
    ]


def test_a_prefix_of_holds_reads_as_no_backlog():
    held = {'compute_decision': {'outcome': 'held', 'reason': 'allowance_exhausted'}}
    client = FakeClient([_job(float(i), **held) for i in range(bps.ADMISSIBLE_READY_SCAN_LIMIT)] + [_job(999.0)])
    assert bps.oldest_admissible_ready(client, 'batch_pipeline_prod', 0, NOW) is None


# --- intake ----------------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize('priority', list(Priority))
async def test_intake_never_starts_a_capable_unit_on_a_vendor_for_capacity(monkeypatch, priority):
    """Whatever the priority and however old the backlog, admission starts the unit on GPU and
    stamps it; the GPU backlog is never read at admission for routing."""
    _cohort(monkeypatch)
    monkeypatch.setattr(intake, 'priority_for', lambda lane, age: priority)
    monkeypatch.setattr(intake.gpu_overflow, 'saturated', lambda *args: pytest.fail('backlog read at admission'))
    decisions, stamps = [], []
    select, stamp = intake_support.select_route, intake_support.route_overflow_language
    monkeypatch.setattr(
        intake_support, 'select_route', lambda *a, **k: decisions.append(select(*a, **k)) or decisions[-1]
    )
    monkeypatch.setattr(intake_support, 'route_overflow_language', lambda *a: stamps.append(stamp(*a)) or stamps[-1])
    response, staged, _ = await upload(
        monkeypatch, user_language='en', single=True, mode='draining', batch_percent=100.0
    )
    assert admitted(response, staged)
    assert [d.selected for d in decisions] == ['gpu']
    assert stamps == ['en']


@pytest.mark.asyncio
async def test_intake_never_stamps_while_legacy_is_on(monkeypatch):
    _cohort(monkeypatch)
    monkeypatch.setattr(intake.gpu_overflow, 'saturated', lambda store: False)
    monkeypatch.setattr(intake_support, 'route_overflow_language', lambda *a: pytest.fail('stamped with legacy on'))
    response, staged, _ = await upload(monkeypatch, user_language='en', single=True, mode='on')
    assert admitted(response, staged)


def test_the_overflow_audio_counter_keeps_its_contract_name():
    assert m.OVERFLOW_AUDIO._name + '_total' == c.METRIC_OVERFLOW_AUDIO


def _fallbacks(monkeypatch):
    recorded = []
    monkeypatch.setattr(intake, 'record_fallback', lambda **labels: recorded.append(labels))
    return recorded


@pytest.mark.asyncio
async def test_saturated_ring_keeps_a_fresh_legacy_on_upload_on_legacy(monkeypatch):
    recorded = _fallbacks(monkeypatch)
    monkeypatch.setattr(intake.gpu_overflow, 'saturated', lambda store: True)
    response, staged, probe = await upload(monkeypatch, user_language='en', single=True, mode='on')
    assert response is None and staged == [] and not probe.called  # legacy dispatch, no custody
    assert recorded == [
        {
            'component': 'sync_dispatch',
            'from_mode': 'batch',
            'to_mode': 'legacy',
            'reason': 'capacity_full',
            'outcome': 'recovered',
        }
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'case',
    ['not_saturated', 'backfill', 'draining', 'dark', 'kill_switch', 'batch_owned_conversation'],
)
async def test_capacity_fallback_never_applies_outside_its_case(monkeypatch, case):
    recorded = _fallbacks(monkeypatch)
    asked = []
    saturated = case != 'not_saturated'
    monkeypatch.setattr(intake.gpu_overflow, 'saturated', lambda store: asked.append(store) or saturated)
    if case == 'backfill':
        monkeypatch.setattr(intake, 'priority_for', lambda lane, age: Priority.DEEP)
    if case == 'kill_switch':
        monkeypatch.setenv('BATCH_LEGACY_CAPACITY_FALLBACK_ENABLED', 'false')
    response, staged, _ = await upload(
        monkeypatch,
        user_language='en',
        single=True,
        mode=case if case in ('draining', 'dark') else 'on',
        conversation_language='en' if case == 'batch_owned_conversation' else None,
        owner='batch_sync_v1' if case == 'batch_owned_conversation' else None,
    )
    assert admitted(response, staged)
    assert all(labels['reason'] != 'capacity_full' for labels in recorded)
    if case in ('backfill', 'kill_switch', 'batch_owned_conversation'):
        assert asked == []  # the backlog is never read when the fallback cannot apply
