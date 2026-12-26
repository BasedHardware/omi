"""The change journal, the task sync feed and the pre-pairing mark, with a real database."""

from datetime import datetime, timedelta, timezone
import os
from urllib.parse import urlparse
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import _client, review_changes as journal, review_store as store
from database.action_item_sync import get_action_items_sync_page
from models.review import ReviewChange
from routers import review as router

pytestmark = pytest.mark.integration
NOW = datetime.now(timezone.utc)


@pytest.fixture
def harness(monkeypatch):
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if urlparse(f'//{host}').hostname not in {'127.0.0.1', 'localhost', '::1'}:
        pytest.fail('Loopback Firestore emulator is required')
    db = firestore.Client(project='demo-review-early', credentials=AnonymousCredentials())
    monkeypatch.setattr(_client, '_firestore_client', db)
    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'on')
    uid = uuid4().hex
    user = db.collection('users').document(uid)
    user.set({'data_protection_level': 'standard'})
    user.collection('task_intelligence_control').document('state').set({'account_generation': 3})
    app = FastAPI()
    app.include_router(router.router)
    app.dependency_overrides[router.auth.get_current_user_uid] = lambda: uid
    with TestClient(app) as client:
        yield client, uid, user
    db.close()


@pytest.mark.parametrize('exact', [False, True])
@pytest.mark.parametrize(
    'mark', [{'pre_pairing_quarantined': True}, {'home_hidden_reason': 'pre_account_untrusted_capture'}]
)
def test_journal_leaves_a_recording_with_the_pre_pairing_mark_alone(harness, exact, mark):
    client, uid, user = harness
    target = user.collection('conversations').document('target')
    target.set({'user_title': 'Before'})
    edits = [journal.AgentEdit(collection='conversations', document_id='target', patch={'user_title': 'After'})]

    def record(name):
        change = ReviewChange(change_id=name, kind='title_conversation', title='An edit', created_at=NOW)
        journal.record_agent_change(uid, change, edits, edit_key=name, exact_undo=exact)

    record('change')
    target.update(mark)
    before = target.get().to_dict()
    # Redo asks for what is already so, and is refused all the same.
    for action in ('undo', 'redo'):
        assert client.post(f'/v1/review/changes/change/{action}').status_code == 409
    assert journal.list_changes(uid).changes == []
    with pytest.raises(store.ReviewConflict):
        record('second')
    assert target.get().to_dict() == before
    target.update({name: firestore.DELETE_FIELD for name in mark})
    assert client.post('/v1/review/changes/change/undo').status_code == 200
    target.update(mark)
    for action in ('redo', 'undo'):
        assert client.post(f'/v1/review/changes/change/{action}').status_code == 409
    after = target.get().to_dict()
    assert after['user_title'] == 'Before' and mark.items() <= after.items()


@pytest.mark.parametrize('limit', [1, 2, 10])
def test_the_task_feed_moves_on_past_hidden_tasks(harness, limit):
    _http, uid, user = harness
    for number, name in enumerate(['a-hidden', 'b', 'c-hidden', 'd-hidden', 'e-hidden', 'f', 'g', 'h-hidden']):
        mark = {'pre_pairing_quarantined': True} if name.endswith('hidden') else {}
        task = {'description': name, 'completed': False, 'created_at': NOW, 'updated_at': NOW + timedelta(hours=number)}
        user.collection('action_items').document(name).set({**task, **mark})
    names, resumes, after = [], [], None
    for _page in range(5):
        rows, after = get_action_items_sync_page(uid, limit=limit, after=after)
        names += [row['id'] for row in rows]
        if after is None:
            break
        resumes.append(after[1])
    assert names == ['b', 'f', 'g']
    assert resumes == {1: ['b', 'f'], 2: ['f'], 10: []}[limit]
