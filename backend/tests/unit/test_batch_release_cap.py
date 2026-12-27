"""Explicit lease release after a failed flight follows the expiry retry cap."""

import pytest

from testing.store_fixtures import store_backend  # noqa: F401
from utils.batch_pipeline.contracts import Priority, WorkItem
from utils.batch_pipeline.scheduler import Scheduler


@pytest.mark.parametrize('enforced', [True, False])
def test_release_at_pinned_attempt_cap(store_backend, monkeypatch, enforced):
    monkeypatch.setenv('CAPTURE_RETRY_CAP_ENFORCED', str(enforced).lower())
    monkeypatch.setenv('CAPTURE_COVERAGE_MODE', 'off')
    store = store_backend.store
    uid = store_backend.seed_user('owner')
    queue = Scheduler(store)
    work = WorkItem('unit', uid, 1, 'gs://synthetic/unit', 30, Priority.FRESH, 'conversation')
    assert queue.enqueue(work, 1)
    lease = queue.pull(2)[0]

    def at_cap(tx):
        job = tx.get('jobs', 'unit')
        job['attempt'] = job['policy_parts']['scheduler']['max_attempts']
        tx.put('jobs', 'unit', job)

    store.run(at_cap)
    assert queue.release('unit', lease.token, 3)
    assert not queue.release('unit', lease.token, 4)
    job = store.run(lambda tx: tx.get('jobs', 'unit'))
    assert job['audio_uri'] == work.audio_uri
    if enforced:
        assert job['state'] == 'quarantined'
        assert job['recovery_state'] == 'held'
        assert not job['merge_pending']
    else:
        assert job['state'] == 'retry'
        assert job['failure'] == 'lease_released'
