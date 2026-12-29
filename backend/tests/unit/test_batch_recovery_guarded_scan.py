"""SCA-7909: retry recovery, record recovery promotion and the seal sweeper read past rows that raise or stay."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from database import batch_pipeline_store as store_module
from database import record_recovery_gate
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, item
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
