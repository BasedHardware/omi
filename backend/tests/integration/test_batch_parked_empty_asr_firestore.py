"""Two sweepers competing for the final parked empty_asr admission on loopback Firestore."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock

import pytest

from database.batch_pipeline_quarantine_recovery import RECOVERY_PARKED_EMPTY_ASR_CURSOR, RecoveryStore
from tests.integration.test_batch_pipeline_projection_firestore import lane as lane
from utils.batch_pipeline import quarantine_recovery as module
from utils.batch_pipeline.input_retention import STAGING_BUCKET

pytestmark = pytest.mark.integration


@pytest.mark.parametrize('cap', [50, 200])
def test_two_sweepers_share_one_remaining_unpark(lane, monkeypatch, cap):
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_MODE', 'on')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_ALL_ADMITTED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PARKED_EMPTY_ASR_RECOVERY_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PARKED_EMPTY_ASR_RECOVERY_MAX_PER_HOUR', str(cap))
    monkeypatch.delenv('BATCH_PIPELINE_PARKED_EMPTY_ASR_RECOVERY_OWNERS', raising=False)
    batch = lane.seed(('a', 'b'))
    monkeypatch.setenv('BATCH_PIPELINE_PARKED_EMPTY_ASR_RECOVERY_UNITS', ','.join(batch.ids))
    jobs = lane.client.collection(f'{lane.store.namespace}_jobs')
    for sid in batch.ids:
        jobs.document(sid).update({'audio_uri': f'gs://{STAGING_BUCKET}/owners/synthetic/{sid}#1', 'enqueued_at': 1})
        failure = {'stage': 'asr_recovery', 'reason': 'empty_asr'}
        assert lane.queue.fail(sid, batch.leases[sid].token, 10, quarantine=True, worker_failure=failure)
        assert RecoveryStore(lane.store).park_quarantined(sid, 100, before=50)
    control = lane.client.collection(f'{lane.store.namespace}_control').document(RECOVERY_PARKED_EMPTY_ASR_CURSOR)
    control.set({'hour_bucket': 1, 'hour_count': cap - 1})
    ready = Barrier(2, timeout=15)

    def funded(*args, **kwargs):
        ready.wait()
        return True

    monkeypatch.setattr(module, 'sync_allowed', funded)
    monkeypatch.setattr(module.upload_entitlement, 'classify', lambda _uid: 'paid')
    outcomes = Mock()
    monkeypatch.setattr(module, 'count_parked_empty_asr', outcomes)
    sweepers = [module.QuarantineRecovery(lane.store, Mock(), clock=lambda: 3601) for _ in range(2)]
    # Start on different jobs, so only the shared count can serialize the two admissions.
    monkeypatch.setattr(sweepers[1], '_empty_asr_unit_offset', 1)
    dispatch = Mock(return_value='queued')
    for sweeper in sweepers:
        sweeper.dispatch = dispatch
    with ThreadPoolExecutor(max_workers=2) as workers:
        list(workers.map(lambda sweeper: sweeper.sweep(), sweepers))
    assert sorted(call.args[0] for call in outcomes.call_args_list) == ['queued', 'rate_limited']
    dispatch.assert_called_once()
    assert control.get().to_dict()['hour_count'] == cap
    assert sum('empty_asr_unparked_at' in jobs.document(sid).get().to_dict() for sid in batch.ids) == 1
