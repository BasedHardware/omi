"""SCA-6157: pre-rollover batch stock is admitted without the current month's allowance and billed to its capture month.

Synthetic owners only; stores are in-memory.
"""

import asyncio
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from database import llm_usage
from database.batch_pipeline_allowance_hold import OWNERS, STATE
from database.batch_pipeline_intake import admit
from database.batch_pipeline_legacy_period import (
    FIELD,
    SWITCH,
    capture_period,
    legacy_period,
    split_charge,
    stamped_period,
    unit_period,
)
from database.batch_pipeline_projection import ProjectionStore
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, item
from utils.batch_pipeline import admission
from utils.batch_pipeline import allowance_legacy_release as release
from utils.batch_pipeline.allowance_legacy_release import Releaser
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.batch_pipeline.scheduler import Priority, Scheduler, owner_key
from utils.observability.stt_cap_dispatch import DispatchPath

UTC = timezone.utc
UID = 'synthetic-owner'
OCT_CAPTURE = datetime(2026, 10, 15, 12, tzinfo=UTC).timestamp()
NOV_ENQUEUE = datetime(2026, 11, 20, 8, tzinfo=UTC).timestamp()
DEC_ENQUEUE = datetime(2026, 12, 1, 2, tzinfo=UTC).timestamp()
DEC_NOW = datetime(2026, 12, 1, 6, 5, tzinfo=UTC).timestamp()


@pytest.fixture(autouse=True)
def switch_default(monkeypatch):
    monkeypatch.delenv(SWITCH, raising=False)


# --- the legacy predicate -------------------------------------------------------------------------


@pytest.mark.parametrize(
    'job,expected',
    [
        ({'enqueued_at': NOV_ENQUEUE, 'capture_at': OCT_CAPTURE}, '2026-10'),
        # A capture clock after the enqueue month never bills a later month.
        ({'enqueued_at': NOV_ENQUEUE, 'capture_at': DEC_NOW}, '2026-11'),
        ({'enqueued_at': NOV_ENQUEUE}, '2026-11'),
        ({'enqueued_at': NOV_ENQUEUE, 'capture_at': 5.0}, '2026-11'),
        ({'enqueued_at': DEC_ENQUEUE, 'capture_at': OCT_CAPTURE}, None),
        ({'enqueued_at': 1796083200.0, 'capture_at': OCT_CAPTURE}, None),  # exactly the rollover
        ({'enqueued_at': 100.0, 'capture_at': 10.0}, None),  # below the plausibility floor
        ({'enqueued_at': None, 'capture_at': OCT_CAPTURE}, None),
        ({'enqueued_at': True, 'capture_at': OCT_CAPTURE}, None),
        ({'enqueued_at': float('nan')}, None),
        ({}, None),
        (None, None),
    ],
)
def test_capture_period(job, expected):
    assert capture_period(job) == expected


def test_switch_is_on_unless_off(monkeypatch):
    job = {'enqueued_at': NOV_ENQUEUE, 'capture_at': OCT_CAPTURE}
    assert legacy_period(job) == '2026-10'
    for value in ('false', '0', 'no', 'on'):
        monkeypatch.setenv(SWITCH, value)
        assert legacy_period(job) == '2026-10'
    monkeypatch.setenv(SWITCH, ' OFF ')
    assert legacy_period(job) is None
    assert capture_period(job) == '2026-10'


@pytest.mark.parametrize('value,expected', [('2026-10', '2026-10'), ('2026-13', None), ('garbage', None), (7, None)])
def test_stamped_period(value, expected):
    assert stamped_period({FIELD: value}) == expected


