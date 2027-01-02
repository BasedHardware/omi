"""Sync, notes context, export and reminders check a task's sources like the lists; loopback only."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from database import conversation_markers as markers
from database.pinecone_provider_errors import ActionItemQueryThrottled
from routers import conversations, task_recommendations
from tests.integration.test_action_item_list_sources_emulator import HEADERS, TEXT, person, remove  # noqa: F401
from utils import notifications, task_sync
from utils.conversations import notes_task_context as notes
from utils.task_intelligence import candidate_service, recommendations

NOW = datetime.now(timezone.utc)
CASES = pytest.mark.parametrize(('sources', 'visible'), [('a', False), ('ab', True), ('', True)])


def add(user, sources, **fields):
    row = {'description': TEXT, 'completed': False, 'status': 'active', 'created_at': NOW, 'updated_at': NOW, **fields}
    if sources:
        row['provenance'] = [{'kind': 'conversation', 'scope': 'canonical', 'id': source} for source in sources]
    user.collection('action_items').document('task').set(row)


def unavailable(monkeypatch):
    monkeypatch.setattr(markers, 'deleted_ids', Mock(side_effect=markers.MarkerReadUnavailable('synthetic')))


SYNC = {
    'pending_export': {'sync_requested': True},
    'synced_items': {'exported': True, 'export_platform': 'apple_reminders', 'apple_reminder_id': 'r'},
}


@CASES
@pytest.mark.parametrize('bucket', SYNC)
def test_pending_sync(person, monkeypatch, bucket, sources, visible):
    client, user, _ = person
    add(user, sources, **SYNC[bucket])
    assert [row['id'] for row in client.get('/v1/action-items/pending-sync').json()[bucket]] == ['task']
    if sources:
        with monkeypatch.context() as broken:
            unavailable(broken)
            assert client.get('/v1/action-items/pending-sync').status_code == 503
    remove(user, 'a')
    assert len(client.get('/v1/action-items/pending-sync').json()[bucket]) == visible


# Notes generation requires every cited source, even when the task itself remains listed.
@pytest.mark.parametrize(('sources', 'visible'), [('a', False), ('ab', False), ('', True)])
@pytest.mark.parametrize('path', ['vector', 'lexical', 'throttled'])
def test_notes_context(person, monkeypatch, path, sources, visible):
    _, user, uid = person
    similar = Mock(return_value=[{'action_item_id': 'task', 'score': 0.9}])
    if path == 'throttled':
        similar.side_effect = ActionItemQueryThrottled
    monkeypatch.setattr(notes, 'find_similar_action_items', similar)
    monkeypatch.setattr(notes, 'pinecone_enabled', lambda: path != 'lexical')
    add(user, sources)
    found = lambda: [row['description'] for row in notes.fetch_dedup_candidates_for_query(uid, f'I will {TEXT} today')]
    assert found() == [TEXT]
    remove(user, 'a')
    assert found() == [TEXT] * visible
    if sources:
        unavailable(monkeypatch)
        assert found() == []


def accepted(client, sources, app, monkeypatch):
    create, push = AsyncMock(return_value={'success': True, 'external_task_id': 'x'}), AsyncMock(return_value=True)
    monkeypatch.setattr(task_sync, 'create_task_internal', create)
    monkeypatch.setattr(task_sync, 'send_apple_reminders_sync_push_async', push)
    monkeypatch.setattr(task_sync.users_db, 'get_default_task_integration', lambda uid: app)
    monkeypatch.setattr(task_sync.users_db, 'get_task_integration', lambda uid, name: {'connected': True})
    proposal = {
        'subject_kind': 'task',
        'proposed_action': 'create',
        'task_change': {'description': TEXT},
        'capture_confidence': 0.9,
        'ownership_confidence': 0.9,
        'source_surface': 'conversation',
        'evidence_refs': [{'kind': 'conversation', 'scope': 'canonical', 'id': source} for source in sources],
    }
    made = client.post('/v1/candidates', headers={**HEADERS, 'Idempotency-Key': 'capture'}, json=proposal).json()
    done = client.post(f"/v1/candidates/{made['candidate_id']}/accept", headers=HEADERS, json={}).json()
    export = lambda uid: candidate_service.dispatch_task_integration_blocking(
        uid, made['candidate_id'], done['task_id'], account_generation=3
    )
    return export, create if app == 'todoist' else push, made['candidate_id'], done['task_id']


@pytest.mark.parametrize('app', ['todoist', 'apple_reminders'])
@pytest.mark.parametrize(('sources', 'sent'), [('a', False), ('ab', True)])
def test_export_after_accept(person, monkeypatch, app, sources, sent):
    client, user, uid = person
    export, provider, candidate_id, task_id = accepted(client, sources, app, monkeypatch)
    remove(user, 'a')
    assert export(uid) is True
    assert provider.await_count == sent
    row = user.collection('candidate_integration_outbox').document(candidate_id).get().to_dict()
    assert row['status'] == 'completed'
    task = user.collection('action_items').document(task_id).get().to_dict()
    assert bool(task.get('exported') or task.get('sync_requested')) == sent
    assert export(uid) is False and provider.await_count == sent


@pytest.mark.parametrize('app', ['todoist', 'apple_reminders'])
def test_export_waits_when_the_check_fails(person, monkeypatch, app):
    client, user, uid = person
    export, provider, candidate_id, _ = accepted(client, 'a', app, monkeypatch)
    unavailable(monkeypatch)
    assert export(uid) is True
    row = user.collection('candidate_integration_outbox').document(candidate_id).get().to_dict()
    assert (provider.await_count, row['status']) == (0, 'failed')


@pytest.mark.parametrize('app', ['todoist', 'apple_reminders'])
def test_export_of_a_task_without_a_source(person, monkeypatch, app):
    client, user, uid = person
    _, provider, _, _ = accepted(client, 'b', app, monkeypatch)
    add(user, '')
    remove(user, 'a')
    assert asyncio.run(task_sync.auto_sync_action_item(uid, {'id': 'task', 'description': TEXT}))['synced'] is True
    assert provider.await_count == 1


@pytest.fixture
def cancelled(monkeypatch):
    sent = Mock()
    monkeypatch.setattr(notifications, 'sync_action_item_reminder', sent)
    return lambda: [call.kwargs['action_item_id'] for call in sent.call_args_list if call.kwargs['completed']]


@pytest.fixture
def delete(person, monkeypatch):
    """The real delete route over the real store; only file, vector and memory side effects are stubbed."""
    client, _, uid = person
    client.app.include_router(conversations.router)
    client.app.dependency_overrides[conversations.auth.get_current_user_uid] = lambda: uid
    for name in (
        'delete_owner_prompt_embedding_cache',
        'delete_conversation_screen_frames',
        'delete_conversation_and_frame_evidence',
        'delete_privacy_conversation_audio',
        'delete_vector',
        'delete_transcript_chunk_vectors',
        'delete_action_item_vectors_batch',
        'record_product_event',
        'MemoryService',
    ):
        monkeypatch.setattr(conversations, name, Mock())
    monkeypatch.setattr(conversations, 'retraction_can_be_skipped', lambda *a, **k: True)
    monkeypatch.setattr('database.batch_pipeline_purge.purge_batch_owner', Mock())
    return lambda cascade: client.delete(f'/v1/conversations/a?cascade={cascade}').status_code


@CASES
@pytest.mark.parametrize('cascade', ['true', 'false'])
def test_reminders_of_tasks_left_without_a_source(person, delete, cancelled, cascade, sources, visible):
    _, user, _ = person
    add(user, sources, due_at=datetime.now(timezone.utc) + timedelta(days=1))
    assert delete(cascade) == 204
    assert cancelled() == ([] if visible else ['task'])
    assert user.collection('action_items').document('task').get().exists


@pytest.mark.parametrize(
    'fields',
    [{}, {'due_at': None}, {'completed': True, 'status': 'completed', 'due_at': NOW + timedelta(days=1)}],
)
def test_nothing_to_cancel(person, delete, cancelled, fields):
    _, user, _ = person
    add(user, 'a', **fields)
    assert (delete('true'), cancelled()) == (204, [])


def test_a_failed_reminder_check_can_be_repeated(person, delete, monkeypatch, cancelled):
    _, user, _ = person
    add(user, 'a', due_at=datetime.now(timezone.utc) + timedelta(days=1))
    with monkeypatch.context() as failing:
        unavailable(failing)
        assert (delete('true'), cancelled()) == (503, [])
    assert (delete('true'), cancelled()) == (204, ['task'])


@pytest.fixture
def suggested(person, monkeypatch):
    """What the recommendation model gets and what the route returns, over the real store."""
    client, _, uid = person
    client.app.include_router(task_recommendations.router)
    client.app.dependency_overrides[task_recommendations.auth.get_current_user_uid] = lambda: uid
    rollout = SimpleNamespace(intelligence_product_enabled=True, account_generation=3)
    monkeypatch.setattr(task_recommendations, '_require_product', lambda uid: rollout)
    monkeypatch.setattr(task_recommendations, 'require_generated_compute', Mock())
    read = []

    class Judgment:
        model_version = 'synthetic'

        def judge(self, subjects):
            read.extend(subject.headline for subject in subjects)
            return [
                recommendations.JudgmentSelection(
                    subject_kind=subject.kind, subject_id=subject.subject_id, why_now='now', recommended_action='do'
                )
                for subject in subjects
            ]

    monkeypatch.setattr(task_recommendations, '_live_judgment', Judgment)

    def ask():
        read.clear()
        answer = client.get('/v1/what-matters-now')
        shown = [row['headline'] for row in answer.json().get('recommendations', [])]
        return answer.status_code, list(read), shown

    return ask


@CASES
@pytest.mark.parametrize('kind', ['task', 'suggestion'])
def test_recommendations(person, suggested, monkeypatch, kind, sources, visible):
    _, user, _ = person
    if kind == 'task':
        by_hand = {} if sources else {'source': 'manual', 'owner': 'user'}
        add(user, sources, due_at=NOW + timedelta(days=1), capture_confidence=0.95, account_generation=3, **by_hand)
    else:
        refs = [{'kind': 'conversation', 'scope': 'canonical', 'id': source} for source in sources]
        refs = refs or [{'kind': 'external', 'scope': 'canonical', 'id': 'x'}]
        user.collection('candidates').document('task').set(
            {
                'candidate_id': 'task',
                'account_generation': 3,
                'subject_kind': 'task',
                'proposed_action': 'create',
                'status': 'pending',
                'task_change': {'description': TEXT, 'due_at': NOW + timedelta(days=1)},
                'capture_confidence': 0.95,
                'ownership_confidence': 0.95,
                'evidence_refs': refs,
                'created_at': NOW,
                'expires_at': NOW + timedelta(days=1),
            }
        )
    assert suggested() == (200, [TEXT], [TEXT])
    remove(user, 'a')
    status, read, shown = suggested()
    assert (status, shown) == (200, [TEXT] * visible)
    # A changed evidence set invalidates the old projection, just like evidence enrichment.
    assert read == ([TEXT] if sources == 'ab' else [])
    if sources == 'ab':
        response = person[0].get('/v1/what-matters-now')
        refs = response.json()['recommendations'][0]['evidence_refs']
        assert [ref['id'] for ref in refs] == ['b']
        assert suggested() == (200, [], [TEXT])
    if sources:
        unavailable(monkeypatch)
        assert suggested()[0] == 503
