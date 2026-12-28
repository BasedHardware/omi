"""The sources of a merged conversation go as far as its delete, in the request and when they are erased later."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
import pytest

from database import _client, conversation_merge_jobs
from database import conversation_batch_purge_jobs as jobs
from routers import developer, users
from tests.integration.test_card_delete_atomic_firestore import (  # noqa: F401
    _hold,
    _rows,
    _sealed_merge,
    cards,
    plane,
    route,
)
from tests.integration.test_merge_sources_follow_the_delete_firestore import (  # noqa: F401
    SOURCES,
    _left,
    _run_erasures,
    owner,
)
from tests.integration.test_session_audio_purge_emulator import _listing, bucket  # noqa: F401
from utils.action_item_visibility import visible_action_items
from utils.conversations import deletion_batch_purge, merge_conversations
from utils.other import storage

pytestmark = pytest.mark.integration
APP, DEVELOPER = '/v1/conversations/', '/v1/dev/user/conversations/'
DELETES = pytest.mark.parametrize(
    ('path', 'cascade', 'scope'),
    [
        (APP, False, 'conversation'),
        (APP, True, 'everything'),
        (DEVELOPER, False, 'conversation'),
        (DEVELOPER, True, 'with_memories'),
    ],
)


@pytest.fixture
def merged(owner, bucket, route, monkeypatch):  # noqa: F811
    """Two sources with a task and a memory each, and a conversation of its own with both."""
    monkeypatch.setattr(_client, 'db', owner.client)
    monkeypatch.setattr('utils.cloud_tasks.is_conversation_batch_purge_dispatch_configured', lambda: True)
    monkeypatch.setattr(storage, 'delete_owner_prompt_embedding_cache', MagicMock())
    monkeypatch.setattr('utils.screen_frames.store.delete_conversation_screen_frames', MagicMock())
    monkeypatch.setattr(developer, 'vector_db', MagicMock())
    monkeypatch.setattr(
        developer, 'authorize_memory_external_default_memory_write', lambda *a, **k: MagicMock(allowed=True)
    )
    route.app.include_router(developer.router)
    key = developer.ApiKeyAuth(owner.uid, ['conversations:write', 'memories:write'], app_id='app', key_id='key')
    route.app.dependency_overrides[developer.get_auth_for_conversation_delete] = lambda: key
    _rows(owner).document('merged').set({'id': 'merged', 'status': 'completed', 'sync_merged_from': list(SOURCES)})
    for cid in SOURCES:
        _rows(owner).document(cid).update({'deleted': True, 'sync_merged_into': 'merged'})
    _rows(owner).document('neighbour').set({'id': 'neighbour', 'status': 'completed'})
    user = owner.client.collection('users').document(owner.uid)
    for kind, name in (('action_items', 'task'), ('memories', 'memory')):
        row = user.collection(kind).document(f'{name}-gone').get().to_dict()
        user.collection(kind).document(f'{name}-neighbour').set(
            {**row, 'id': f'{name}-neighbour', 'conversation_id': 'neighbour'}
        )
    return owner


def _delete(route, path, cascade, status=None):  # noqa: F811
    with TestClient(route.app, raise_server_exceptions=False) as client:
        answer = client.delete(f'{path}merged?cascade={str(cascade).lower()}', headers={'X-App-Platform': 'ios'})
    assert answer.status_code == (status or (204 if path == APP else 200)), answer.text


KEEPS = {'action_items': ('conversation', 'with_memories'), 'memories': ('conversation',)}


def _covers(plane, scope, recorded='same'):  # noqa: F811
    """The conversation next to it stays whole, and no list shows a task that the sources left."""
    recorded = scope if recorded == 'same' else recorded
    assert 'neighbour' in _left(plane, 'conversations')
    user = plane.client.collection('users').document(plane.uid)
    shown = visible_action_items(plane.uid, [row.to_dict() for row in user.collection('action_items').stream()])
    assert [row['id'] for row in shown] == ['task-neighbour']
    for kind, scopes in KEEPS.items():
        assert _left(plane, kind) == {'neighbour', *(SOURCES if scope in scopes else ())}
    assert not _left(plane, 'conversations') & {*SOURCES, 'merged'}
    records = [user.collection('deleted_conversations').document(cid).get().to_dict() for cid in SOURCES]
    assert [record.get('delete_scope') for record in records] == [recorded] * len(SOURCES)


def _debts(plane):  # noqa: F811
    return [row for row in plane.client.collection(jobs.COLLECTION).stream() if 'owed_source' in row.to_dict()]


def _run_owed_sources(plane, monkeypatch, stops=0):  # noqa: F811
    """The dispatcher and the endpoint of the queue."""
    sent = []
    monkeypatch.setattr(deletion_batch_purge, 'conversation_batch_purge_consumer_ready', lambda: True)
    monkeypatch.setattr(deletion_batch_purge, 'conversation_batch_purge_task_pending', lambda *a, **k: False)
    monkeypatch.setattr(
        deletion_batch_purge,
        'enqueue_conversation_batch_purge',
        lambda job, generation, **kind: sent.append({'job_id': job, 'generation': generation}),
    )
    due = _debts(plane)
    for row in due:
        row.reference.update({'source_due': jobs._now() - timedelta(seconds=1)})
    deletion_batch_purge.reconcile_conversation_batch_purges()
    owed = [task for task in sent if task['job_id'].startswith(jobs.SOURCE_PREFIX)]
    assert len(owed) == len(due)
    answers = []
    for task in owed:

        async def body(task=task):
            return task

        answers.append(asyncio.run(users.run_conversation_batch_purge(SimpleNamespace(json=body), 0)).status_code)
    assert sorted(answers) == [200] * (len(owed) - stops) + [500] * stops
    return len(owed)


def _list_elsewhere(plane):  # noqa: F811
    listing = _listing('external_data.merge_metadata.earlier_source_ids', SOURCES[0])
    listing['external_data']['merge_metadata']['earlier_source_ids'] = list(SOURCES)
    other = _rows(plane).document('other')
    other.set({'id': 'other', 'status': 'completed', **listing})
    return other


@DELETES
def test_in_the_request_itself(merged, route, path, cascade, scope):  # noqa: F811
    _delete(route, path, cascade)
    _covers(merged, scope)
    assert not _debts(merged)


@DELETES
def test_after_an_unfinished_merge(merged, route, monkeypatch, path, cascade, scope):  # noqa: F811
    resume = _sealed_merge(monkeypatch, merged, *SOURCES)
    _rows(merged).document('merged').update({'sync_merged_from': list(SOURCES)})
    job = merged.client.collection(conversation_merge_jobs.COLLECTION).document('job')
    job.set(
        {'uid': merged.uid, 'kind': conversation_merge_jobs.KIND, 'status': 'leased', 'conversation_ids': [*SOURCES]}
    )
    _delete(route, path, cascade)
    assert resume()
    job.delete()
    assert set(_run_erasures(monkeypatch, route)) <= {'erased'}
    assert _run_owed_sources(merged, monkeypatch) == len(SOURCES)
    _covers(merged, scope)
    assert not _debts(merged) and _run_owed_sources(merged, monkeypatch) == 0


@DELETES
def test_after_another_conversation_stops_listing_it(merged, route, monkeypatch, path, cascade, scope):  # noqa: F811
    """The erasure of the merged conversation is settled long before."""
    other = _list_elsewhere(merged)
    _delete(route, path, cascade)
    assert set(_run_erasures(monkeypatch, route)) <= {'erased'}
    other.delete()
    assert _run_owed_sources(merged, monkeypatch) == len(SOURCES)
    _covers(merged, scope)
    assert not _debts(merged) and _run_owed_sources(merged, monkeypatch) == 0


@DELETES
def test_a_hold_keeps_the_sources_until_it_ends(merged, route, monkeypatch, path, cascade, scope):  # noqa: F811
    other = _list_elsewhere(merged)
    _delete(route, path, cascade)
    other.delete()
    _hold(merged)
    _run_owed_sources(merged, monkeypatch)
    assert {row.get('last_outcome') for row in _debts(merged)} == {'held'} and len(_debts(merged)) == len(SOURCES)
    assert _left(merged, 'action_items') == _left(merged, 'memories') == {*SOURCES, 'neighbour'}
    _hold(merged, active=False)
    _run_owed_sources(merged, monkeypatch)
    _covers(merged, scope)
    assert not _debts(merged)


@DELETES
def test_a_delete_under_a_hold(merged, route, monkeypatch, path, cascade, scope):  # noqa: F811
    """Only the app's cascade is left to the runner. The others are repeated after the hold."""
    _hold(merged)
    _delete(route, path, cascade, status=409 if path == DEVELOPER else None)
    assert set(_run_erasures(monkeypatch, route, passes=1)) == ({'held'} if scope == 'everything' else set())
    assert _left(merged, 'action_items') == _left(merged, 'memories') == {*SOURCES, 'neighbour'}
    _hold(merged, active=False)
    if scope == 'everything':
        assert set(_run_erasures(monkeypatch, route)) == {'erased'}
    else:
        _delete(route, path, cascade)
    _covers(merged, scope)


