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
from database.batch_pipeline_allowance_hold import STATE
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
        # The switch governs admission; a unit this late bills its own month either way.
        ({'a': LEGACY}, None, 'off', '2026-10-31-23'),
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


LATE_NOW = datetime(2027, 1, 5, 12, tzinfo=UTC).timestamp()
LATE = {
    'enqueued_at': datetime(2026, 12, 15, 9, tzinfo=UTC).timestamp(),
    'capture_at': datetime(2026, 12, 15, 8, tzinfo=UTC).timestamp(),
}
ON_TIME = {
    'enqueued_at': datetime(2027, 1, 4, 9, tzinfo=UTC).timestamp(),
    'capture_at': datetime(2026, 12, 30, 9, tzinfo=UTC).timestamp(),
}


@pytest.mark.parametrize('switch', [None, 'off'])
@pytest.mark.parametrize(
    'job,usage_period,now,hour,fair_use',
    [
        # Closes three weeks late, after the month rolled over: spends nothing from January.
        (LATE, None, LATE_NOW, '2026-12-31-23', 0),
        # Closes late in the same month: that month already owns the minutes.
        (LATE, None, LATE['enqueued_at'] + 7 * 86400, '2026-12-22-09', 0),
        # An on-time upload costs what it always did, whatever its capture month.
        (ON_TIME, None, LATE_NOW, '2027-01-05-12', 30),
        (LATE, None, LATE['enqueued_at'] + 3600, '2026-12-15-10', 30),
        # The month the owner chose to spend still pays.
        ({**LATE, 'capture_at': NOV_ENQUEUE}, '2026-12', LATE_NOW, '2026-12-31-23', 0),
    ],
)
def test_late_close_spends_nothing_from_this_month(monkeypatch, switch, job, usage_period, now, hour, fair_use):
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    if switch:
        monkeypatch.setenv(SWITCH, switch)
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda *args, **kwargs: 'plan')
    store, binding = projection({'a': {**job, 'priority': 0}}, usage_period)
    accounting = store.prepare_accounting(binding, now)
    assert set(accounting['billing_hours']) == {hour}
    assert accounting['billing_delta'] == 30 and accounting['fair_use_seconds'] == fair_use


def test_late_completion_keeps_what_a_partial_already_billed(monkeypatch):
    from database.sync_ledger import BATCH_PARTIAL_STATUS

    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda *args, **kwargs: 'plan')
    store, binding = projection({'a': LATE, 'b': LATE})
    ledger_ref = store.client.collection('users').document(UID).collection('sync_content_ledger').document('content')
    ledger = store.client.rows[ledger_ref.path]
    ledger.update(job_id=binding.job_id)
    on_time = LATE['enqueued_at'] + 3600
    first = store.prepare_accounting(replace(binding, segment_ids=('a',)), on_time, held=True)
    assert first['nonidle_periods'] == {'intake': 30}
    tx = Mock()
    store._commit_usage(tx, ledger_ref, ledger, binding, first, 30, on_time)
    ledger.update(tx.update.call_args.args[1], status=BATCH_PARTIAL_STATUS)
    rest = store.prepare_accounting(binding, LATE_NOW)
    assert {hour: doc['transcription_seconds'].value for hour, doc in rest['billing_hours'].items()} == {
        '2026-12-31-23': 30
    }


NOV_UNIT = {
    'enqueued_at': datetime(2026, 12, 1, 0, 30, tzinfo=UTC).timestamp(),
    'capture_at': datetime(2026, 11, 30, 23, 50, tzinfo=UTC).timestamp(),
}
DEC_UNIT = {**NOV_UNIT, 'capture_at': datetime(2026, 12, 1, 0, 10, tzinfo=UTC).timestamp()}
# Captured in December too, but received only just before the final close.
DEC_ON_TIME = {'enqueued_at': LATE_NOW - 3600, 'capture_at': DEC_UNIT['capture_at']}