def test_unit_period_prefers_the_stamp_and_honors_it_after_off(monkeypatch):
    legacy = {'enqueued_at': NOV_ENQUEUE, 'capture_at': OCT_CAPTURE}
    stamped = {'enqueued_at': NOV_ENQUEUE, 'capture_at': OCT_CAPTURE, FIELD: '2026-09'}
    fresh = {'enqueued_at': DEC_ENQUEUE, 'capture_at': DEC_ENQUEUE}
    assert [unit_period(job) for job in (legacy, stamped, fresh)] == ['2026-10', '2026-09', None]
    monkeypatch.setenv(SWITCH, 'off')
    assert [unit_period(job) for job in (legacy, stamped, fresh)] == [None, '2026-09', None]


@pytest.mark.parametrize(
    'weights,delta,expected',
    [
        ({'2026-10': 30.0, '2026-11': 30.0}, 60, {'2026-10': 30, '2026-11': 30}),
        # Largest remainder: the parts always sum to the charge; a tie goes to the earlier month.
        ({'2026-10': 1.0, '2026-11': 1.0}, 3, {'2026-10': 2, '2026-11': 1}),
        ({'2026-10': 1.0, '2026-11': 2.0, '2026-12': 7.0}, 7, {'2026-11': 1, '2026-12': 5, '2026-10': 1}),
        ({'2026-10': 0.4, '2026-11': 99.6}, 1, {'2026-11': 1}),
        ({'2026-10': 0.0}, 5, {'2026-10': 5}),
        ({'2026-10': 30.0}, 0, {}),
    ],
)
def test_split_charge_is_proportional_and_exact(weights, delta, expected):
    parts = split_charge(weights, delta)
    assert parts == expected and sum(parts.values()) == delta


def test_legacy_waiver_counts_once_per_pass(monkeypatch):
    """F7: every waived check in one pass shares a single legacy_period decision."""
    recorded = []
    monkeypatch.setattr(admission, 'record_decision', lambda *args: recorded.append(args) or True)
    waiver = admission.LegacyWaiver({'enqueued_at': NOV_ENQUEUE, 'capture_at': OCT_CAPTURE}, DispatchPath.QUARANTINE)
    assert waiver() and waiver() and waiver()
    assert waiver.period == '2026-10'
    assert [reason.value for _, _, reason in recorded] == ['legacy_period']
    assert not admission.LegacyWaiver({'enqueued_at': DEC_ENQUEUE}, DispatchPath.QUARANTINE)()
    assert not admission.LegacyWaiver(None, DispatchPath.QUARANTINE)()
    assert len(recorded) == 1


# --- GPU compute admission ------------------------------------------------------------------------


class Reservations:
    def __init__(self):
        self.calls = []

    def __call__(self, uid, path, *, operation, seconds, billing_period):
        self.calls.append((path, billing_period))
        return SimpleNamespace(reserve_async=self._reserve)

    async def _reserve(self, *args, **kwargs):
        return None


def setup_admission(monkeypatch, enqueued_at, *, funding=(False, 'allowance_exhausted')):
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PERCENT', '100')
    store = MemoryStore()
    work = replace(
        item('segment', owner=UID, capture=OCT_CAPTURE, priority=2),
        privacy_generation=0,
        requires_compute_admission=True,
    )
    binding = ProjectionBinding(UID, 'bp_job', 'content', ('segment',))
    admit(
        store,
        [work],
        binding,
        enqueued_at,
        namespace='batch_pipeline_test_spend',
        intake={'owner_id': UID, 'total_audio_seconds': 3600},
    )
    lease = Scheduler(store).pull(enqueued_at)[0]
    funded = Mock(return_value=funding)
    reserve = Mock(return_value=SimpleNamespace(allowed=True))
    reservations = Reservations()
    monkeypatch.setattr(admission, 'cap_dispatch_enabled', lambda *a: True)
    monkeypatch.setattr(admission, 'sync_admission', funded)
    monkeypatch.setattr(admission, 'reserve_backfill_speech', reserve)
    monkeypatch.setattr('utils.stt.allowance_session.Operation', reservations)
    receipt = lambda: asyncio.run(  # noqa: E731
        admission.authorize(store, [{'segment_id': 'segment', 'token': lease.token}], now=enqueued_at + 1)
    )
    return store, receipt, funded, reserve, reservations