def _stop_once(monkeypatch, name):
    """The process ends at this step of the first source."""
    real, stops = getattr(merge_conversations, name), [RuntimeError('stopped')]

    def step(*args, **kwargs):
        if stops:
            raise stops.pop()
        return real(*args, **kwargs)

    monkeypatch.setattr(merge_conversations, name, step)


@DELETES
@pytest.mark.parametrize('step', ['delete_vector', '_delete_document'])
def test_a_request_that_stopped_is_repeated(merged, route, monkeypatch, path, cascade, scope, step):  # noqa: F811
    _stop_once(monkeypatch, step)
    _delete(route, path, cascade, status=500)
    _delete(route, path, cascade)
    _run_erasures(monkeypatch, route)
    _covers(merged, scope)


@DELETES
@pytest.mark.parametrize('step', ['delete_vector', '_delete_document'])
def test_a_later_erasure_that_stopped_is_repeated(merged, route, monkeypatch, path, cascade, scope, step):  # noqa: F811
    other = _list_elsewhere(merged)
    _delete(route, path, cascade)
    other.delete()
    _stop_once(monkeypatch, step)
    _run_owed_sources(merged, monkeypatch, stops=1)
    assert _run_owed_sources(merged, monkeypatch) == 1
    _covers(merged, scope)
    assert not _debts(merged)


