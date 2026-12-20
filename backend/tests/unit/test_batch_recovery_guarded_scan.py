"""SCA-7909: retry recovery, record recovery promotion and the seal sweeper read past rows that raise or stay."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from database import batch_pipeline_store as store_module
from database import record_recovery_gate
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, item
from utils.batch_pipeline import record_seal_repair as repair
from utils.batch_pipeline import record_seal_sweeper as sweeper
from utils.batch_pipeline import scheduler as scheduler_module
from utils.batch_pipeline.record_seal_budget import BudgetExhausted
from utils.batch_pipeline.scheduler import Scheduler


class PagedStore(MemoryStore):
    """MemoryStore with the Firestore ``due_page`` cursor: (due field, id) order."""

    def due_page(self, state, now, limit=100, after=None):
        field = 'lease_until' if state == 'leased' else 'available_at'
        due = sorted(
            (v[field], key)
            for (table, key), v in self.rows.items()
            if table == 'jobs' and v.get('state') == state and v.get(field, float('inf')) <= now
        )
        return [(key, value) for value, key in due if after is None or (value, key) > tuple(after)][:limit]


@pytest.fixture(autouse=True)
def _fresh_cursors():
    for scan in (scheduler_module.RETRY_RECOVERY_SCAN, store_module.PROMOTE_SCAN):
        scan.reset()


def test_raising_retry_rows_at_the_head_never_stop_recovery_of_the_rows_behind():
    store = PagedStore()
    queue = Scheduler(store)
    queue.enqueue(item('good'), 0)
    queue.pull(0)
    assert queue.recover(181) == 1  # The lease expired: 'good' waits in retry.
    due = store.rows['jobs', 'good']['available_at']
    # 101 malformed retry rows older than it: each raises inside its own commit (no owner_key).
    for n in range(101):
        store.rows['jobs', f'a-poison-{n:03}'] = {'segment_id': f'a-poison-{n:03}', 'state': 'retry', 'available_at': 0}
    assert queue.recover(due) == 1
    assert store.rows['jobs', 'good']['state'] == 'ready'
    assert store.rows['jobs', 'a-poison-000']['state'] == 'retry'


def test_a_raising_lease_row_still_gives_discovery_its_feedback(monkeypatch):
    store = PagedStore()
    queue = Scheduler(store)
    for segment in ('bad', 'good'):
        queue.enqueue(item(segment, owner=segment), 0)
    queue.pull(0)
    queue.pull(0)
    real = scheduler_module.expire_lease

    def expire(tx, job, now, **kwargs):
        if job['segment_id'] == 'bad':
            raise RuntimeError('active owner capacity exceeded')
        return real(tx, job, now, **kwargs)

    monkeypatch.setattr(scheduler_module, 'expire_lease', expire)
    assert queue.recover(181) == 1
    assert store.rows['jobs', 'good']['state'] == 'retry'
    assert store.rows['jobs', 'bad']['state'] == 'leased'


def test_promotion_reads_past_raising_and_waiting_rows(monkeypatch):
    rows = [('a-poison', 0.0), *[(f'b-wait-{n:03}', 1.0) for n in range(100)], ('c-ready', 2.0)]
    promoted = []

    def due_page(client, namespace, state, now, limit=100, after=None):
        assert state == record_recovery_gate.WAITING_STATE
        return [(key, at) for key, at in rows if after is None or (at, key) > tuple(after)][:limit]

    def promote(client, namespace, segment, now):
        if segment == 'a-poison':
            raise KeyError('owner_id')
        if segment == 'c-ready':
            promoted.append(segment)
            return True
        return False  # No lease_recovery mark: the row stays waiting.

    monkeypatch.setattr(store_module, 'due_page', due_page)
    monkeypatch.setattr(record_recovery_gate, 'promote', promote)
    assert store_module.promote_record_recoveries(object(), 'batch_pipeline_test', 10.0) == 1
    assert promoted == ['c-ready']


def test_promotion_budget_exhaustion_still_ends_the_pass(monkeypatch):
    monkeypatch.setattr(store_module, 'due_page', lambda *args, **kwargs: [('a', 0.0), ('b', 0.0)])
    monkeypatch.setattr(record_recovery_gate, 'promote', Mock(return_value=True))
    budget = Mock()
    budget.check.side_effect = [None, BudgetExhausted()]
    with pytest.raises(BudgetExhausted):
        store_module.promote_record_recoveries(object(), 'batch_pipeline_test', 10.0, budget=budget)
    record_recovery_gate.promote.assert_not_called()


# --- record seal sweeper -------------------------------------------------------------------------


def _sweeper_store(jobs, rows):
    tx = SimpleNamespace(get=lambda table, key: dict(jobs.get(key, {}) if table == 'jobs' else rows.get(key, {})))
    return SimpleNamespace(run=lambda body: body(tx), client=object(), namespace='batch_pipeline_prod')


def _sealable(n):
    return {
        f'synthetic/record-{n}': {
            'record_upload_sessions': {'token': {'pod': 'old', 'process_started_at': 900}},
            'private_cloud_sync_enabled': True,
        }
    }


@pytest.fixture
def seal(monkeypatch):
    monkeypatch.setattr(sweeper.time, 'time', lambda: 1000)
    monkeypatch.setattr(sweeper, 'require_fresh_proof', lambda proof: None)
    plan = Mock(side_effect=lambda store, candidates, *a, **k: {'entries': [], 'plan_sha256': 'd', 'ids': candidates})
    monkeypatch.setattr(repair, 'plan_seals', plan)
    monkeypatch.setattr(repair, 'apply_seals', Mock(return_value={'sealed': 1}))
    return plan


def test_a_malformed_job_or_missing_conversation_is_a_disposition_not_a_failed_run(seal):
    jobs = {
        'malformed': {'state': 'record_pending', 'owner_id': '', 'conversation_id': 'record'},
        'orphan': {'state': 'record_pending', 'owner_id': 'synthetic', 'conversation_id': 'gone'},
        'good': {'state': 'record_pending', 'owner_id': 'synthetic', 'conversation_id': 'record-1'},
    }
    store = _sweeper_store(jobs, _sealable(1))
    report = sweeper.sweep(
        store, object(), object(), inventory=lambda: {}, discover=lambda *_: ['malformed', 'orphan', 'good']
    )
    assert report['outcome'] == 'ok'
    assert seal.call_args.args[1] == ['good']
    assert report['dispositions']['malformed_job'] == 1 and report['dispositions']['missing_conversation'] == 1
    assert (report['scan_error'], report['scan_progressed']) == (2, 1)


def test_discovery_pages_past_a_full_page_of_parked_rows(seal, monkeypatch):
    parked = {
        f'a-parked-{n:02}': {'state': 'record_pending', 'owner_id': 'synthetic', 'conversation_id': 'p'}
        for n in range(32)
    }
    jobs = {**parked, 'b-good': {'state': 'record_pending', 'owner_id': 'synthetic', 'conversation_id': 'record-1'}}
    rows = {'synthetic/p': {'record_upload_sessions': {}}, **_sealable(1)}
    order = sorted((float(i), key) for i, key in enumerate(sorted(jobs)))
    pages = []

    def discover_pending(client, namespace, *, budget=None, limit=128, after=None, keyed=False):
        pages.append(after)
        return [(key, at) for at, key in order if after is None or (at, key) > tuple(after)][:limit]

    monkeypatch.setattr(sweeper, 'discover_pending', discover_pending)
    monkeypatch.setattr(sweeper, 'SweepReadStore', lambda store, budget: store)
    monkeypatch.setattr(sweeper, 'create_storage_client', lambda: object())
    monkeypatch.setattr(sweeper, 'artifacts_for', lambda store: object())
    report = sweeper.sweep(
        _sweeper_store(jobs, rows),
        None,
        None,
        inventory=lambda: {},
        runtime_reads=True,
        discovery_limit=32,
        seal_limit=4,
    )
    assert report['outcome'] == 'ok'
    assert seal.call_args.args[1] == ['b-good']
    assert report['parked'] == 32 and report['discovered'] == 33 and len(pages) == 2
    assert report['discovery_saturated'] is False


def _cross_run_sweep(monkeypatch, jobs, rows, saved):
    order = sorted((float(i), key) for i, key in enumerate(sorted(jobs)))

    def discover_pending(client, namespace, *, budget=None, limit=128, after=None, keyed=False):
        return [(key, at) for at, key in order if after is None or (at, key) > tuple(after)][:limit]

    monkeypatch.setattr(sweeper, 'discover_pending', discover_pending)
    monkeypatch.setattr(sweeper, 'SweepReadStore', lambda store, budget: store)
    monkeypatch.setattr(sweeper, 'create_storage_client', lambda: object())
    monkeypatch.setattr(sweeper, 'artifacts_for', lambda store: object())
    monkeypatch.setattr(sweeper, 'load_cursor', lambda client, namespace, budget: saved.get('cursor'))
    monkeypatch.setattr(
        sweeper, 'save_cursor', lambda client, namespace, cursor, budget: saved.update(cursor=cursor) or True
    )

    def run():
        return sweeper.sweep(
            _sweeper_store(jobs, rows),
            None,
            None,
            inventory=lambda: {},
            runtime_reads=True,
            discovery_limit=32,
            seal_limit=4,
        )

    return run


def test_a_later_run_reaches_rows_behind_four_full_pages_of_staying_rows(seal, monkeypatch):
    """Sol, SCA-7909: each hourly run is a new process; the stored cursor carries discovery past the read cap."""
    parked = {
        f'a-parked-{n:03}': {'state': 'record_pending', 'owner_id': 'synthetic', 'conversation_id': 'p'}
        for n in range(sweeper.DISCOVERY_PAGES * 32)
    }
    jobs = {**parked, 'b-good': {'state': 'record_pending', 'owner_id': 'synthetic', 'conversation_id': 'record-1'}}
    rows = {'synthetic/p': {'record_upload_sessions': {}}, **_sealable(1)}
    saved = {}
    run = _cross_run_sweep(monkeypatch, jobs, rows, saved)

    first = run()
    assert first['outcome'] == 'ok' and first['scan_cursor'] == 'head'
    assert (first['scan_read'], first['candidates'], first['discovery_saturated']) == (128, 0, True)
    assert saved['cursor'] == (127.0, 'a-parked-127')

    second = run()
    assert second['outcome'] == 'ok' and second['scan_cursor'] == 'resumed'
    assert seal.call_args.args[1] == ['b-good'] and second['scan_read'] == 1
    assert saved['cursor'] is None  # A short page reached the end: the next run starts at the head again.


def test_rows_past_the_seal_slots_are_where_the_next_run_starts(seal, monkeypatch):
    jobs = {
        f'row-{n}': {'state': 'record_pending', 'owner_id': 'synthetic', 'conversation_id': f'record-{n}'}
        for n in range(6)
    }
    rows = {key: value for n in range(6) for key, value in _sealable(n).items()}
    saved = {}
    run = _cross_run_sweep(monkeypatch, jobs, rows, saved)
    first = run()
    assert seal.call_args.args[1] == ['row-0', 'row-1', 'row-2', 'row-3']
    assert first['dispositions']['seal_cap'] == 2 and saved['cursor'] == (3.0, 'row-3')
    run()
    assert seal.call_args.args[1] == ['row-4', 'row-5']


def test_the_cursor_document_round_trips_and_an_unreadable_one_starts_at_the_head():
    docs = {}

    class Ref:
        def __init__(self, path):
            self.path = path

        def get(self, **kwargs):
            if self.path not in docs:
                raise RuntimeError('unavailable')
            return SimpleNamespace(to_dict=lambda: dict(docs[self.path]))

        def set(self, value, **kwargs):
            docs[self.path] = value

    client = SimpleNamespace(collection=lambda name: SimpleNamespace(document=lambda key: Ref(f'{name}/{key}')))
    budget = SimpleNamespace(timeout=lambda: 5.0)
    assert sweeper.load_cursor(client, 'batch_pipeline_test', budget) is False
    assert sweeper.save_cursor(client, 'batch_pipeline_test', (12.5, 'job'), budget)
    assert set(docs) == {f'batch_pipeline_test_control/{sweeper.CURSOR_KEY}'}
    assert sweeper.load_cursor(client, 'batch_pipeline_test', budget) == (12.5, 'job')
    assert sweeper.save_cursor(client, 'batch_pipeline_test', None, budget)
    assert sweeper.load_cursor(client, 'batch_pipeline_test', budget) is None
