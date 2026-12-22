"""Account data outside users/{uid}: the declared list drives erase and verify, on the Firestore emulator.

Run: firebase emulators:exec --only firestore --project demo-omi \
  "pytest tests/integration/test_owner_data_registry_emulator.py"
"""

from datetime import datetime, timezone
import os
from uuid import uuid4

from google.api_core.exceptions import NotFound
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import dream_feedback
from database import owner_data_registry as registry

pytestmark = pytest.mark.integration


def _delete_collection(collection, client):
    for document in collection.list_documents():
        for child in document.collections():
            _delete_collection(child, client)
        document.delete()


def _seed(client, uid):
    refs = []
    for collection, field, _ in registry.owner_stores():
        if field is None:
            document = client.collection(collection).document(uid)
            document.set({'kept': True})
            nested = document.collection('nested').document('row')
            nested.set({'kept': True})
            refs += [document, nested]
        else:
            document = client.collection(collection).document(f'{uid}-row')
            document.set({field: uid})
            refs.append(document)
    return refs


def _client():
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('loopback emulator required; no cloud fallback')
    return firestore.Client(project=f'demo-owner-{uuid4().hex[:8]}', credentials=AnonymousCredentials())


def test_every_declared_store_is_erased_and_verified_without_touching_another_owner():
    client = _client()
    declared = {collection for collection, _, _ in registry.owner_stores()}
    assert {'testers', 'dream_users', 'analytics', 'import_jobs', 'x_connector_users'} <= declared
    uid, other = f'gone-{uuid4().hex[:8]}', f'stays-{uuid4().hex[:8]}'
    _seed(client, uid)
    kept = _seed(client, other)

    assert set(registry.remaining_owner_records(uid, client)) == declared
    registry.erase_owner_records(uid, client, _delete_collection)
    registry.erase_owner_records(uid, client, _delete_collection)  # idempotent

    assert registry.remaining_owner_records(uid, client) == []
    assert all(reference.get().exists for reference in kept)


def test_ratings_outlive_the_account_once_and_without_anything_pointing_back(monkeypatch):
    client = _client()
    uid = f'gone-{uuid4().hex[:8]}'
    when = datetime(2026, 12, 22, 14, 35, 12, 123456, tzinfo=timezone.utc)
    day = datetime(2026, 12, 22, tzinfo=timezone.utc)
    identifying = {
        'uid': uid,
        'id': f'id-{uid}',
        'message_id': 'message-1',
        'memory_id': 'conversation-1',
        'target_id': 'message-1',
        'chat_session_id': 'session-1',
        'related_conversation_id': 'conversation-1',
        'app_id': 'app-1',
        'comment': 'free text',
        'trace_id': 'trace-1',
        'correlation_id': 'correlation-1',
        'feedback_id': 'device-feedback-1',
        'langsmith_run_id': 'run-1',
        'target_created_at': when,
    }
    analytics = {'type': 'chat_message', 'value': -1, 'notification_kind': 'mentor'}
    event = {'surface': 'chat_text', 'target_kind': 'chat_message', 'value': 1, 'model_name': 'model-a'}
    originals = {'analytics': analytics, 'feedback_events': event}
    for collection, kept in originals.items():
        client.collection(collection).document(f'seed-{uid}').set({**identifying, **kept, 'created_at': when})

    # A commit that never lands leaves the original and no copy.
    def interrupted(self, *args, **kwargs):
        raise RuntimeError('interrupted')

    with monkeypatch.context() as patch:
        patch.setattr(firestore.WriteBatch, 'commit', interrupted)
        with pytest.raises(RuntimeError):
            registry.erase_owner_records(uid, client, _delete_collection)
    assert [row.id for row in client.collection('analytics').stream()] == [f'seed-{uid}']

    # A second wipe holding a page it read before the first one finished cannot copy it again.
    stale = registry._matches(client, 'analytics', 'uid', uid, 10, ('value',))
    registry.erase_owner_records(uid, client, _delete_collection)
    real = registry._matches
    pages = iter([stale])
    with monkeypatch.context() as patch:
        patch.setattr(registry, '_matches', lambda *a: next(pages, []) if a[1] == 'analytics' else real(*a))
        with pytest.raises(NotFound):
            registry.erase_owner_records(uid, client, _delete_collection)
    registry.erase_owner_records(uid, client, _delete_collection)

    for collection, kept in originals.items():
        [row] = client.collection(collection).stream()
        assert row.to_dict() == {**kept, 'created_at': day}
        assert uid not in row.id and row.id != f'seed-{uid}'
    assert registry.remaining_owner_records(uid, client) == []


def test_cost_rows_stay_but_no_longer_name_the_account():
    client = _client()
    uid = f'gone-{uuid4().hex[:8]}'
    row = client.collection('llm_gateway_attempts').document('attempt-1')
    row.set({'user_uid': uid, 'feature': 'chat', 'estimated_cost_micro_usd': 7})

    registry.erase_owner_records(uid, client, _delete_collection)
    registry.erase_owner_records(uid, client, _delete_collection)

    assert row.get().to_dict() == {'feature': 'chat', 'estimated_cost_micro_usd': 7}
    assert registry.remaining_owner_records(uid, client) == []


def test_dream_feedback_rows_of_every_week_are_erased_and_nobody_elses(monkeypatch):
    client = _client()
    salt = 's' * 32
    monkeypatch.setenv('DREAM_AGENT_FEEDBACK_SALT', salt)
    uid, other = f'gone-{uuid4().hex[:8]}', f'stays-{uuid4().hex[:8]}'
    now = datetime(2027, 8, 1, tzinfo=timezone.utc)  # more than 30 weeks, so more than one `in` filter
    rows = client.collection('dream_feedback')
    for week in ('2026-W41', '2026-W52', '2027-W30'):
        for owner in (uid, other):
            rows.document(f'{owner}-{week}').set({'distinct': dream_feedback._distinct(salt, week, owner)})

    dream_feedback.erase(uid, client, now=now)

    assert sorted(row.id for row in rows.stream()) == [f'{other}-{w}' for w in ('2026-W41', '2026-W52', '2027-W30')]