def test_legacy_unit_is_admitted_without_the_current_month_allowance(monkeypatch):
    store, receipt, funded, reserve, reservations = setup_admission(monkeypatch, NOV_ENQUEUE)
    assert receipt() == {'allowed': ['segment'], 'retry_after': {}, 'held_reason': {}}
    funded.assert_not_called()
    # The backfill speech guard (fair use) still runs.
    assert reserve.call_count == 1
    job = store.rows['jobs', 'segment']
    assert job['compute_decision']['reason'] == 'legacy_period'
    assert job[FIELD] == '2026-10'
    # The watch reservation holds the capture month's ledger, never the current month's.
    assert reservations.calls == [('batch_gpu', '2026-10')]


@pytest.mark.parametrize('stamp', [None, '2026-11'])
def test_idle_gpu_seal_preserves_only_preexisting_legacy_stamp(monkeypatch, stamp):
    store, receipt, _, _, _ = setup_admission(monkeypatch, NOV_ENQUEUE)
    job = store.rows['jobs', 'segment']
    job['idle_backlog'] = {'period': '2026-10'}
    if stamp:
        job[FIELD] = stamp
    assert receipt()['allowed'] == ['segment']
    assert store.rows['jobs', 'segment'].get(FIELD) == stamp


def test_new_unit_keeps_the_current_month_allowance_check(monkeypatch):
    store, receipt, funded, _, reservations = setup_admission(monkeypatch, DEC_ENQUEUE)
    assert receipt()['held_reason'] == {'segment': 'allowance_exhausted'}
    funded.assert_called_once()
    assert FIELD not in store.rows['jobs', 'segment']
    assert reservations.calls == []


def test_switch_off_restores_the_allowance_check_for_legacy_stock(monkeypatch):
    monkeypatch.setenv(SWITCH, 'off')
    store, receipt, funded, _, _ = setup_admission(monkeypatch, NOV_ENQUEUE)
    assert receipt()['held_reason'] == {'segment': 'allowance_exhausted'}
    funded.assert_called_once()
    assert FIELD not in store.rows['jobs', 'segment']


def test_a_recorded_stamp_survives_a_later_non_legacy_allow(monkeypatch):
    """F6: a legacy decision is never cleared; the reservation follows the recorded month."""
    monkeypatch.setenv(SWITCH, 'off')
    store, receipt, _, _, reservations = setup_admission(monkeypatch, NOV_ENQUEUE, funding=(True, 'entitled'))
    store.rows['jobs', 'segment'][FIELD] = '2026-10'
    assert receipt()['allowed'] == ['segment']
    assert store.rows['jobs', 'segment'][FIELD] == '2026-10'
    assert store.rows['jobs', 'segment']['compute_decision']['reason'] == 'entitled'
    assert reservations.calls == [('batch_gpu', '2026-10')]


# --- projection billing ---------------------------------------------------------------------------


def projection(jobs, usage_period=None):
    segments = tuple(jobs)
    binding = ProjectionBinding(UID, 'bp_job', 'content', segments)
    rows = {
        ('batch_pipeline_dev_intakes', 'bp_job'): {
            'owner_id': UID,
            **({'usage_period': usage_period} if usage_period else {}),
        },
        ('users', UID, 'sync_content_ledger', 'content'): {'status': 'processing'},
    }
    for segment, job in jobs.items():
        rows['batch_pipeline_dev_results', segment] = {'projection': {'state': 'ready', 'speech_seconds': 30}}
        rows['batch_pipeline_dev_jobs', segment] = {'priority': 2, **job}
    return ProjectionStore(SimpleNamespace(client=StrictFirestore(rows), namespace='batch_pipeline_dev')), binding


LEGACY = {'enqueued_at': NOV_ENQUEUE, 'capture_at': OCT_CAPTURE}
FRESH = {'enqueued_at': DEC_ENQUEUE, 'capture_at': DEC_ENQUEUE}


