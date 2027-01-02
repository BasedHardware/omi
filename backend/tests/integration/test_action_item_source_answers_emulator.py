"""Deletes, single answers and reminders check a task's sources like the lists; loopback only."""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock

import pytest

from database import action_items as action_items_db
from database import chat_edits
from routers import conversations, developer, staged_tasks, task_recommendations
from tests.integration.test_action_item_list_sources_emulator import HEADERS, TEXT, accept, person, remove  # noqa: F401
from tests.integration.test_action_item_source_readers_emulator import (  # noqa: F401
    CASES,
    add,
    delete,
    suggested,
    unavailable,
)
from utils import mcp_action_items as mcp
from utils import notifications
from utils.messaging import undo
from utils.task_intelligence import candidate_service

NOW = datetime.now(timezone.utc)
DUE = NOW + timedelta(days=1)
sync_reminder = candidate_service._sync_task_reminder


@pytest.fixture
def sent(monkeypatch):
    """What the phone gets: the text of a reminder, or None for a cancelled one."""
    messages = []
    monkeypatch.setattr(
        notifications,
        'send_action_item_update_message',
        lambda *, description, **_: messages.append(description),
    )
    monkeypatch.setattr(notifications, 'send_action_item_deletion_message', lambda **_: messages.append(None))
    return messages


@pytest.fixture
def api_delete(person, delete, monkeypatch):  # noqa: F811
    client, _, uid = person
    key = developer.ApiKeyAuth(uid, ['conversations:write', 'memories:write'], app_id='app', key_id='key')
    client.app.dependency_overrides[developer.get_auth_for_conversation_delete] = lambda: key
    monkeypatch.setattr(developer, 'authorize_memory_external_default_memory_write', lambda *a, **k: Mock(allowed=True))
    for path in (
        'database.vector_db.delete_vector',
        'database.vector_db.delete_transcript_chunk_vectors',
        'services.conversation_frame_evidence.delete_conversation_and_frame_evidence',
        'utils.memory.memory_service.MemoryService',
        'utils.other.storage.delete_owner_prompt_embedding_cache',
        'utils.other.storage.delete_privacy_conversation_audio',
        'utils.screen_frames.store.delete_conversation_screen_frames',
    ):
        monkeypatch.setattr(path, Mock())
    monkeypatch.setattr('utils.memory.retraction_scope.retraction_can_be_skipped', lambda *a, **k: True)
    return lambda cascade: client.delete(f'/v1/dev/user/conversations/a?cascade={cascade}').status_code


@pytest.mark.parametrize('cascade', ['true', 'false'])
@pytest.mark.parametrize(
    ('sources', 'fields', 'cancelled'),
    [
        ('', {'conversation_id': 'a'}, True),
        ('a', {}, True),
        ('ab', {}, False),
        ('', {}, False),
        ('a', {'due_at': None}, False),
        ('a', {'completed': True, 'status': 'completed'}, False),
    ],
)
def test_api_delete_cancels_reminders(person, api_delete, sent, cascade, sources, fields, cancelled):
    _, user, _ = person
    add(user, sources, **{'due_at': DUE, **fields})
    assert api_delete(cascade) == 200
    assert sent == [None] * cancelled
    assert user.collection('action_items').document('task').get().exists


def test_a_failed_check_of_an_api_delete_can_be_repeated(person, api_delete, sent, monkeypatch):
    _, user, _ = person
    add(user, 'a', due_at=DUE)
    with monkeypatch.context() as failing:
        unavailable(failing)
        assert (api_delete('false'), sent) == (503, [])
    assert (api_delete('false'), sent) == (200, [None])


@pytest.mark.parametrize(('sources', 'visible'), [('a', False), ('ab', True)])
def test_one_suggestion(person, monkeypatch, sources, visible):
    client, user, _ = person
    refs = [{'kind': 'conversation', 'scope': 'canonical', 'id': source} for source in sources]
    proposal = {
        'subject_kind': 'task',
        'proposed_action': 'create',
        'task_change': {'description': TEXT},
        'capture_confidence': 0.9,
        'ownership_confidence': 0.9,
        'source_surface': 'conversation',
        'evidence_refs': refs,
    }
    made = client.post('/v1/candidates', headers={**HEADERS, 'Idempotency-Key': 'one'}, json=proposal).json()
    path = f"/v1/candidates/{made['candidate_id']}"
    assert client.get(path).json()['task_change']['description'] == TEXT
    remove(user, 'a')
    assert client.get(path).status_code == (200 if visible else 404)
    unavailable(monkeypatch)
    assert client.get(path).status_code == 503


