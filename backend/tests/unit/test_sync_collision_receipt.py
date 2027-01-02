"""A retry uses the phone's original basename even after POST normalized it."""

import json
import os
from uuid import uuid4

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from database import _client
from database.sync_ledger import sync_content_ledger_ref
from utils.sync import wal_receipt_lookup as lookup
from utils.sync.content_id import sync_content_id_from_claims


@pytest.mark.skipif(
    not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:')),
    reason='loopback Firestore emulator required',
)
def test_collision_receipt_uses_staged_name(monkeypatch):
    client = firestore.Client(project='demo-sync-receipt', credentials=AnonymousCredentials())
    monkeypatch.setenv('SYNC_CONTENT_ID_SECRET', 'fixture')
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setattr(_client, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(lookup, 'admit_sync_job_poll', lambda uid: True)
    uid = 'synthetic-' + uuid4().hex
    content = sync_content_id_from_claims(uid, [('phone_u2_1800000000.bin', 'a' * 64)])
    sync_content_ledger_ref(client, uid, content).set({'dispatch_protocol': 'batch_v1', 'job_id': 'bp_fixture'})
    status = {'job_id': 'bp_fixture', 'status': 'queued', 'total_files': 1, 'total_segments': 1, 'poll_after_ms': 500}
    monkeypatch.setattr(lookup, 'get_durable_job_status', lambda *args, **kwargs: status)
    claim = {'name': 'phone_1800000000_u2.bin', 'sha256': 'a' * 64}
    response = lookup.accepted_wal_receipt(uid, [claim])
    assert response.status_code == 202
    assert json.loads(response.body) == status
    assert lookup.accepted_wal_receipt(uid, [{**claim, 'sha256': 'b' * 64}]).status_code == 204