@pytest.mark.parametrize(
    'jobs,usage_period,switch,hour',
    [
        ({'a': {**LEGACY, FIELD: '2026-10'}}, None, None, '2026-10-31-23'),
        # Sealed before this build: the unit's own clocks pick the month.
        ({'a': LEGACY}, None, None, '2026-10-31-23'),
        # The recorded decision survives a later switch flip.
        ({'a': {**LEGACY, FIELD: '2026-10'}}, None, 'off', '2026-10-31-23'),
        ({'a': LEGACY}, None, 'off', '2026-12-01-06'),
        ({'a': FRESH}, None, None, '2026-12-01-06'),
        # The job's capture month wins over a cap-hold intake period.
        ({'a': {**LEGACY, FIELD: '2026-10'}}, '2026-11', None, '2026-10-31-23'),
        ({'a': FRESH}, '2026-11', None, '2026-11-30-23'),
    ],
)
def test_projection_bills_legacy_stock_to_its_capture_month(monkeypatch, jobs, usage_period, switch, hour):
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    if switch:
        monkeypatch.setenv(SWITCH, switch)
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda uid, firestore_client=None: 'plan')
    store, binding = projection(jobs, usage_period)
    accounting = store.prepare_accounting(binding, DEC_NOW)
    assert accounting['hour'] == hour
    updates = accounting['updates']
    assert updates['id'] == hour and (updates['year'], updates['month']) == tuple(map(int, hour.split('-')[:2]))
    assert updates['transcription_seconds'].value == 30 * len(jobs)


def test_projection_splits_a_mixed_month_binding_by_capture_month(monkeypatch):
    """Panel F1: each unit bills its own month; nothing is pulled into the earliest month."""
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda uid, firestore_client=None: 'plan')
    nov = {'enqueued_at': NOV_ENQUEUE, 'capture_at': NOV_ENQUEUE}
    store, binding = projection({'a': {**LEGACY, FIELD: '2026-10'}, 'b': nov, 'c': nov, 'd': FRESH})
    accounting = store.prepare_accounting(binding, DEC_NOW)
    slices = [accounting, *accounting['extra_usage']]
    billed = {usage['hour']: usage['updates']['transcription_seconds'].value for usage in slices}
    assert billed == {'2026-10-31-23': 30, '2026-11-30-23': 60, '2026-12-01-06': 30}
    assert all(usage['updates']['id'] == usage['hour'] for usage in slices)

    # The completion writes one hourly doc and one monthly total per billing month.
    ledger_ref = store.client.collection('users').document(UID).collection('sync_content_ledger').document('content')
    tx = Mock()
    store._commit_usage(tx, ledger_ref, ledger_ref.get().to_dict(), binding, accounting, 120.0, DEC_NOW)
    written = {call.args[0].path[2:]: call.args[1] for call in tx.set.call_args_list}
    assert {
        path[1]: doc['transcription_seconds'].value for path, doc in written.items() if path[0] == 'hourly_usage'
    } == billed
    monthly = {
        path[1]: doc['totals']['transcription_seconds'].value
        for path, doc in written.items()
        if path[0] != 'hourly_usage'
    }
    assert sorted(monthly.values()) == [30, 30, 60] and len(monthly) == 3


@pytest.mark.parametrize('also_idle', [False, True])
def test_projection_legacy_idle_and_ordinary_months(monkeypatch, also_idle):
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setenv(SWITCH, 'off')
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda *args, **kwargs: 'plan')
    legacy = {**LEGACY, FIELD: '2026-11'}
    if also_idle:
        legacy['idle_backlog'] = {'period': '2026-10'}
    store, binding = projection({'legacy': legacy, 'idle': {'idle_backlog': {'period': '2026-10'}}, 'new': FRESH})
    for sid, seconds in [('legacy', 10.25), ('idle', 20.5), ('new', 30.25)]:
        store.client.rows['batch_pipeline_dev_results', sid]['projection']['speech_seconds'] = seconds
    accounting = store.prepare_accounting(binding, DEC_NOW)
    assert {hour: doc['speech_seconds'].value for hour, doc in accounting['billing_hours'].items()} == {
        '2026-10-31-23': 21,
        '2026-11-30-23': 10,
        '2026-12-01-06': 30,
    }
    assert accounting['billing_delta'] == 61
    assert accounting['idle_seconds'] == {'2026-10': 20.5}
    assert accounting['idle_billed'] == {'2026-10': 21}


