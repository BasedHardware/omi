"""Exercise memory list verification with dense synthetic history on loopback Firestore."""

from datetime import datetime, timedelta, timezone
from functools import partial

from fastapi import FastAPI
from fastapi.testclient import TestClient

from database._client import get_firestore_client
from routers import memories
from tests.integration.test_reader_source_state import store, world as world
from tests.integration.test_recording_intervals_emulator import DAY, recording, span
from utils.other.account_gate_app import register_account_gate_handlers


def test_memory_pages_require_complete_evidence_in_dense_windows(world, monkeypatch):
    monkeypatch.setenv('MEMORY_V3_CURSOR_SECRET', 'synthetic')
    app = FastAPI()
    register_account_gate_handlers(app)
    app.include_router(memories.router)
    app.dependency_overrides[memories.auth.get_current_user_uid] = lambda: world.uid

    docs = world.documents
    target = store(world, 'sync')
    for line in target['transcript_segments']:
        line['speaker_id_scope'] = 'sync:wal-1'
    docs.document('sync').set(target)
    now = datetime.now(timezone.utc)
    for i in range(3):
        at = now - timedelta(seconds=i)
        docs.parent.collection('memories').document(str(i)).set(
            dict(
                id=str(i),
                conversation_id='sync',
                created_at=at,
                updated_at=at,
                content='synthetic',
                category='work',
                data_protection_level='standard',
                reviewed=False,
            )
        )

    def seed(prefix, start, stop, row):
        for first in range(start, stop, 400):
            batch = get_firestore_client().batch()
            for index in range(first, min(first + 400, stop)):
                batch.set(docs.document(f'{prefix}-{index}'), row)
            batch.commit()

    # More than eight full pages tied on the same cursor timestamp.
    seed('plain', 0, 1040, {'started_at': DAY})
    old = dict(started_at=DAY - timedelta(days=10), deleted_spans=[span(-864000, -863999)])
    seed('cut', 0, 65, old)
    with TestClient(app) as http:

        def page(limit, offset=0):
            response = http.get(f'/v3/memories?limit={limit}&offset={offset}')
            assert response.status_code == 200
            assert 'X-Omi-List-Truncated' not in response.headers
            assert [item['id'] for item in response.json()] == ['0', '1', '2'][offset:]

        page(8)
        page(5000)
        seed('cut', 65, 129, old)
        page(8, offset=1)
        page(5000)
        with monkeypatch.context() as limited:
            limited.setattr(
                memories,
                'list_read_budget_for_request',
                partial(memories.list_read_budget_for_request, max_documents=900),
            )
            assert http.get('/v3/memories?limit=8').status_code == 503
        docs.document('late').set(
            recording(
                'late',
                DAY + timedelta(seconds=1),
                2,
                deleted_spans=[span(1, 6)],
                transcript_segments=b'damaged',
                transcript_segments_compressed=True,
            )
        )
        assert http.get('/v3/memories?limit=8').status_code == 503
