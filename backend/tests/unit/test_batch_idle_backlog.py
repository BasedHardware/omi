from datetime import datetime, timezone
from unittest.mock import Mock

import pytest

from config import batch_idle_backlog as policy
from config.batch_pipeline import Priority
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, item
from tests.unit.test_cap_hold_batch_debit import projection, UID
from database.batch_pipeline_projection import BATCH_PARTIAL_STATUS
from database import llm_usage
from utils.batch_pipeline.scheduler import Scheduler
from utils.batch_pipeline.input_retention import STAGING_BUCKET


def epoch(day):
    return datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp()


NOW = epoch('2026-12-10')


def held(store, name, capture, *, staged=None, enqueued=None):
    queue = Scheduler(store)
    key = item(name, capture=capture or NOW)
    queue.enqueue(key, NOW)
    lease = queue.pull(NOW)[0]
    assert queue.defer(name, lease.token, NOW, held_reason='allowance_exhausted')
    job = store.rows['jobs', name]
    job.update(
        capture_at=capture, audio_staged_at=staged, enqueued_at=enqueued, audio_uri=f'gs://{STAGING_BUCKET}/test'
    )
    assert job['state'] == 'allowance_held'
    return job


@pytest.mark.parametrize(
    'time,cutoff',
    [('2026-11-30T23:59', '2026-11-01'), ('2026-12-01T00:05', '2026-11-01'), ('2026-12-01T00:10', '2026-12-01')],
)
def test_month_boundary(time, cutoff):
    assert policy.capture_cutoff(epoch(time)) == epoch(cutoff)


def test_corrupt_staging_clock_with_current_capture_waits():
    store = MemoryStore()
    job = held(store, 'wait', epoch('2026-12-02'))
    assert policy.promotion_reason(job, NOW) == 'waiting_for_month'
    assert not store.run(lambda tx: Scheduler.promote_backlog_in_transaction(tx, tx.get('jobs', 'wait'), NOW))
    assert store.rows['jobs', 'wait']['state'] == 'allowance_held'


def test_invalid_clocks_use_previous_closed_month_and_count(monkeypatch):
    from utils.batch_pipeline import idle_promote

    store = MemoryStore()
    held(store, 'bad', None)
    monkeypatch.setattr(idle_promote, 'candidates', lambda *args: [('bad', 0)])
    counter = Mock()
    monkeypatch.setattr(idle_promote, 'PROMOTED', counter)
    idle_promote.promote_page(store, NOW, Mock())
    row = store.rows['jobs', 'bad']
    assert row['idle_backlog']['period'] == '2026-11'
    assert row['priority'] == Priority.DEEP
    counter.labels.assert_called_once_with('invalid_clocks')


@pytest.mark.parametrize('protected', ['true', 'off'])
def test_fresh_and_deep_precede_idle(monkeypatch, protected):
    store = MemoryStore()
    queue = Scheduler(store)
    monkeypatch.setattr(policy, 'enabled', lambda: True)
    monkeypatch.setenv('BATCH_PIPELINE_PROTECTED_SHARE_ENABLED', protected)
    held(store, 'idle', epoch('2026-11-03'))
    assert store.run(lambda tx: queue.release_backlog_in_transaction(tx, tx.get('jobs', 'idle'), NOW))
    assert not store.run(lambda tx: queue.release_backlog_in_transaction(tx, tx.get('jobs', 'idle'), NOW))
    queue.enqueue(item('high', owner='other', capture=NOW - 60, priority=Priority.DEEP), NOW)
    assert [x.item.segment_id for x in queue.pull(NOW, 8)] == ['high']
    assert [x.item.segment_id for x in queue.pull(NOW, 8)] == ['idle']


def test_reclaim_clears_marker_and_restores_queue():
    store = MemoryStore()
    held(store, 'idle', epoch('2026-11-03'))
    assert store.run(lambda tx: Scheduler.release_backlog_in_transaction(tx, tx.get('jobs', 'idle'), NOW))
    assert store.run(lambda tx: Scheduler.reclaim_backlog_in_transaction(tx, tx.get('jobs', 'idle'), NOW))
    assert not store.run(lambda tx: Scheduler.promote_backlog_in_transaction(tx, tx.get('jobs', 'idle'), NOW))
    job = store.rows['jobs', 'idle']
    assert job['priority'] == Priority.DEEP and 'idle_backlog' not in job