def test_partial_completion_charges_only_speech_added_after_legacy_partial(monkeypatch):
    from database.sync_ledger import BATCH_PARTIAL_STATUS

    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda *args, **kwargs: 'plan')
    store, binding = projection({'nov': {FIELD: '2026-11'}, 'dec': FRESH})
    ledger_ref = store.client.collection('users').document(UID).collection('sync_content_ledger').document('content')
    ledger = store.client.rows[ledger_ref.path]
    ledger.update(job_id=binding.job_id)
    first = store.prepare_accounting(replace(binding, segment_ids=('nov',)), DEC_NOW, held=True)
    assert first['nonidle_periods'] == {'2026-11': 30}
    tx = Mock()
    store._commit_usage(tx, ledger_ref, ledger, binding, first, 30, DEC_NOW)
    ledger.update(tx.update.call_args.args[1], status=BATCH_PARTIAL_STATUS)
    followup = store.prepare_accounting(binding, DEC_NOW)
    assert set(followup['billing_hours']) == {'2026-12-01-06'}
    assert followup['billing_delta'] == 30


# --- provider-STT route ---------------------------------------------------------------------------


def test_provider_route_admits_legacy_stock_and_stamps_the_intent(monkeypatch):
    from tests.unit import test_batch_provider_stt as provider

    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PERCENT', '100')
    customer = provider.CustomerData()
    customer.add_user(provider.OWNER)
    customer.add_conversation(provider.OWNER, 'conv-1')
    store = provider.SimStore(customer)
    provider.admit(monkeypatch, store, [provider.item('p1', OCT_CAPTURE)], 'content-p', provider.JA)

    def backdate(tx):
        row = tx.get('jobs', 'p1')
        row['enqueued_at'] = NOV_ENQUEUE
        tx.put('jobs', 'p1', row)

    store.run(backdate)
    denied = Mock(return_value=(False, 'allowance_exhausted'))
    vendor = provider.Vendor()
    outcome = provider.stage(store, provider.Artifacts(), vendor, allowed=denied).run('p1')
    assert outcome.reason == 'processed' and vendor.calls == 1
    denied.assert_not_called()
    assert provider.job(store, 'p1')[FIELD] == '2026-10'


def test_provider_route_switch_off_keeps_the_allowance_hold(monkeypatch):
    from tests.unit import test_batch_provider_stt as provider

    monkeypatch.setenv(SWITCH, 'off')
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PERCENT', '100')
    customer = provider.CustomerData()
    customer.add_user(provider.OWNER)
    customer.add_conversation(provider.OWNER, 'conv-1')
    store = provider.SimStore(customer)
    provider.admit(monkeypatch, store, [provider.item('p1', OCT_CAPTURE)], 'content-p', provider.JA)

    def backdate(tx):
        row = tx.get('jobs', 'p1')
        row['enqueued_at'] = NOV_ENQUEUE
        tx.put('jobs', 'p1', row)

    store.run(backdate)
    vendor = provider.Vendor()
    outcome = provider.stage(
        store, provider.Artifacts(), vendor, allowed=lambda *_: (False, 'allowance_exhausted')
    ).run('p1')
    assert outcome.outcome == 'deferred' and vendor.calls == 0
    assert FIELD not in provider.job(store, 'p1')