@pytest.mark.parametrize(
    'jobs,paid_first,rest,fair_use',
    [
        ({'nov': NOV_UNIT, 'dec': DEC_UNIT}, 'nov', {'2026-12-31-23': 30}, 30),
        ({'nov': NOV_UNIT, 'dec': DEC_UNIT}, 'dec', {'2026-11-30-23': 30}, 30),
        # A paid and an unpaid unit of the same month stay apart.
        ({'dec': DEC_UNIT, 'new': DEC_ON_TIME}, 'dec', {'2027-01-05-12': 30}, 60),
        # Paid speech that was erased since moves its charge, and nobody pays twice.
        ({'nov': NOV_UNIT, 'dec': DEC_UNIT, 'gone': DEC_UNIT}, 'gone', {'2026-12-31-23': 30}, 0),
    ],
)
def test_late_completion_bills_only_the_units_a_partial_did_not(monkeypatch, jobs, paid_first, rest, fair_use):
    from database.sync_ledger import BATCH_PARTIAL_STATUS

    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda *args, **kwargs: 'plan')
    store, binding = projection(jobs)
    ledger_ref = store.client.collection('users').document(UID).collection('sync_content_ledger').document('content')
    ledger = store.client.rows[ledger_ref.path]
    ledger.update(job_id=binding.job_id)

    def commit(accounting, at, status):
        tx = Mock()
        store._commit_usage(tx, ledger_ref, ledger, binding, accounting, accounting['seconds'], at)
        if tx.update.called:
            ledger.update(tx.update.call_args.args[1], status=status)
        return sum(
            call.args[1]['transcription_seconds'].value
            for call in tx.set.call_args_list
            if 'hourly_usage' in call.args[0].path
        )

    on_time = NOV_UNIT['enqueued_at'] + 3600
    first = store.prepare_accounting(replace(binding, segment_ids=(paid_first,)), on_time, held=True)
    paid = commit(first, on_time, BATCH_PARTIAL_STATUS)
    assert paid == 30
    if paid_first == 'gone':
        store.client.rows['batch_pipeline_dev_results', 'gone']['projection_state'] = 'erased'

    final = store.prepare_accounting(binding, LATE_NOW)
    billed = {hour: doc['transcription_seconds'].value for hour, doc in final['billing_hours'].items()}
    assert (billed, final['fair_use_seconds']) == (rest, fair_use)
    # An attempt that never committed prepares the same charge again.
    assert store.prepare_accounting(binding, LATE_NOW)['billing_hours'].keys() == billed.keys()
    paid += commit(final, LATE_NOW, 'completed')
    assert paid == 60
    # A retry of the close that did commit charges nothing.
    again = store.prepare_accounting(binding, LATE_NOW + 60)
    assert again['billing_hours'] == {}
    assert store.client.rows[ledger_ref.path]['usage_committed_seconds'] == 60


BILLED_AT = NOV_UNIT['enqueued_at'] + 3600
EARLY, AFTER = BILLED_AT - 60, BILLED_AT + 86400


