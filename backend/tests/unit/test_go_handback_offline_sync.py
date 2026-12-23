"""A synthetic disconnected phone retries through the production intake after a seal-only transfer."""

from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from config import go_batch
from database.batch_engine_pin import EnginePin
from scripts.go_handback_screen import ReconciliationRequired
from tests.unit.test_batch_pipeline_intake import cohort, one_unit, upload_arguments, vad_intake  # noqa: F401
from tests.unit.test_go_handback_job import OWNER, ROW, flow, owner_clock, plane, start, task  # noqa: F401
from utils.batch_pipeline import go_session, go_session_intake, intake
from utils.batch_pipeline.scheduler import owner_key


@pytest.fixture
def transferred(flow):
    assert flow.execute() == 'verified'
    return flow


@pytest.mark.asyncio
@pytest.mark.parametrize('cached_ramp', [0, 100])
@pytest.mark.parametrize('case', ['new', 'committed', 'cancelled', 'unresolved', 'deleted'])
async def test_offline_retry_after_python_transfer(transferred, vad_intake, monkeypatch, case, cached_ramp):
    # Use the real handback's owner and content documents. The synthetic
    # artifact writer and scheduler use logical table keys in MemoryStore.
    sql = transferred.source
    fire = transferred.fire
    store, _, classify, _ = vad_intake
    uid = ROW[0]
    owner = ('owners', owner_key(uid))
    store.rows[owner] = deepcopy(fire.rows[OWNER])
    key, handle, _ = sql['receipts'][0 if case == 'cancelled' else 1]
    content = 'f' * 64 if case == 'new' else key
    ledger = ('content', f'{uid}/{content}')
    stored = fire.rows.get(('users', uid, 'sync_content_ledger', content))
    if stored is not None:
        store.rows[ledger] = deepcopy(stored)
    monkeypatch.setattr(go_batch, 'runtime_percent', lambda *a, **kw: cached_ramp)
    with monkeypatch.context() as stage:
        stage.setenv('OMI_ENV_STAGE', 'prod')  # Strict fixture's namespace
        pin = await go_session_intake.admission_pin(uid, fire.store)
    # At zero, the route skips the pin read. The admission transaction must
    # still preserve the actual owner epoch and respect old Go receipts.
    assert pin == (EnginePin('python', 8) if cached_ramp else EnginePin())
    args = dict(upload_arguments(), content_id=content, routing_pin=pin)
    if case == 'deleted':
        args['conversation_id'] = 'erased'
        fire.rows[('users', uid, 'deleted_conversations', 'erased')] = {'deleted': True}
        monkeypatch.setattr(
            store,
            'run_read_only',
            lambda callback: callback(
                SimpleNamespace(client=fire.db, transaction=fire.db.transaction(), read_budget=None)
            ),
            raising=False,
        )
    complete = dict(
        job_id=handle, status='completed', total_files=1, total_segments=1, poll_after_ms=0, lane='backfill'
    )
    status = Mock(side_effect=[None, complete] if case == 'unresolved' else None, return_value=complete)
    monkeypatch.setattr(go_session, 'status', status)
    monkeypatch.setattr(intake, 'admit_session_upload', Mock(side_effect=AssertionError('unexpected Go submission')))
    monkeypatch.setenv('BATCH_PIPELINE_INTAKE_SILENCE_DROP_ENABLED', 'false')
    decode = Mock(side_effect=one_unit)
    first = await intake.accept_upload(**args, decode=decode)
    assert first is not None
    if case == 'unresolved':
        assert first.status_code == 503 and first.headers['Retry-After'] == '30'
        assert store.rows[ledger] == stored and not any(t == 'jobs' for t, _ in store.rows)
    args['job_id'] = 'next-attempt'
    second = await intake.accept_upload(**args, decode=decode)
    assert second is not None
    assert second.status_code == (409 if case == 'deleted' else 202)
    if case != 'unresolved':
        assert first.status_code == second.status_code and first.body == second.body
    assert sum(t == 'jobs' for t, _ in store.rows) == int(case == 'new')
    if case == 'new':
        assert store.rows[ledger]['job_id'] == 'bp_retry'
        assert store.rows[ledger]['dispatch_protocol'] == 'batch_v1'
        assert store.rows[owner]['batch_engine_epoch'] == 8 and store.rows[owner]['batch_engine'] == 'python'
        decode.assert_called_once()
        classify.assert_called_once()
    else:
        decode.assert_not_called()
        assert store.rows[ledger] == stored
        if case != 'deleted':
            body = json.loads(second.body)
            assert body['job_id'] == handle
            if case == 'cancelled':
                assert body['reason_code'] == 'owner_cancelled'
    assert status.call_count == (2 if case in {'committed', 'unresolved'} else 0)
    intake.admit_session_upload.assert_not_called()
    fire.seal.assert_not_called()


@pytest.mark.asyncio
async def test_disconnected_phone_cannot_take_over_an_interrupted_transfer(flow, monkeypatch):
    inventory = flow.inventory

    def stop():
        if flow.fire.rows[OWNER]['batch_engine'] == 'to_python':
            raise TimeoutError
        return inventory()

    flow.inventory = stop
    with pytest.raises(ReconciliationRequired):
        flow.execute()
    before = deepcopy(flow.fire.rows)
    assert before[OWNER]['batch_engine'] == 'to_python'
    monkeypatch.setattr(go_session_intake, 'session_cohort_contains', lambda _: True)
    with pytest.raises(go_session_intake.GoAdmissionUnavailable):
        await go_session_intake.admission_pin(ROW[0], flow.fire.store)
    assert before == flow.fire.rows
    flow.fire.seal.assert_not_called()