def test_provider_start_keeps_a_recorded_stamp_after_the_switch_goes_off(monkeypatch):
    """F6: a mint without a legacy decision (switch off) must not clear an earlier stamp."""
    from tests.unit import test_batch_provider_stt as provider

    monkeypatch.setenv(SWITCH, 'off')
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PERCENT', '100')
    customer = provider.CustomerData()
    customer.add_user(provider.OWNER)
    customer.add_conversation(provider.OWNER, 'conv-1')
    store = provider.SimStore(customer)
    provider.admit(monkeypatch, store, [provider.item('p1', OCT_CAPTURE)], 'content-p', provider.JA)

    def stamp(tx):
        row = tx.get('jobs', 'p1')
        row.update(enqueued_at=NOV_ENQUEUE, **{FIELD: '2026-10'})
        tx.put('jobs', 'p1', row)

    store.run(stamp)
    vendor = provider.Vendor()
    outcome = provider.stage(store, provider.Artifacts(), vendor, allowed=lambda *_: (True, 'entitled')).run('p1')
    assert outcome.reason == 'processed' and vendor.calls == 1
    assert provider.job(store, 'p1')[FIELD] == '2026-10'


# --- one-time release of re-parked legacy rows ----------------------------------------------------


def held_rows(store, key, after, limit):
    found = sorted(
        (job['capture_at'], job['segment_id'])
        for (table, _), job in store.rows.items()
        if table == 'jobs' and job.get('owner_key') == key and job.get('state') == STATE
    )
    if after is not None:
        found = [entry for entry in found if list(entry) > list(after)]
    return [(segment, [capture, segment], dict(store.rows['jobs', segment])) for capture, segment in found[:limit]]


def parked(store, queue, *segments, owner='owner', enqueued_at=NOV_ENQUEUE, priority=Priority.DEEP):
    for capture, segment in enumerate(segments, start=1):
        queue.enqueue(item(segment, owner=owner, capture=OCT_CAPTURE + capture, priority=priority), enqueued_at)
    for _ in segments:
        lease = queue.pull(enqueued_at + 1)[0]
        assert queue.defer(lease.item.segment_id, lease.token, enqueued_at + 2, held_reason='allowance_exhausted')
    for segment in segments:
        assert store.rows['jobs', segment]['state'] == STATE


@pytest.fixture
def world(monkeypatch):
    monkeypatch.delenv('BATCH_ALLOWANCE_PARK_ENABLED', raising=False)
    store = MemoryStore()
    return store, Scheduler(store)


def test_release_returns_legacy_rows_and_leaves_this_month_refusals(world):
    store, queue = world
    parked(store, queue, 'nov-1', 'nov-2')
    parked(store, queue, 'dec-1', enqueued_at=DEC_ENQUEUE)
    key = owner_key('owner')
    held = store.rows[OWNERS, key]['held_count']

    report = Releaser(store, lambda *a: held_rows(store, *a), apply=True).owner(key, True, DEC_NOW)

    assert (report.rows_scanned, report.candidates, report.released, report.skipped) == (3, 2, 2, 0)
    for segment in ('nov-1', 'nov-2'):
        job = store.rows['jobs', segment]
        assert job['state'] == 'ready'
        assert job['compute_decision'] == {'outcome': 'unattempted'}
    assert store.rows['jobs', 'dec-1']['state'] == STATE
    assert store.rows[OWNERS, key]['held_count'] == held - 2
    # Released rows rejoin the owner's FIFO for the normal admission decision.
    assert {lease.item.segment_id for lease in queue.pull(DEC_NOW, 5)} == {'nov-1', 'nov-2'}


