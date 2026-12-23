"""Real handback and readback against loopback Firestore with synthetic workerd pages."""

import json
import os
from uuid import uuid4

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from scripts import go_handback_continue as tool
from tests.unit.test_go_handback_continue import ROW, seed
from utils.batch_pipeline import go_session


@pytest.mark.integration
def test_canary_then_batch(monkeypatch):
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith('127.0.0.1:'):
        pytest.skip('owned loopback emulator required')
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    client = firestore.Client(project='demo-handback-' + uuid4().hex[:8], credentials=AnonymousCredentials())
    store = tool.FirestoreStore('batch_pipeline_test_handback', firestore_client=client)
    rows = [ROW, ['second-owner', *ROW[1:]]]
    client.document('rollout_cohorts/_ramp').set(
        {
            'schema_version': 1,
            'revision': 12,
            'envs': {'prod': {'locked_by': 'release', 'percents': {tool.go_batch.GO_BATCH_BUCKET_PERCENT: 0}}},
        }
    )
    for uid, _, _ in rows:
        for path, data in seed(uid, namespace=store.namespace).items():
            client.document(*path).set(data, merge=True)

    calls = []

    def seal(method, path, uid, payload):
        assert (method, path) == ('POST', '/internal/batch/session-seal')
        request = json.loads(payload)
        assert request['epoch'] == 7
        calls.append((uid, request['after']))
        receipts = []
        if len(calls) == 1:
            receipts.append({'content_id': 'b' * 64, 'handle': 'bp_go_' + 'c' * 64, 'cancelled': True})
        return {'version': 1, 'drained': True, 'epoch': 7, 'receipts': receipts}

    monkeypatch.setattr(go_session, '_call', seal)
    try:
        assert tool.run(store, [12, rows]) == 'eligible'
        assert not calls
        assert tool.run(store, [12, rows[:1]], 'canary') == 'complete'
        assert tool.run(store, [12, rows], 'batch') == 'complete'
        assert calls == [(ROW[0], ROW[2]), (ROW[0], 'b' * 64), (rows[1][0], ROW[2])]
        for uid, epoch, _ in rows:
            assert tool.fence.owner_reference(store, uid).get().to_dict() == {
                'batch_engine': 'python',
                'batch_engine_epoch': epoch + 1,
            }
        assert tool.sync_content_document(client, ROW[0], 'b' * 64).get().get('status') == 'owner_cancelled'
    finally:
        client.close()
