"""Source obligations share a transaction and the purge leader's lifetime."""

import json
from pathlib import Path

import pytest

from database import conversation_batch_purge_jobs as batch
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_fsr_s2_singleton_loops import _main_loop_functions, fleet, leases  # noqa: F401


def test_all_sources_are_read_before_any_write():
    client = StrictFirestore()
    tx = client.transaction()
    refs = batch.owe_source(tx, client, 'user', 'parent', ['one', 'two'])
    mark = client.collection('users').document('user').collection(batch.TOMBSTONES).document('parent')
    tx.set(mark, {'conversation_id': 'parent'})
    assert [ref.get().to_dict()['owed_source'] for ref in refs] == ['one', 'two']


def test_only_a_lost_purge_lease_clears_the_observations(fleet, monkeypatch):
    loop = 'reconcile_conversation_batch_purges'
    run = _main_loop_functions()['_run_fsr_loop']
    leader, follower = fleet.replica(loop), fleet.replica(loop)
    monkeypatch.setattr(leases, 'loop_lease', lambda _: leader)
    gauges = (batch.OLD_SOURCE_DEBTS, batch.OLDEST_SOURCE_WAIT)

    def observe():
        for gauge in gauges:
            gauge.set(1)

    run(loop, observe, 60)
    run(loop, lambda: pytest.fail('cooldown'), 60)
    assert all(gauge._value.get() == 1 for gauge in gauges)
    monkeypatch.setattr(leases, 'loop_lease', lambda _: follower)
    run(loop, lambda: pytest.fail('follower'), 60)
    assert all(gauge._value.get() == 0 for gauge in gauges)


def test_any_overdue_source_triggers_one_warning():
    rules = json.loads((Path(__file__).parents[2] / 'charts/monitoring/alert-rules.json').read_text())
    (rule,) = [r for r in rules if batch.OLD_SOURCE_DEBTS._name in str(r['data'])]
    assert rule['data'][0]['model']['expr'] == f'max({batch.OLD_SOURCE_DEBTS._name}) or vector(0)'
    assert rule['data'][1]['model']['expression'] == '$A > 0'
    assert rule['labels']['severity'] == 'warning' and rule['labels']['tier'] == 'agent'
    assert not rule['isPaused']