@pytest.mark.parametrize(
    'enqueued_at,switch,priority',
    [
        (NOV_ENQUEUE, None, Priority.DEEP),  # legacy stock rejoins below new work
        (DEC_ENQUEUE, None, Priority.FRESH),  # a December refusal keeps its class
        (NOV_ENQUEUE, 'off', Priority.FRESH),  # switch off: today's release
    ],
)
def test_release_rejoins_legacy_stock_at_deep_at_most(world, monkeypatch, enqueued_at, switch, priority):
    """Panel F3: a released pre-rollover row never outranks incident-window or new work."""
    store, queue = world
    parked(store, queue, 'fresh-1', enqueued_at=enqueued_at, priority=Priority.FRESH)
    if switch:
        monkeypatch.setenv(SWITCH, switch)
    key = owner_key('owner')
    assert store.run(lambda tx: release.release_in_transaction(tx, 'fresh-1', key, DEC_NOW, enqueued_before=DEC_NOW))
    job = store.rows['jobs', 'fresh-1']
    assert job['state'] == 'ready' and job['priority'] == priority
    # The row's admitted identity is kept; only its service class drops.
    assert job.get('admitted_priority', job['priority']) == Priority.FRESH
    heads = {
        int(level): (store.rows.get(('queues', f'{int(level)}_{key}')) or {}).get('head', '') for level in Priority
    }
    assert heads == {int(level): 'fresh-1' if level == priority else '' for level in Priority}
    [lease] = queue.pull(DEC_NOW, 5)
    assert lease.item.segment_id == 'fresh-1'


def test_release_dry_run_counts_and_writes_nothing(world):
    store, queue = world
    parked(store, queue, 'nov-1')
    snapshot = {address: dict(row) for address, row in store.rows.items()}
    report = Releaser(store, lambda *a: held_rows(store, *a), apply=False).owner(owner_key('owner'), True, DEC_NOW)
    assert (report.rows_scanned, report.candidates, report.released) == (1, 1, 0)
    assert {address: dict(row) for address, row in store.rows.items()} == snapshot


def test_release_replay_is_a_noop_and_the_transaction_rechecks(world):
    store, queue = world
    parked(store, queue, 'nov-1')
    key = owner_key('owner')
    first = Releaser(store, lambda *a: held_rows(store, *a), apply=True).owner(key, True, DEC_NOW)
    count = store.rows[OWNERS, key]['held_count']
    second = Releaser(store, lambda *a: held_rows(store, *a), apply=True).owner(key, True, DEC_NOW + 1)
    assert first.released == 1 and second.rows_scanned == 0
    assert store.rows[OWNERS, key]['held_count'] == count
    # A row that already left the hold is not touched.
    assert not store.run(lambda tx: release.release_in_transaction(tx, 'nov-1', key, DEC_NOW))


def test_release_transaction_refuses_another_owners_row(world):
    store, queue = world
    parked(store, queue, 'nov-1')
    assert not store.run(lambda tx: release.release_in_transaction(tx, 'nov-1', owner_key('other'), DEC_NOW))
    assert store.rows['jobs', 'nov-1']['state'] == STATE


def test_release_skips_inactive_owners(world):
    store, queue = world
    parked(store, queue, 'nov-1')
    report = Releaser(store, lambda *a: held_rows(store, *a), apply=True).owner(owner_key('owner'), False, DEC_NOW)
    assert (report.owners_skipped, report.rows_scanned) == (1, 0)
    assert store.rows['jobs', 'nov-1']['state'] == STATE


def test_release_cutoff_is_strict(world):
    store, queue = world
    parked(store, queue, 'nov-1')
    report = Releaser(store, lambda *a: held_rows(store, *a), apply=True, enqueued_before=NOV_ENQUEUE).owner(
        owner_key('owner'), True, DEC_NOW
    )
    assert (report.rows_scanned, report.candidates) == (1, 0)


def test_release_page_report_sums_owners(world):
    from scripts import batch_pipeline_allowance_legacy_release as cli

    store, queue = world
    parked(store, queue, 'a-1', owner='a')
    parked(store, queue, 'b-1', 'b-2', owner='b')
    releaser = Releaser(store, lambda *a: held_rows(store, *a), apply=True)
    owners = [(owner_key('a'), True), (owner_key('b'), False)]
    for concurrency in (1, 2):
        report = cli.run_page(releaser, owners, DEC_NOW, concurrency).as_dict()
        assert report['owners'] == 2 and report['owners_skipped'] == 1
    assert store.rows['jobs', 'a-1']['state'] == 'ready'
    assert store.rows['jobs', 'b-1']['state'] == STATE