@pytest.mark.parametrize(
    'paid,written,rest',
    [
        # The piece written before the bill paid; the one held then and written later did not.
        ('nov', {'nov': EARLY, 'dec': AFTER}, {'2026-12-31-23': 30}),
        ('dec', {'dec': EARLY, 'nov': AFTER}, {'2026-11-30-23': 30}),
        # A multipart piece is as late as its last written part: its summary keeps the older stamp.
        ('dec', {'dec': EARLY, 'nov': (EARLY, AFTER)}, {'2026-11-30-23': 30}),
        # Stamps that cannot name exactly the seconds billed keep the estimate (earliest month paid first).
        ('dec', {'dec': BILLED_AT, 'nov': AFTER}, {'2026-12-31-23': 30}),
        ('dec', {'dec': None, 'nov': AFTER}, {'2026-12-31-23': 30}),
        ('dec', {'dec': AFTER, 'nov': AFTER}, {'2026-12-31-23': 30}),
        ('dec', {'dec': EARLY, 'nov': EARLY}, {'2026-12-31-23': 30}),
    ],
)
def test_partial_without_a_segment_record_uses_when_each_piece_was_written(monkeypatch, paid, written, rest):
    from database.sync_ledger import BATCH_PARTIAL_STATUS

    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda *args, **kwargs: 'plan')
    store, binding = projection({'nov': NOV_UNIT, 'dec': DEC_UNIT})
    ledger_ref = store.client.collection('users').document(UID).collection('sync_content_ledger').document('content')
    ledger = store.client.rows[ledger_ref.path]
    ledger.update(job_id=binding.job_id)

    # The upload's other piece is held without recovery, so it is outside the first bill.
    held = 'nov' if paid == 'dec' else 'dec'
    results = {sid: store.client.rows['batch_pipeline_dev_results', sid] for sid in ('nov', 'dec')}
    ready = results[held].pop('projection')
    results[held]['projection'] = {'state': 'quarantined', 'speech_seconds': 0.0}
    store.client.rows['batch_pipeline_dev_jobs', held]['recovery_state'] = 'held'
    first = store.prepare_accounting(binding, BILLED_AT, held=True)
    tx = Mock()
    store._commit_usage(tx, ledger_ref, ledger, binding, first, 30, BILLED_AT)
    # As written before partials recorded their segments.
    saved = {key: value for key, value in tx.update.call_args.args[1].items() if 'on_time' not in key}
    ledger.update(saved, status=BATCH_PARTIAL_STATUS)
    assert ledger['usage_committed_nonidle_periods'] == {'intake': 30}

    results[held]['projection'] = ready
    for sid, stamp in written.items():
        if isinstance(stamp, tuple):
            stamp, late_part = stamp
            results[sid]['projection_parts'] = {
                '0': {'state': 'ready', 'persisted_at': late_part},
                '1': {'state': 'ready', 'persisted_at': stamp},
            }
        if stamp is not None:
            results[sid]['projection']['persisted_at'] = stamp

    for attempt in range(2):  # An attempt that never committed prepares the same charge again.
        final = store.prepare_accounting(binding, LATE_NOW)
        billed = {hour: doc['transcription_seconds'].value for hour, doc in final['billing_hours'].items()}
        assert billed == rest
    assert final['billing_delta'] + first['billing_delta'] == 60
    tx = Mock()
    store._commit_usage(tx, ledger_ref, ledger, binding, final, 60, LATE_NOW)
    ledger.update(tx.update.call_args.args[1], status='completed')
    assert store.prepare_accounting(binding, LATE_NOW + 60)['billing_hours'] == {}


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


def parked(store, queue, *segments, owner='owner', enqueued_at=NOV_ENQUEUE, priority=Priority.DEEP, lag=0):
    for segment in segments:
        unit = item(segment, owner=owner, priority=priority)
        queue.enqueue(replace(unit, capture_at=enqueued_at - lag - unit.duration_seconds), enqueued_at)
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


@pytest.mark.parametrize(
    'enqueued_at,switch,lag,priority',
    [
        (NOV_ENQUEUE, None, 0, Priority.DEEP),  # legacy stock rejoins below new work
        (DEC_ENQUEUE, None, 0, Priority.FRESH),  # a December refusal keeps its class
        (NOV_ENQUEUE, 'off', 0, Priority.FRESH),  # switch off: today's release
        (DEC_ENQUEUE, None, 3600, Priority.DEEP),  # independently late at admission
        (NOV_ENQUEUE, 'off', 3600, Priority.DEEP),
    ],
)
def test_release_rejoins_legacy_stock_at_deep_at_most(world, monkeypatch, enqueued_at, switch, lag, priority):
    """Panel F3: a released pre-rollover row never outranks incident-window or new work."""
    store, queue = world
    parked(store, queue, 'fresh-1', enqueued_at=enqueued_at, priority=Priority.FRESH, lag=lag)
    if switch:
        monkeypatch.setenv(SWITCH, switch)
    key = owner_key('owner')
    store.run(lambda tx: Scheduler.release_allowance_in_transaction(tx, tx.get('jobs', 'fresh-1'), DEC_NOW))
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
