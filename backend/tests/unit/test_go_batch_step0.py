"""Step 0 handback reports only a validated, parked epoch as draining."""

import sys

import pytest

from database.batch_engine_pin import EnginePin
from database.batch_pipeline_store import FirestoreStore
from scripts import go_batch_step0 as step0
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.batch_pipeline import go_session


@pytest.mark.parametrize(
    'reply,code',
    [
        ({'drained': False}, 2),
        ({'drained': True}, 0),
        ({'drained': False, 'epoch': True}, 1),
        ({'drained': False, 'epoch': 2}, 1),
        ({'drained': False, 'receipts': ['sensitive-path']}, 1),
        (
            {
                'drained': True,
                'receipts': [{'content_id': 'a' * 64, 'handle': 'bp_go_' + 'b' * 64, 'cancelled': False}],
            },
            1,
        ),
        (None, 1),
    ],
)
def test_handback_seal_receipt_and_exit_status(monkeypatch, capsys, reply, code):
    uid = 'synthetic-owner'
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    store = FirestoreStore('batch_pipeline_dev', firestore_client=StrictFirestore({}))
    ref = step0.owner_reference(store, uid)
    ref.create({'batch_engine': 'to_go', 'batch_engine_epoch': 1})
    monkeypatch.setenv('GO_BATCH_SESSION_UID_ALLOWLIST', uid)
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    monkeypatch.setattr(step0, 'production_session_cohort', lambda: True)
    monkeypatch.setattr(step0, 'session_log_configured', lambda: True)
    monkeypatch.setattr(step0, 'FirestoreStore', lambda namespace: store)
    monkeypatch.setattr(sys, 'argv', ['step0', 'handback'])

    def call(method, path, owner, *args):
        assert owner == uid
        if path.endswith('session-ready'):
            if reply is None:
                raise go_session.GoAdmissionUnavailable('sensitive-path Authorization')
            return {'version': 1, 'ready': True}
        assert path.endswith('session-seal')
        assert step0.read_pin(ref.get().to_dict()) == EnginePin('to_python', 1)
        return {'version': 1, 'epoch': 1, 'receipts': [], **reply}

    monkeypatch.setattr(go_session, '_call', call)
    assert step0.main() == code
    out, err = capsys.readouterr()
    assert all(value not in out + err for value in (uid, 'sensitive-path', 'Authorization'))
    if code == 2:
        assert 'status=draining engine=to_python epoch=1' in out and not err
    elif code == 1:
        assert 'refused or incomplete' in err and not out
    else:
        assert out.strip() == 'engine=python epoch=2' and not err
    expected = EnginePin('python', 2) if code == 0 else EnginePin('to_go' if reply is None else 'to_python', 1)
    assert step0.read_pin(ref.get().to_dict()) == expected