@CASES
def test_a_promoted_task(person, monkeypatch, sources, visible):
    client, user, uid = person
    client.app.include_router(staged_tasks.router)
    client.app.dependency_overrides[staged_tasks.auth.get_current_user_uid] = lambda: uid
    made = client.post('/v1/staged-tasks', json={'description': TEXT}).json()
    promote = lambda: client.post(f"/v1/staged-tasks/{made['id']}/promote")
    task = promote().json()['promoted_task']
    assert task['description'] == TEXT
    refs = [{'kind': 'conversation', 'scope': 'canonical', 'id': source} for source in sources]
    user.collection('action_items').document(task['id']).update({'provenance': refs})
    remove(user, 'a')
    assert promote().status_code == (200 if visible else 404)


@CASES
def test_an_api_edit(person, monkeypatch, sent, sources, visible):
    client, user, _ = person
    add(user, sources, due_at=DUE)
    remove(user, 'a')
    answer = client.patch('/v1/dev/user/action-items/task', json={'due_at': (DUE + timedelta(days=1)).isoformat()})
    assert answer.status_code == (200 if visible else 404)
    assert sent == [TEXT] * visible
    stored = user.collection('action_items').document('task').get().to_dict()
    assert (stored['due_at'] == DUE) is not visible
    if sources:
        unavailable(monkeypatch)
        assert client.patch('/v1/dev/user/action-items/task', json={'completed': True}).status_code == 503


@CASES
@pytest.mark.parametrize(
    'write',
    [
        lambda uid: mcp.update_action_item(uid, 'task', due_at='2027-01-02T00:00:00Z'),
        lambda uid: mcp.set_completed(uid, 'task', False),
        lambda uid: mcp.delete_action_item(uid, 'task'),
    ],
)
def test_mcp_writes(person, sent, write, sources, visible):
    _, user, uid = person
    add(user, sources, due_at=DUE)
    remove(user, 'a')
    if visible:
        write(uid)
        return
    with pytest.raises(mcp.ActionItemNotFound):
        write(uid)
    assert sent == [] and user.collection('action_items').document('task').get().exists


@pytest.mark.parametrize(('sources', 'visible'), [('a', False), ('ab', True)])
@pytest.mark.parametrize('linked', [False, True])
def test_a_saved_evaluation(person, suggested, monkeypatch, sources, visible, linked):
    client, user, _ = person
    fields = {'conversation_id': 'a'} if linked else {}
    add(user, sources, due_at=DUE, capture_confidence=0.95, account_generation=3, **fields)
    assert suggested()[2] == [TEXT]
    evaluation = client.get('/v1/what-matters-now').json()['evaluation_id']
    path = f'/v1/task-intelligence/debug/evaluations/{evaluation}'
    saved = lambda: client.get(path, headers={'X-Omi-Debug': 'true'})
    assert saved().json()['projection']['recommendations'][0]['headline'] == TEXT
    remove(user, 'a')
    response = saved()
    assert response.status_code == (200 if visible and not linked else 404)
    if response.status_code == 200:
        debug = response.json()
        for record in debug['projection']['recommendations'] + debug['decisions']:
            assert [ref['id'] for ref in record['evidence_refs']] == ['b']
    unavailable(monkeypatch)
    assert saved().status_code == 503


def _batch(client, uid):
    item = {'id': 'task', 'due_at': (DUE + timedelta(days=1)).isoformat()}
    assert client.patch('/v1/action-items/sync-batch', json={'items': [item]}).json()['updated_count'] == 1


def _accepted(client, uid):
    sync_reminder(uid, 'task')


def _undone(client, uid):
    row = lambda: action_items_db.get_action_item(uid, 'task')
    before = row()
    action_items_db.update_action_item(uid, 'task', {'due_at': DUE + timedelta(days=2)})
    undo.apply_inverse(uid, {'kind': 'task', 'object_id': 'task', 'before': before, 'after': row()})


