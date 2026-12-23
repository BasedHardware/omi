"""An owner stuck between Go and Python keeps settling the recordings Python owns (SCA-7612).

The pin is ``to_python`` and Go still holds other work, so the handback cannot finish. Only the
recording's own Go fence decides: a Python-owned ``batch_live_v1`` upload settles in Python, a Go-owned
one waits, and an ordinary upload waits as before.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock

from fastapi.responses import JSONResponse
import pytest

from config.policy import BatchUnitPolicy
from config.record_audio import record_identity
from database.batch_engine_pin import EnginePin
from routers import sync as router
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_batch_go_pinned_record_guard import _pinned_router, _post  # pyright: ignore[reportPrivateUsage]
from tests.unit.test_go_intake_pause import OPEN, clock, serving  # noqa: F401  (pytest fixture)
from tests.unit.test_live_upload_external_replay_tail import (
    CID,
    GO_FENCE,
    TARGET,
    SyntheticStore,
)
from tests.unit.test_sync_capture_time_skew import (  # noqa: F401  (pytest fixtures)
    _default_skew,  # pyright: ignore[reportPrivateUsage, reportUnusedImport]
    client,  # pyright: ignore[reportUnusedImport]
)
from utils.batch_pipeline import go_session, go_session_intake, live_upload

UID = 'synthetic-uid'  # the router fixture's signed-in owner
CONTENT, _ = record_identity(UID, CID)
# The upload names no device, like the row.
ROW = {**TARGET, 'client_device_id': None}
PARKED = EnginePin('to_python', 4)
PAUSED = {**OPEN, 'open': False}
UNFINISHED = [
    go_session.GoEpochDraining('draining'),
    go_session_intake.GoCustodyConflict('upload already has conflicting durable custody'),
    ConnectionError('go is down'),
]


def _parked(monkeypatch, clock, intake, snapshot, finish, fence=None):
    """The real router, routing and Record upload code over a parked owner; Python settlement is recorded."""
    admission_pin, observe_upload = router.go_session_intake.admission_pin, router.observe_upload
    ordinary = _pinned_router(monkeypatch, BatchUnitPolicy(batch_enabled=True), snapshot)
    monkeypatch.setattr(router.go_session_intake, 'admission_pin', admission_pin)
    monkeypatch.setattr(router, 'observe_upload', observe_upload)
    monkeypatch.setattr(router, 'ramp_admission_policy', lambda uid, policy, **_: policy)
    monkeypatch.setattr(router, 'archive_mobile_batch_raw_files', lambda *a: [])
    monkeypatch.setattr(router.legacy_dark, 'read_ledger_row', lambda uid, content_id: None)
    monkeypatch.setattr(go_session_intake, 'step0_session_cohort_contains', lambda _: False)
    monkeypatch.setattr(go_session_intake, 'owner_pin', lambda uid, store=None: PARKED)
    monkeypatch.setattr(go_session_intake, '_default_pin_store', object)
    monkeypatch.setattr(go_session_intake, 'finish_external_go_handback', finish)
    monkeypatch.setattr(
        live_upload, '_external_replay', AsyncMock(side_effect=AssertionError('Go replay while parked'))
    )
    serving(monkeypatch, clock, percent=0.0, intake=intake)
    rows = {('users', UID): {'private_cloud_sync_enabled': True}, ('users', UID, 'conversations', CID): dict(ROW)}
    rows['users', UID, 'sync_content_ledger', CONTENT] = dict(fence or {})
    store = SyntheticStore('batch_pipeline_prod', firestore_client=StrictFirestore(rows))
    monkeypatch.setattr(live_upload, 'FirestoreStore', lambda namespace: store)
    settle = AsyncMock(return_value=JSONResponse(status_code=202, content={'job_id': 'bp_python'}))
    monkeypatch.setattr(live_upload, '_answer_registered_upload', settle)
    return ordinary, settle


@pytest.mark.parametrize('intake', [OPEN, PAUSED], ids=['open', 'paused'])
@pytest.mark.parametrize('unfinished', UNFINISHED, ids=['draining', 'conflict', 'go_down'])
def test_a_python_owned_recording_settles_while_the_owner_is_parked(client, monkeypatch, clock, intake, unfinished):
    finish = MagicMock(side_effect=unfinished)
    ordinary, settle = _parked(monkeypatch, clock, intake, ROW, finish)
    response = _post(client, conversation_id=CID)
    assert response.status_code == 202, response.text
    assert response.json() == {'job_id': 'bp_python'}
    settle.assert_awaited_once()
    assert ordinary == []
    finish.assert_called_once()  # one handback attempt per upload


@pytest.mark.parametrize('intake', [OPEN, PAUSED], ids=['open', 'paused'])
@pytest.mark.parametrize('age', [60, 7200], ids=['recent', 'old'])
def test_a_go_owned_recording_waits_for_the_handback(client, monkeypatch, clock, intake, age):
    ordinary, settle = _parked(monkeypatch, clock, intake, ROW, MagicMock(side_effect=UNFINISHED[0]), GO_FENCE)
    # Old audio must not turn the wait into a terminal answer.
    monkeypatch.setattr(live_upload, 'record_wait_expired', lambda _: age > 3600)
    response = _post(client, conversation_id=CID)
    assert response.status_code == 503, response.text
    assert response.headers['Retry-After'] == '30'
    settle.assert_not_awaited()
    assert ordinary == []


@pytest.mark.parametrize('snapshot', [{}, {'record_lane_owner': 'batch_sync_v1'}], ids=['no_owner', 'sync_owner'])
def test_any_other_upload_still_waits_for_the_handback(client, monkeypatch, clock, snapshot):
    ordinary, settle = _parked(monkeypatch, clock, OPEN, snapshot, MagicMock(side_effect=UNFINISHED[0]))
    response = _post(client, conversation_id=CID)
    assert response.status_code == 503, response.text
    assert response.json()['code'] == 'sync_batch_unavailable'
    settle.assert_not_awaited()
    assert ordinary == []


@pytest.mark.parametrize('read', ['admission_pin', 'record_upload_pin'])
def test_a_deleted_target_is_never_reported_as_parked(monkeypatch, clock, read):
    serving(monkeypatch, clock, percent=0.0, intake=OPEN)
    monkeypatch.setattr(go_session_intake, 'step0_session_cohort_contains', lambda _: False)
    monkeypatch.setattr(go_session_intake, 'owner_pin', lambda uid, store=None: PARKED)
    blocked = go_session_intake.BatchPrivacyBlocked('conversation_deleted')
    monkeypatch.setattr(go_session_intake, 'finish_external_go_handback', MagicMock(side_effect=blocked))
    with pytest.raises(go_session_intake.BatchPrivacyBlocked):
        asyncio.run(getattr(go_session_intake, read)(UID, store=object(), record_owner='batch_live_v1'))


def test_a_go_custody_read_at_the_record_step_replaces_the_routing_pin(client, monkeypatch, clock):
    """The Record step finds Go custody the first read missed: every later step must see that pin."""
    monkeypatch.setenv('GO_BATCH_RECORD_WAL_ROUTE', 'on')
    snapshot = {'record_lane_owner': 'batch_sync_v1'}
    ordinary, _ = _parked(monkeypatch, clock, OPEN, snapshot, MagicMock(side_effect=AssertionError('handback')))
    monkeypatch.setattr(go_session_intake, 'record_wal_enabled', lambda *a, **k: True)
    monkeypatch.setattr(router.go_session_intake, 'admission_pin', AsyncMock(return_value=EnginePin()))
    monkeypatch.setattr(router.go_session_intake, 'record_upload_pin', AsyncMock(return_value=EnginePin('go', 4)))
    response = _post(client, conversation_id=CID)
    assert response.status_code == 202, response.text
    assert [call['routing_pin'] for call in ordinary] == [EnginePin('go', 4)]
