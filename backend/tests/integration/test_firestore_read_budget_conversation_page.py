"""Read budget for one real conversation-list request on the Firestore emulator."""

from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from uuid import uuid4
import os

from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import _client
from models.conversation import Conversation
from models.structured import Structured
from routers import conversations as conversations_router
from testing.firestore_read_budget import delta_reads, read_budget, request_read_trace, snapshot_reads

pytestmark = pytest.mark.integration

_PAGE_LIMIT = 100


def _seed_conversations(client, uid: str, count: int) -> None:
    user = client.collection('users').document(uid)
    conversations = user.collection('conversations')
    projection_rows = user.collection('conversation_list_rows')
    batch = client.batch()
    for index in range(count):
        created_at = datetime(2026, 1, 1, tzinfo=timezone.utc) - timedelta(minutes=index)
        conversation = Conversation(
            id=f'conversation-{index:03}',
            created_at=created_at,
            started_at=None,
            finished_at=None,
            structured=Structured(title=f'Synthetic notes {index}', overview=''),
            status='completed',
            discarded=False,
        ).model_dump(mode='python')
        batch.set(conversations.document(conversation['id']), conversation)
        batch.set(
            projection_rows.document(conversation['id']),
            {'conversation_id': conversation['id'], 'created_at': created_at, 'deleted': False},
        )
    batch.set(user.collection('list_serving_versions').document('conversations'), {'version': '0' * 32})
    batch.commit(timeout=30)


@pytest.mark.parametrize('limit', [1, 50, _PAGE_LIMIT])
@pytest.mark.parametrize('history', [None, 'other', 'conversation-000'])
def test_conversation_list_page_read_budget(monkeypatch, limit, history):
    host = os.getenv('FIRESTORE_EMULATOR_HOST', '')
    if not host:
        pytest.skip('requires a dedicated loopback Firestore emulator')
    assert urlsplit(f'http://{host}').hostname in {'127.0.0.1', 'localhost', '::1'}

    client = firestore.Client(project=f'demo-read-budget-page-{uuid4().hex[:8]}', credentials=AnonymousCredentials())
    uid = f'synthetic-read-budget-{uuid4().hex}'
    monkeypatch.setattr(_client, '_firestore_client', client)
    refill = history == 'conversation-000'
    _seed_conversations(client, uid, _PAGE_LIMIT + int(refill))
    if history:
        client.document(f'users/{uid}/deleted_conversations/{history}').set({'deleted_at': datetime.now(timezone.utc)})

    app = FastAPI()
    app.include_router(conversations_router.router)
    app.dependency_overrides[conversations_router.auth.get_current_user_uid] = lambda: uid
    with TestClient(app) as http:
        before = snapshot_reads()
        with request_read_trace() as trace:
            response = http.get(
                '/v1/conversations',
                params={'limit': limit},
                headers={'If-None-Match': 'W/"lp1-retired-validator"'},
            )
        delta = delta_reads(before)

    assert response.status_code == 200, response.text
    start = int(refill)
    assert [row['id'] for row in response.json()] == [f'conversation-{i:03}' for i in range(start, start + limit)]
    assert 'etag' not in response.headers
    assert trace.reads > 0, 'read-budget harness bug: conversation request recorded zero Firestore reads'
    assert delta.reads > 0, 'read-budget harness bug: counter delta recorded zero Firestore reads'

    budget, _ = read_budget('conversation_list_page')
    fixed_overhead_budget = budget - _PAGE_LIMIT
    # One empty deletion-marker query is billed even when it returns no rows.
    # The page must still contain all 100 requested conversations.
    # If that probe finds history, one query per 30 IDs checks the actual page.
    probes = (limit + 29) // 30 if history and limit >= 10 else 0
    # One extra row and its point check refill the slot left by the first item.
    ceiling = limit + fixed_overhead_budget + probes + (2 if refill else 0)
    print(
        f'conversation_list_page: measured={trace.reads:g} reads/page '
        f'(limit={limit}, history={history}, overhead={trace.reads - limit:g}, budget={ceiling})'
    )
    assert fixed_overhead_budget == 1
    assert trace.reads <= ceiling, (
        f'conversation_list_page: measured {trace.reads:g} Firestore reads exceeds budget '
        f'{ceiling} per page; caller deltas={delta.by_caller}'
    )
    client.close()
