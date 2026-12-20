"""Loopback recreation fence on the rollback target."""

import pytest

from database import batch_pipeline_conversation_purge_scans as scans
from database import conversation_batch_purge_jobs as jobs
from tests.integration.test_conversation_batch_purge_emulator import plane  # noqa: F401
from tests.integration.test_conversation_purge_coalescing_emulator import (
    _assert_erased,
    _run,
    _seed,
    world,  # noqa: F401
)
from tests.integration.test_conversation_purge_mixed_version_emulator import _old_run, _row, old  # noqa: F401
from utils.cloud_tasks import conversation_batch_purge_task_id

pytestmark = pytest.mark.integration


@pytest.mark.parametrize('old_dispatch', [True, False])
@pytest.mark.parametrize('old_consumer', [True, False])
def test_recreation_fence_and_legacy_g1_limit(monkeypatch, world, old, old_dispatch, old_consumer):
    monkeypatch.setenv(scans.SWITCH, 'off')
    job = world.arm('one')
    dispatcher = old.jobs if old_dispatch else jobs
    run = (lambda gen: _old_run(old, world, job, gen)) if old_consumer else (lambda gen: _run(world, job, gen))

    def send():
        return dispatcher.claim_dispatch(job, firestore_client=world.client)[0]

    first = send()
    assert run(first) == 'purged'
    assert world.arm('one') == job
    _seed(world, ['one'])
    second = send()
    names = {conversation_batch_purge_task_id(job, g) for g in (first, second)}
    if old_dispatch:
        # Rollback limit: even the new consumer cannot distinguish these two old payloads.
        assert first == second == 1 and len(names) == 1
        assert run(first) == 'purged'
    else:
        assert second > first > 1 and len(names) == 2
        before = _row(world, job)
        assert run(1) == run(first) == 'superseded'
        assert _row(world, job) == before
        assert run(second) == 'purged'
    assert run(second) == 'missing'
    _assert_erased(world, ['one'])