def _undone_edit(client, uid):
    snapshot = lambda: {'_snapshot': chat_edits.snapshot(uid, 'task', 'task')}
    before = snapshot()
    action_items_db.update_action_item(uid, 'task', {'due_at': DUE + timedelta(days=2)})
    undo.apply_inverse(uid, {'kind': 'task', 'object_id': 'task', 'before': before, 'after': snapshot()})


def _reopened(client, uid):
    client.app.include_router(conversations.router)
    client.app.dependency_overrides[conversations.auth.get_current_user_uid] = lambda: uid
    answer = client.patch('/v1/conversations/c/action-items', json={'items_idx': [0], 'values': [False]})
    assert answer.status_code == 200


@CASES
@pytest.mark.parametrize('action', [_batch, _accepted, _undone, _undone_edit, _reopened])
def test_reminder_text(person, sent, action, sources, visible):
    client, user, uid = person
    line = {'description': TEXT, 'completed': True, 'target_task_id': 'task'}
    structured = {'title': 't', 'overview': 'o', 'action_items': [line]}
    now = datetime.now(timezone.utc)
    row = {'id': 'c', 'status': 'completed', 'created_at': now, 'started_at': now, 'finished_at': now}
    user.collection('conversations').document('c').set({**row, 'structured': structured})
    add(user, sources, due_at=DUE)
    action(client, uid)
    assert sent.pop() == TEXT
    user.collection('action_items').document('task').update({'due_at': DUE})
    remove(user, 'a')
    action(client, uid)
    assert sent.pop() == (TEXT if visible else None)


def test_unsourced_tasks_leave_the_reminders_queue(person, monkeypatch):
    client, user, _ = person
    rows = user.collection('action_items')
    waiting = {'description': TEXT, 'completed': False, 'created_at': NOW, 'updated_at': NOW, 'sync_requested': True}
    refs = [{'kind': 'conversation', 'scope': 'canonical', 'id': 'a'}]
    for index in range(50):
        rows.document(f'a{index}').set({**waiting, 'provenance': refs})
    rows.document('z').set(waiting)
    pending = lambda: client.get('/v1/action-items/pending-sync')
    remove(user, 'a')
    with monkeypatch.context() as failing:
        unavailable(failing)
        assert pending().status_code == 503
    assert rows.document('a0').get().to_dict()['sync_requested'] is True
    assert pending().json()['pending_export'] == []
    assert [row['id'] for row in pending().json()['pending_export']] == ['z']
    assert rows.document('a0').get().to_dict()['description'] == TEXT


@pytest.mark.parametrize('undo_write', [_undone, _undone_edit])
def test_a_failed_check_does_not_stop_an_undo(person, sent, monkeypatch, undo_write):
    client, user, uid = person
    add(user, 'a', due_at=DUE)
    unavailable(monkeypatch)
    undo_write(client, uid)
    assert sent == []
    assert user.collection('action_items').document('task').get().to_dict()['due_at'] == DUE


def test_an_accept_can_be_repeated_after_a_failed_check(person, sent, monkeypatch):
    client, user, _ = person
    monkeypatch.setattr(candidate_service, '_sync_task_reminder', sync_reminder)
    refs = [{'kind': 'conversation', 'scope': 'canonical', 'id': 'a'}]
    proposal = {
        'subject_kind': 'task',
        'proposed_action': 'create',
        'task_change': {'description': TEXT, 'due_at': DUE.isoformat()},
        'capture_confidence': 0.9,
        'ownership_confidence': 0.9,
        'source_surface': 'conversation',
        'evidence_refs': refs,
    }
    made = client.post('/v1/candidates', headers={**HEADERS, 'Idempotency-Key': 'again'}, json=proposal).json()
    accepted = lambda: client.post(f"/v1/candidates/{made['candidate_id']}/accept", headers=HEADERS, json={})
    with monkeypatch.context() as failing:
        unavailable(failing)
        assert (accepted().status_code, sent) == (503, [])
    assert (accepted().status_code, sent) == (200, [TEXT])
    assert len(list(user.collection('action_items').stream())) == 1
