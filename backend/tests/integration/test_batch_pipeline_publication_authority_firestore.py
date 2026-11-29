"""Worker emulator checks for publication authorities and the sync assignment writer."""

import os
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
from unittest.mock import MagicMock
from uuid import uuid4

from google.api_core.exceptions import Aborted
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database.batch_pipeline_projection_protocol import ProjectionBlocked
from database.batch_pipeline_publication_authority import (
    ActivationOperations,
    record_oversized_row_custody,
    routing_ref,
    run_activation_transaction,
)
from utils.sync.assignment import assign_in_transaction


@pytest.fixture
def client():
    host = os.environ.get('FIRESTORE_EMULATOR_HOST')
    if not host:
        pytest.skip('requires the Firestore emulator')
    assert urlparse(f'//{host}').hostname in {'127.0.0.1', 'localhost', '::1'}
    with_client = firestore.Client(project=f'demo-pub-{uuid4().hex[:12]}', credentials=AnonymousCredentials())
    yield with_client
    with_client.close()


def test_mcp_detail_reads_active_revision_before_and_during_copy(client, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from database import conversations
    from routers import mcp_sse
    from utils.mcp_server import transport
    from utils.mcp_server.auth import MCPAuthContext

    uid = uuid4().hex
    monkeypatch.setenv('BATCH_PUBLICATION_PILOT_OWNER', uid)
    monkeypatch.setattr(conversations, 'get_firestore_client', lambda: client)
    for name in (
        'check_rate_limit_inline',
        'check_rate_limit_context',
        'log_mcp_request',
        'schedule_mcp_active',
        'schedule_mcp_tool_call',
    ):
        monkeypatch.setattr(transport, name, MagicMock())
    auth = MagicMock()
    monkeypatch.setattr(transport, 'authenticate_mcp_request', auth)
    app = FastAPI()
    app.include_router(mcp_sse.router)

    def detail(cid, *, caller=uid, scopes=('conversations.read',)):
        auth.return_value = MCPAuthContext(uid=caller, auth_type='oauth', scopes=list(scopes), client_id='synthetic')
        with TestClient(app) as http:
            response = http.post(
                '/v1/mcp',
                json={
                    'jsonrpc': '2.0',
                    'id': 1,
                    'method': 'tools/call',
                    'params': {'name': 'get_conversation_by_id', 'arguments': {'conversation_id': cid}},
                },
            )
        assert response.status_code == 200
        return response.json()

    owner = client.collection('users').document(uid)
    owner.set({'data_protection_level': 'standard'})
    canonical = owner.collection('conversations')
    route = routing_ref(client, uid)
    manifest = route.collection('publications').document('candidate')
    manifest.set(
        {
            'owner_uid': uid,
            'privacy_generation': 0,
            'bindings': {
                'new': {'revision': 2, 'sources': ['source']},
                'other': {'revision': 3, 'sources': ['source']},
            },
        }
    )

    def row(cid, revision):
        return {
            'id': cid,
            'owner_uid': uid,
            'status': 'processing',
            'processing_deferred': True,
            'data_protection_level': 'standard',
            'sync_content_revision': revision,
            'transcript_segments': [{'id': 'speech', 'text': f'Revision {revision}', 'start': 0, 'end': 1}],
        }

    canonical.document('source').set(row('source', 1))
    manifest.collection('rows').document('new').set(row('new', 2))
    manifest.collection('rows').document('other').set(row('other', 3))
    assert detail('new')['result']['isError']
    route.set({'active_publication': 'candidate'})

    reads = []
    writes = []
    original_get = firestore.DocumentReference.get
    original_commit = firestore.Transaction._commit

    def counted_get(ref, *args, **kwargs):
        if kwargs.get('transaction') is not None:
            reads.append(ref.path)
        return original_get(ref, *args, **kwargs)

    monkeypatch.setattr(firestore.DocumentReference, 'get', counted_get)

    def counted_commit(transaction):
        writes.extend(transaction._write_pbs)
        return original_commit(transaction)

    monkeypatch.setattr(firestore.Transaction, '_commit', counted_commit)

    def assert_winner(cid, revision):
        reads.clear()
        row = detail(cid)['result']['structuredContent']['conversation']
        assert row['transcript_segments'][0]['text'] == f'Revision {revision}'
        assert len(reads) == len(set(reads)) == 10
        assert not writes

    assert_winner('new', 2)
    assert detail('new', caller='different-owner')['result']['isError']
    without_scope = detail('new', scopes=('memories.read',))
    assert 'conversation' not in without_scope.get('result', {}).get('structuredContent', {})
    canonical.document('new').set(row('new', 1))
    assert_winner('new', 2)
    assert_winner('other', 3)
    manifest.collection('rows').document('other').update({'owner_uid': 'different-owner'})
    assert detail('other')['result']['isError']
    manifest.collection('rows').document('other').update({'owner_uid': uid, 'sync_content_revision': 2})
    assert detail('other')['result']['isError']
    # Even with an older canonical copy available, an erased binding cannot fall back.
    owner.collection('deleted_conversations').document('source').set({})
    assert detail('new')['result']['isError']
    owner.collection('deleted_conversations').document('source').delete()
    client.collection('account_deletions').document(uid).set({'wipe_status': 'queued'})
    assert detail('new')['result']['isError']


def test_pending_segment_flush_is_fenced_while_publication_is_active(client, monkeypatch):
    from database import conversations

    uid = uuid4().hex
    monkeypatch.setenv('BATCH_PUBLICATION_PILOT_OWNER', uid)
    monkeypatch.setattr(conversations, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(conversations, 'db', client)
    owner = client.collection('users').document(uid)
    owner.set({'data_protection_level': 'standard'})
    target = owner.collection('conversations').document('live')
    target.set({'id': 'live', 'owner_uid': uid, 'status': 'processing', 'data_protection_level': 'standard'})
    route = routing_ref(client, uid)

    def flush(text):
        segments = [{'id': uuid4().hex, 'text': text, 'start': 0, 'end': 1, 'is_user': False}]
        return conversations.update_conversation_segments(
            uid,
            'live',
            segments,
            live_segments=segments,
            firestore_client=client,
        )

    assert flush('Pending speech drained before activation')
    before = target.get().to_dict()
    route.set({'active_publication': 'candidate'})
    assert flush('Late flush') is False
    with pytest.raises(ProjectionBlocked, match='must drain'):
        conversations.update_conversation(uid, 'live', {'starred': True})
    assert target.get().to_dict() == before


def test_assignment_fences_absent_id_and_index(client, monkeypatch):
    uid = uuid4().hex
    monkeypatch.setenv('BATCH_PUBLICATION_PILOT_OWNER', uid)
    owner = client.collection('users').document(uid)
    route = routing_ref(client, uid)
    start = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)
    incoming = {
        'id': 'new',
        'started_at': start,
        'finished_at': start + timedelta(seconds=20),
        'status': 'processing',
        'source': 'omi',
        'transcript_segments': [{'id': 'audio', 'start': 0, 'end': 20, 'text': 'Synthetic speech.'}],
    }

    @firestore.transactional
    def assign(tx):
        return assign_in_transaction(tx, owner, incoming, decode=deepcopy, encode=deepcopy, invalidate=lambda _: None)

    route.set({'active_publication': 'fixture'})
    with pytest.raises(ProjectionBlocked, match='must drain'):
        assign(client.transaction())
    assert not owner.collection('conversations').document('new').get().exists
    assert not list(owner.collection('sync_assignment').stream())

    # An incompatible writer can still successfully change a guarded owner.
    owner.collection('conversations').document('unguarded').set({'id': 'unguarded'})
    assert owner.collection('conversations').document('unguarded').get().exists

    route.delete()
    assigned, created, _ = assign(client.transaction())
    assert created
    assert owner.collection('conversations').document(assigned['id']).get().exists
    assert set(doc.id for doc in owner.collection('sync_assignment').stream()) == {'recent', '2026-11-20'}


def test_budget_counts_absence_retries_and_exact_receipt(client, monkeypatch):
    table = client.collection('publication_test')
    receipt = table.document('receipt')
    original_commit = firestore.Transaction._commit
    commits = []

    def abort_once(transaction):
        commits.append(None)
        if len(commits) == 1:
            transaction._rollback()
            raise Aborted('synthetic retry at commit boundary')
        return original_commit(transaction)

    monkeypatch.setattr(firestore.Transaction, '_commit', abort_once)

    def activate(attempt):
        if attempt.read(receipt).exists:
            return
        for i in range(275):
            ref = table.document(str(i))
            assert not attempt.read(ref).exists
            assert not attempt.read(ref).exists
        for i in range(11):
            attempt.transaction.set(table.document(str(i)), {'fixture': True})
        attempt.transaction.create(receipt, {'publication': 'fixture'})

    attempts = []
    run_activation_transaction(client, activate, attempts)
    assert attempts == [ActivationOperations(276, 12), ActivationOperations(276, 12, committed=True)]

    # Discard the successful outcome and retry by the exact receipt.
    replay = []
    run_activation_transaction(client, activate, replay)
    assert replay == [ActivationOperations(1, 0, committed=True)]


def test_oversized_refusal_retains_the_exact_staged_artifact(client):
    job = client.collection('publication_test').document('job')
    artifact = {'object': 'result.json', 'generation': '1234'}
    job.set({'owner_id': 'owner', 'state': 'result_ready', 'result': artifact})
    with pytest.raises(ProjectionBlocked, match='lost its staged result binding'):
        record_oversized_row_custody(client, job, owner_id='owner', artifact={'generation': '5678'})
    assert 'publication_custody' not in job.get().to_dict()
    record_oversized_row_custody(client, job, owner_id='owner', artifact=artifact)
    recorded = job.get().to_dict()
    assert recorded['state'] == 'result_ready'
    assert recorded['result'] == recorded['publication_custody']['artifact'] == artifact
    assert recorded['publication_custody']['reason'] == 'canonical_row_too_large'
    record_oversized_row_custody(client, job, owner_id='owner', artifact=artifact)
    assert job.get().to_dict() == recorded


def test_activation_rejects_a_commit_whose_hooks_exceed_the_write_cap(client):
    conversations = client.collection('users').document('owner').collection('conversations')
    table = client.collection('publication_test')
    attempts = []

    def candidate(attempt):
        attempt.transaction.create(conversations.document('new'), {'id': 'new'})
        for i in range(11):
            attempt.transaction.create(table.document(str(i)), {'fixture': True})

    with pytest.raises(ProjectionBlocked, match='native commit budget'):
        run_activation_transaction(client, candidate, attempts)
    assert len(attempts) == 1
    assert attempts[0].buffered_writes > 12
    assert not attempts[0].committed
    assert not conversations.document('new').get().exists
    assert not list(table.stream())