@pytest.mark.parametrize('omit_november_updates', [False, True])
def test_partial_mixed_binding_charges_only_new_units_by_month(monkeypatch, omit_november_updates):
    from dataclasses import replace

    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda *args, **kwargs: 'plan')
    store, binding = projection(None)
    rows = store.client.rows
    rows['batch_pipeline_dev_jobs', 'seg']['idle_backlog'] = {'period': '2026-10'}
    first = store.prepare_accounting(binding, NOW)
    assert first['hour'] == '2026-10-31-23' and first['fair_use_seconds'] == 0
    from utils.sync.stage import collection_name

    ledger = rows.setdefault(('users', UID, collection_name('sync_content_ledger'), 'content'), {})
    ledger.update(status=BATCH_PARTIAL_STATUS, usage_committed_seconds=30, usage_committed_seconds_idle={'2026-10': 30})
    rows['batch_pipeline_dev_results', 'later'] = {'projection': dict(state='ready', speech_seconds=15)}
    rows['batch_pipeline_dev_jobs', 'later'] = {'priority': 0}
    rows['batch_pipeline_dev_results', 'nov'] = {'projection': dict(state='ready', speech_seconds=20)}
    rows['batch_pipeline_dev_jobs', 'nov'] = {'priority': 3, 'idle_backlog': {'period': '2026-11'}}
    if omit_november_updates:
        from database import hourly_usage_updates

        prepare = hourly_usage_updates.prepare_hourly_usage_updates
        monkeypatch.setattr(
            hourly_usage_updates,
            'prepare_hourly_usage_updates',
            lambda stamp, *args, **kwargs: {} if stamp.month == 11 else prepare(stamp, *args, **kwargs),
        )
    followup = store.prepare_accounting(replace(binding, segment_ids=('seg', 'later', 'nov')), NOW)
    expected_hours = {'2026-12-10-00'} if omit_november_updates else {'2026-11-30-23', '2026-12-10-00'}
    assert set(followup['billing_hours']) == expected_hours
    assert followup['billing_delta'] == (15 if omit_november_updates else 35)
    assert followup['fair_use_seconds'] == 15
    assert followup['idle_billed'] == ({} if omit_november_updates else {'2026-11': 20})


@pytest.mark.parametrize('backlog', [False, True])
def test_day45_promotes_once_at_threshold_and_preserves_capture_period(monkeypatch, backlog):
    from utils.batch_pipeline import idle_promote

    store = MemoryStore()
    staged = NOW - policy.PROMOTE_AGE
    job = held(store, 'old', epoch('2026-09-21'), staged=staged, enqueued=staged)
    if backlog:
        assert store.run(lambda tx: Scheduler.release_backlog_in_transaction(tx, tx.get('jobs', 'old'), NOW - 1))
    monkeypatch.setattr(idle_promote, 'candidates', lambda *args: [('old', staged)])
    counter = Mock()
    monkeypatch.setattr(idle_promote, 'PROMOTED', counter)
    assert policy.promotion_reason(job, NOW - 1) is None
    idle_promote.promote_page(store, NOW, Mock())
    idle_promote.promote_page(store, NOW + 1, Mock())
    promoted = store.rows['jobs', 'old']
    assert promoted['state'] == 'ready' and promoted['priority'] == Priority.DEEP
    assert promoted['idle_backlog']['period'] == '2026-09'
    counter.labels.assert_called_once_with('day_45')


def test_idle_pull_cap_and_legacy_control(monkeypatch):
    from config.batch_pipeline import scheduler_control_key
    from utils.batch_pipeline.control import read_control

    store = MemoryStore()
    scheduler = Scheduler(store)
    monkeypatch.setattr(policy, 'enabled', lambda: False)
    for n in range(12):
        sid = str(n)
        job = held(store, sid, epoch('2026-10-03'))
        if not n:
            key = scheduler_control_key(job['owner_key'])
            store.rows['control', key]['rings'].pop('3', None)
        assert store.run(lambda tx: scheduler.release_backlog_in_transaction(tx, tx.get('jobs', sid), NOW))
    assert not scheduler.pull(NOW, 32)
    control = store.run(lambda tx: read_control(tx, key))
    assert control['rings']['3']
    monkeypatch.setattr(policy, 'enabled', lambda: True)
    leases = scheduler.pull(NOW, 32)
    assert 1 <= len(leases) <= 8
    assert all(lease.item.priority == Priority.BACKLOG for lease in leases)