def test_cli_refuses_unconfirmed_apply_and_wrong_identity(monkeypatch, capsys):
    from scripts import batch_pipeline_allowance_legacy_release as cli

    monkeypatch.setattr('sys.argv', ['x', '--stage', 'prod', '--apply'])
    with pytest.raises(SystemExit):
        cli.main()
    monkeypatch.setattr(
        'sys.argv', ['x', '--stage', 'prod', '--apply', '--confirm-approved-release', '--max-rows-per-second', '50']
    )
    monkeypatch.setenv('GCP_AGENT_TIER', 'ro-prod')
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    with pytest.raises(SystemExit):
        cli.main()
    assert 'wrong identity' in capsys.readouterr().err


@pytest.mark.parametrize('rate', [None, '0', '101'])
def test_cli_apply_requires_a_bounded_rate(monkeypatch, capsys, rate):
    from scripts import batch_pipeline_allowance_legacy_release as cli

    argv = ['x', '--stage', 'dev', '--apply', '--confirm-approved-release']
    if rate is not None:
        argv += ['--max-rows-per-second', rate]
    monkeypatch.setattr('sys.argv', argv)
    with pytest.raises(SystemExit):
        cli.main()
    assert 'max-rows-per-second' in capsys.readouterr().err


def test_drive_checkpoints_each_page_and_resumes_after_a_failed_page(monkeypatch, capsys):
    from database.batch_pipeline_store import FirestoreStore
    from scripts import batch_pipeline_allowance_legacy_release as cli

    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setattr(cli, 'OWNER_PAGE', 2)
    store = FirestoreStore('batch_pipeline_dev', firestore_client=StrictFirestore())
    owners = [(f'k{i}', True) for i in range(5)]
    marker = ('batch_pipeline_dev_migrations', release.KEY)

    def owner_page(_store, after):
        return [owner for owner in owners if after is None or owner[0] > after][:2]

    class Walker:
        def __init__(self, fail_on=None):
            self.fail_on, self.seen = fail_on, []
            self.stopped = SimpleNamespace(set=lambda: None)

        def owner(self, key, active, now):
            if key == self.fail_on:
                raise RuntimeError('synthetic page failure')
            self.seen.append(key)
            return release.Report(owners=1)

    first = Walker(fail_on='k3')
    with pytest.raises(RuntimeError):
        cli.drive(store, first, owner_page, apply=True, max_owner_pages=10, concurrency=1, clock=lambda: 7.0)
    # Page 1 (k0, k1) checkpointed; page 2 failed on k3 and did not advance.
    assert store.client.rows[marker]['after'] == 'k1' and not store.client.rows[marker]['complete']
    second = Walker()
    total = cli.drive(store, second, owner_page, apply=True, max_owner_pages=10, concurrency=1, clock=lambda: 8.0)
    assert second.seen == ['k2', 'k3', 'k4'] and total.owners == 3
    assert store.client.rows[marker] == {'after': None, 'complete': True, 'updated_at': 8.0}
    capsys.readouterr()


def test_dry_run_drive_never_touches_the_checkpoint(monkeypatch, capsys):
    from database.batch_pipeline_store import FirestoreStore
    from scripts import batch_pipeline_allowance_legacy_release as cli

    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    store = FirestoreStore('batch_pipeline_dev', firestore_client=StrictFirestore())

    class Walker:
        def owner(self, key, active, now):
            return release.Report(owners=1)

    cli.drive(
        store,
        Walker(),
        lambda _s, after: [] if after else [('k0', True)],
        apply=False,
        max_owner_pages=5,
        concurrency=1,
    )
    assert ('batch_pipeline_dev_migrations', release.KEY) not in store.client.rows
    capsys.readouterr()