@pytest.mark.parametrize('later', [False, True])
def test_the_phone_does_not_remind_of_a_task_that_no_list_shows(merged, route, monkeypatch, later):  # noqa: F811
    due = datetime.now(timezone.utc) + timedelta(days=1)
    tasks = merged.client.collection('users').document(merged.uid).collection('action_items')
    for cid in (*SOURCES, 'neighbour'):
        tasks.document(f'task-{cid}').update({'due_at': due})
    cancelled = MagicMock()
    monkeypatch.setattr(merge_conversations, '_sync_source_task_reminder', cancelled)
    other = _list_elsewhere(merged) if later else None
    _delete(route, APP, False)
    if other:
        other.delete()
        _run_owed_sources(merged, monkeypatch)
    assert sorted(call.kwargs['action_item_id'] for call in cancelled.call_args_list) == ['task-gone', 'task-kept']
    assert all(call.kwargs['completed'] for call in cancelled.call_args_list)
    _covers(merged, 'conversation')


def test_an_unknown_scope_leaves_the_tasks_and_memories(merged, route, monkeypatch, caplog):  # noqa: F811
    """Neither the debt nor the record says it, and the delete is settled."""
    caplog.set_level('INFO')
    other = _list_elsewhere(merged)
    _delete(route, DEVELOPER, True)
    other.delete()
    for row in _debts(merged):
        row.reference.update({'source_scope': jobs.firestore.DELETE_FIELD})
    record = merged.client.document(f'users/{merged.uid}/deleted_conversations/merged')
    record.update({'delete_scope': jobs.firestore.DELETE_FIELD})
    _run_owed_sources(merged, monkeypatch)
    lines = [record.getMessage() for record in caplog.records if 'source_delete_scope_unknown' in record.getMessage()]
    assert len(lines) == len(SOURCES) and not any(name in line for line in lines for name in (merged.uid, *SOURCES))
    _covers(merged, 'conversation', recorded=None)


def test_a_wider_repeat_widens_what_the_sources_wait_for(merged, route, monkeypatch):  # noqa: F811
    from database import conversation_tombstones as tombstones, merged_sources

    _list_elsewhere(merged)
    for scope in (tombstones.DeleteScope.WITH_MEMORIES, tombstones.DeleteScope.CONVERSATION):
        with tombstones.defer_batch_purges(merged.uid):
            tombstones.record_deletion(merged.uid, 'merged', owes=scope)
        monkeypatch.setattr(tombstones, 'owner_scope', lambda *a, scope=scope, **k: scope)
        merged_sources.claim(merged.uid, 'merged', list(SOURCES))
        assert {row.get('source_scope') for row in _debts(merged)} == {'with_memories'}