@pytest.mark.parametrize('switch,remaining,released', [('off', 30, False), ('on', 0, False), ('on', 30, True)])
def test_closed_month_release_requires_b_and_a_fresh_idle_sample(monkeypatch, switch, remaining, released):
    from utils.batch_pipeline.allowance_hold import AllowanceHolds

    store = MemoryStore()
    job = held(store, 'old', epoch('2026-10-03'))
    key = job['owner_key']
    owner = store.rows['allowance_holds', key]
    owner['generation'] = 'same'
    monkeypatch.setenv('BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED', switch)
    controller = AllowanceHolds(store, lambda *_: ('same', False), idle_until=NOW + remaining)
    assert controller._owner(key, NOW, 100) == int(released)
    assert (store.rows['jobs', 'old']['state'] == 'ready') == released
    assert store.rows['allowance_holds', key]['held_count'] == int(not released)


def test_release_and_ordinary_drain_have_one_winner():
    from utils.batch_pipeline.allowance_hold import AllowanceHolds

    for idle_first in (True, False):
        store = MemoryStore()
        job = held(store, 'old', epoch('2026-10-03'))
        key = job['owner_key']
        controller = AllowanceHolds(store, lambda *_: ('upgraded', True))

        def release_idle():
            return store.run(lambda tx: Scheduler.release_backlog_in_transaction(tx, tx.get('jobs', 'old'), NOW))

        if idle_first:
            assert release_idle()
            assert controller._owner(key, NOW, 25) == 0
        else:
            assert controller._owner(key, NOW, 25) == 1
            assert not release_idle()
        assert store.rows['allowance_holds', key]['held_count'] == 0
        assert bool(store.rows['jobs', 'old'].get('idle_backlog')) is idle_first


def test_reparked_double_invalid_unit_keeps_its_first_billing_period():
    store = MemoryStore()
    scheduler = Scheduler(store)
    held(store, 'bad', None)
    assert store.run(lambda tx: scheduler.promote_backlog_in_transaction(tx, tx.get('jobs', 'bad'), NOW))
    lease = scheduler.pull(NOW)[0]
    assert scheduler.defer('bad', lease.token, NOW, held_reason='allowance_exhausted')
    later = epoch('2027-01-02')
    assert policy.promotion_reason(store.rows['jobs', 'bad'], later) == 'invalid_clocks'
    assert store.run(lambda tx: scheduler.promote_backlog_in_transaction(tx, tx.get('jobs', 'bad'), later))
    assert store.rows['jobs', 'bad']['idle_backlog']['period'] == '2026-11'


def test_unknown_llm_mode_reports_a_deterministic_fallback(monkeypatch, caplog):
    monkeypatch.setenv('BATCH_IDLE_BACKLOG_LLM_MODE', 'typo')
    from utils.observability.fallback import OMI_FALLBACK_TOTAL

    counter = OMI_FALLBACK_TOTAL.labels(
        component='sync_dispatch',
        from_mode='invalid_idle_llm_mode',
        to_mode='deterministic',
        reason='other',
        outcome='degraded',
    )
    before = counter.collect()[0].samples[0].value
    assert policy.llm_mode() == 'deterministic'
    assert counter.collect()[0].samples[0].value == before + 1
    assert 'from=invalid_idle_llm_mode to=deterministic' in caplog.text


@pytest.mark.parametrize('stage', ['prod', 'dev'])
def test_batch_registry_covers_each_idle_discovery_order(stage):
    from database.batch_pipeline_indexes import BATCH_PIPELINE_INDEX_REQUIREMENTS

    signatures = {index.signature for index in BATCH_PIPELINE_INDEX_REQUIREMENTS}
    for clock in ['enqueued_at', 'audio_staged_at', 'idle_clock_check_at', '__name__']:
        for prefix in [('state',), ('priority', 'state')]:
            if prefix == ('state',) and clock == '__name__':
                continue  # Firestore's automatic single-field index.
            fields = (*prefix, clock) if clock == '__name__' else (*prefix, clock, '__name__')
            signature = tuple((f, 'ASCENDING') for f in fields)
            assert (f'batch_pipeline_{stage}_jobs', 'COLLECTION', signature) in signatures


def test_missing_clock_cursor_survives_leader_restart(monkeypatch):
    from utils.batch_pipeline import idle_promote

    store = MemoryStore()
    observed = []

    def candidates(_store, backlog, field, cutoff, after, limit):
        if backlog or field != '__name__':
            return []
        observed.append(after)
        start = 0 if after is None else int(after[1]) + 1
        return [(str(i), str(i)) for i in range(start, min(start + limit, 12))]

    monkeypatch.setattr(idle_promote, 'candidates', candidates)
    for tick in range(4):
        idle_promote.promote_page(store, NOW + 600 * tick, None)
    assert observed == [None, ['4', '4'], ['9', '9'], None]


def test_custody_census_resumes_without_disclosing_ids_or_rereading_jobs(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from scripts import batch_idle_backlog_repark as audit

    private_id = 'private-segment'
    pages = [
        [(private_id + str(i), dict(audio_staged_at=NOW - 54 * 86400)) for i in range(100)],
        [(private_id, dict(capture_at=NOW - 86400))],
    ]
    calls = []

    def candidates(store, backlog, field, until, after, limit, *, census):
        assert census and limit == 100 and field == '__name__'
        calls.append(after)
        return pages.pop(0)

    monkeypatch.setattr(audit.batch_idle_backlog, 'candidates', candidates)
    checkpoint = tmp_path / 'private.json'
    store = SimpleNamespace(namespace='synthetic')
    first = audit.census_page(store, 'held', checkpoint, NOW)
    assert first['rows_scanned'] == 100 and not first['done']
    second = audit.census_page(store, 'held', checkpoint, NOW + 60)
    assert second['done'] and second['totals']['staged_days_54'] == 100
    assert second['totals']['unknown_staging_age'] == 1 and second['as_of'] == NOW
    assert calls == [None, (None, private_id + '99')]
    assert private_id not in str(first) + str(second)
    assert checkpoint.stat().st_mode & 0o077 == 0


def test_slow_retention_leader_cannot_rewind_new_generation(monkeypatch):
    from utils.batch_pipeline import idle_promote

    store = MemoryStore()
    fast = NOW + 1
    entries = []

    def candidates(_store, backlog, field, cutoff, after, limit):
        if backlog or field != 'idle_clock_check_at':
            return []
        entries.append(after)
        if cutoff == NOW:
            idle_promote.promote_page(store, fast, None)
        return [(str(cutoff), cutoff)] * limit

    monkeypatch.setattr(idle_promote, 'candidates', candidates)
    idle_promote.promote_page(store, NOW, None)
    saved = store.rows['control', idle_promote.CHECKPOINT]
    assert entries == [None, None]
    assert saved == dict(generation=1, positions={'0_idle_clock_check_at': [fast, str(fast)]})


def test_stream_failure_preserves_cursor_and_other_streams_advance(monkeypatch):
    from utils.batch_pipeline import idle_promote

    store = MemoryStore()
    visits = []
    tick = 0

    def candidates(_store, backlog, field, cutoff, after, limit):
        if backlog or limit == 1:
            return []
        visits.append((tick, field, after))
        if tick == 1 and field == 'enqueued_at':
            raise RuntimeError('synthetic missing index')
        return [(str(tick), tick)] * limit

    monkeypatch.setattr(idle_promote, 'candidates', candidates)
    for tick in range(3):
        idle_promote.promote_page(store, NOW, None)
    assert (2, 'enqueued_at', [0, '0']) in visits
    for field in ('audio_staged_at', 'idle_clock_check_at', '__name__'):
        assert (2, field, [1, '1']) in visits


def test_clockless_row_behind_blocked_page_promotes(monkeypatch):
    from utils.batch_pipeline import idle_promote

    store = MemoryStore()
    held(store, 'waiting', NOW)
    held(store, 'old', None)
    held(store, 'broken', None)
    first_page = ['broken', 'waiting', 'absent1', 'absent2', 'absent3']

    def candidates(_store, backlog, field, cutoff, after, limit):
        if backlog or field != '__name__':
            return []
        return [(key, key) for key in first_page] if after is None else [('old', 'old')]

    original = idle_promote.promotion_reason

    def reason(job, now):
        if job['segment_id'] == 'broken':
            raise RuntimeError('synthetic contention')
        return original(job, now)

    monkeypatch.setattr(idle_promote, 'candidates', candidates)
    monkeypatch.setattr(idle_promote, 'promotion_reason', reason)
    for tick in range(2):
        idle_promote.promote_page(store, NOW + 600 * tick, None)
    assert store.rows['jobs', 'waiting']['state'] == 'allowance_held'
    assert store.rows['jobs', 'old']['priority'] == Priority.DEEP


def test_paused_allowance_does_not_strand_an_ordinary_late_upload(monkeypatch):
    store = MemoryStore()
    queue = Scheduler(store)
    monkeypatch.setattr(policy, 'enabled', lambda: False)
    held(store, 'paused', epoch('2026-10-03'))
    assert store.run(lambda tx: queue.release_backlog_in_transaction(tx, tx.get('jobs', 'paused'), NOW))
    queue.enqueue(item('ordinary', capture=NOW - 1000), NOW)
    assert [lease.item.segment_id for lease in queue.pull(NOW, 8)] == ['ordinary']
    assert store.rows['jobs', 'paused']['state'] == 'ready'
    monkeypatch.setattr(policy, 'enabled', lambda: True)
    assert queue.pull(NOW)[0].item.segment_id == 'paused'
