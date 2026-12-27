"""A delete whose request stops half way is finished later, with exactly what the owner asked for."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import InvalidArgument

from database import conversation_batch_purge_jobs as purge_jobs
from database import conversation_tombstones
from routers import conversations, developer
from utils.conversations import deletion_batch_purge
from tests.unit.test_conversation_delete_accept import (  # noqa: F401 - fixtures
    UID,
    _conversation_path,
    _hold,
    _tombstone,
    cascade,
    gate_client,
    plane,
)

FULL, PARTIAL = purge_jobs.ERASURE_COLLECTION, purge_jobs.PARTIAL_ERASURE_COLLECTION
APP_ALL = '/v1/conversations/c1?cascade=true'
APP_PLAIN = '/v1/conversations/c1'  # what older Windows versions send
DEV_PLAIN = '/v1/dev/user/conversations/c1'
DEV_MEMORIES = '/v1/dev/user/conversations/c1?cascade=true'


class Died(BaseException):
    """The process is gone: no handler, no response, no background task."""


@pytest.fixture
def erased(monkeypatch, plane, cascade):  # noqa: F811
    """What a delete erased besides the conversation; both routes run on the same stores."""
    memory, tasks = conversations.MemoryService, conversations.action_items_db.delete_action_items_for_conversation
    retract = memory.return_value.retract_conversation_memories
    state = SimpleNamespace(retract=retract, tasks=tasks, sent=[], app=cascade.app)
    monkeypatch.setattr('utils.memory.memory_service.MemoryService', memory)
    monkeypatch.setattr(conversations, 'retraction_can_be_skipped', lambda *a, **k: False)
    monkeypatch.setattr('utils.other.storage.delete_owner_prompt_embedding_cache', MagicMock())
    monkeypatch.setattr('utils.other.storage.delete_privacy_conversation_audio', MagicMock())
    monkeypatch.setattr('utils.screen_frames.store.delete_conversation_screen_frames', MagicMock())
    monkeypatch.setattr(developer, 'vector_db', MagicMock())
    monkeypatch.setattr(developer.conversations_db, 'get_conversation', lambda *a, **k: {'id': 'c1'})
    monkeypatch.setattr('database.legal_holds._default_firestore_client', lambda: plane, raising=False)
    monkeypatch.setattr(
        developer,
        'authorize_memory_external_default_memory_write',
        lambda *a, **k: SimpleNamespace(allowed=True),
    )
    monkeypatch.setattr(developer, 'get_developer_memory_default_memory_write_auth_context', lambda auth: auth)
    monkeypatch.setattr('database._client.db', plane)
    state.app.include_router(developer.router)
    state.app.dependency_overrides[developer.get_auth_for_conversation_delete] = lambda: SimpleNamespace(uid=UID)
    monkeypatch.setattr(
        deletion_batch_purge,
        'enqueue_conversation_batch_purge',
        lambda job, generation, **kind: state.sent.append((job, generation, kind)),
    )
    state.finish = conversations.delete_conversation_and_frame_evidence

    def set_last_step(step):
        monkeypatch.setattr(conversations, 'delete_conversation_and_frame_evidence', step)
        monkeypatch.setattr('services.conversation_frame_evidence.delete_conversation_and_frame_evidence', step)

    state.set_last_step = set_last_step
    set_last_step(state.finish)
    return state


def _owed(client, collection):
    return client.docs.get(f'{collection}/{purge_jobs.erasure_job_id(UID, "c1")}')


def _run_due(client, erased, minutes):  # noqa: F811
    """The reconciler and the task handler's runner ``minutes`` later; other obligations are not under test."""
    for path, row in client.docs.items():
        if path.startswith((f'{FULL}/', f'{PARTIAL}/')):
            row['due_at'] -= timedelta(minutes=minutes)
    erased.sent.clear()
    deletion_batch_purge.reconcile_conversation_batch_purges()
    outcomes = []
    for job, generation, kind in erased.sent:
        if kind.get('erasure'):
            outcomes.append(
                purge_jobs.run_erasure_job(job, generation, erase=conversations.erase_accepted_conversation)
            )
        elif kind.get('partial_erasure'):
            outcomes.append(
                purge_jobs.run_erasure_job(
                    job, generation, erase=conversations.erase_interrupted_delete, collection=PARTIAL
                )
            )
    return outcomes


ROUTES = [
    pytest.param(APP_ALL, FULL, 1, 1, id='app'),
    pytest.param(APP_PLAIN, PARTIAL, 0, 0, id='app-keeps-tasks'),
    pytest.param(DEV_PLAIN, PARTIAL, 0, 0, id='developer'),
    pytest.param(DEV_MEMORIES, PARTIAL, 1, 0, id='developer-with-memories'),
]


@pytest.mark.parametrize(
    'failure', [InvalidArgument('The referenced transaction has expired'), Died()], ids=['expired', 'died']
)
@pytest.mark.parametrize('url, collection, memories, tasks', ROUTES)
def test_a_delete_that_stops_after_its_record_is_finished_later(
    plane, erased, failure, url, collection, memories, tasks  # noqa: F811
):
    def stop(*args):
        raise failure

    erased.set_last_step(stop)
    client = TestClient(erased.app, raise_server_exceptions=False)
    assert client.delete(url).status_code >= 400
    assert _tombstone(plane, 'c1') and plane.docs[_conversation_path('c1')]
    assert _owed(plane, collection)
    assert _owed(plane, PARTIAL if collection == FULL else FULL) is None

    erased.set_last_step(erased.finish)
    assert _run_due(plane, erased, 14) == []  # the request itself may still run

    erased.retract.reset_mock()
    erased.tasks.reset_mock()
    assert _run_due(plane, erased, 2) == ['erased']
    assert _conversation_path('c1') not in plane.docs
    assert _owed(plane, collection) is None
    assert (erased.retract.call_count, erased.tasks.call_count) == (memories, tasks)
    if url == DEV_MEMORIES:
        assert erased.retract.call_args.kwargs['owner_deleted'] is True


@pytest.mark.parametrize('url, collection, memories, tasks', ROUTES)
def test_a_finished_delete_owes_nothing(plane, erased, url, collection, memories, tasks):  # noqa: F811
    with TestClient(erased.app) as client:
        assert client.delete(url).status_code in (200, 204)
    if url == DEV_MEMORIES:
        assert erased.retract.call_args.kwargs['owner_deleted'] is True
    assert _conversation_path('c1') not in plane.docs
    assert _owed(plane, FULL) is None and _owed(plane, PARTIAL) is None


def test_the_record_and_what_it_owes_are_one_commit(plane, monkeypatch):  # noqa: F811
    commits = []
    inner = conversation_tombstones._in_transaction

    def recorded(client, body):
        before = set(plane.docs)
        result = inner(client, body)
        commits.append(set(plane.docs) - before)
        return result

    monkeypatch.setattr(conversation_tombstones, '_in_transaction', recorded)
    with conversation_tombstones.defer_batch_purges(UID):
        conversation_tombstones.record_deletion(UID, 'c1', owes=conversation_tombstones.DeleteScope.CONVERSATION)
    wrote = commits[0]
    assert f'users/{UID}/deleted_conversations/c1' in wrote
    assert f'{PARTIAL}/{purge_jobs.erasure_job_id(UID, "c1")}' in wrote


def test_a_merge_or_clean_up_owes_no_erasure(plane):  # noqa: F811
    with conversation_tombstones.defer_batch_purges(UID):
        conversation_tombstones.record_deletion(UID, 'c1')
    assert _owed(plane, FULL) is None and _owed(plane, PARTIAL) is None


def test_a_finished_plain_delete_leaves_owed_memories_to_the_runner(plane, erased):  # noqa: F811
    scope = conversation_tombstones.DeleteScope
    with conversation_tombstones.defer_batch_purges(UID):
        conversation_tombstones.record_deletion(UID, 'c1', owes=scope.WITH_MEMORIES)
        conversation_tombstones.record_deletion(UID, 'c1', owes=scope.CONVERSATION)
    assert _owed(plane, PARTIAL)['retract_memories'] is True
    assert conversation_tombstones.settle_partial_erasure(UID, 'c1', scope=scope.CONVERSATION) is False
    assert _run_due(plane, erased, 16) == ['erased']
    assert erased.retract.call_count == 1 and erased.tasks.call_count == 0


def test_a_retry_keeps_the_schedule_and_the_merged_sources(plane):  # noqa: F811
    scope = conversation_tombstones.DeleteScope.CONVERSATION
    plane.docs[_conversation_path('c1')]['sync_merged_from'] = ['donor']
    plane.docs[_conversation_path('donor')] = {
        'sync_merged_into': 'c1',
        'deleted': True,
        'unresolved_source_ids': ['inherited'],
    }
    with conversation_tombstones.defer_batch_purges(UID):
        conversation_tombstones.record_deletion(UID, 'c1', owes=scope)
        first = dict(_owed(plane, PARTIAL))
        plane.docs.pop(_conversation_path('c1'))
        conversation_tombstones.record_deletion(UID, 'c1', owes=scope)
    assert first['audio_source_ids'] == ['donor', 'inherited']
    assert _owed(plane, PARTIAL) == first


def test_a_hold_stops_an_interrupted_delete_until_release(plane, erased):  # noqa: F811
    with conversation_tombstones.defer_batch_purges(UID):
        conversation_tombstones.record_deletion(UID, 'c1', owes=conversation_tombstones.DeleteScope.CONVERSATION)
    _hold(plane)
    assert _run_due(plane, erased, 16) == ['held']
    assert _conversation_path('c1') in plane.docs
    _hold(plane, active=False)
    assert _run_due(plane, erased, 61) == ['erased']


def test_a_paused_recording_does_not_make_a_developer_delete_overdue(plane, erased, monkeypatch):
    from config.conversations_v3 import released_audio_purge_paused
    from database.privacy_check_metrics import ERASURE_PASSES, observe_erasures_overdue
    from tests.unit.test_erasure_overdue_alert import _Queue
    from utils.other import storage

    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'true')
    assert released_audio_purge_paused()
    recording = _conversation_path('recording')
    plane.docs[recording] = {'recording': True, 'v3_audio_purge_pending': True}
    with TestClient(erased.app) as client:
        assert client.delete(DEV_PLAIN).status_code in (200, 204)
    assert storage.delete_privacy_conversation_audio.call_args.kwargs['keep_shared_originals']
    assert plane.docs[recording]['v3_audio_purge_pending']
    future = purge_jobs._now() + timedelta(days=1)
    clear = ERASURE_PASSES.labels('clear', 'other')._value
    before = clear.get()
    for collection in (FULL, PARTIAL):
        assert _owed(plane, collection) is None
        observe_erasures_overdue(_Queue(plane, collection), future)
    assert clear.get() == before + 2


def test_developer_cascade_finishes_inactive_memories_after_a_held_merge(plane, erased, monkeypatch):
    from utils.other import storage

    plane.docs[_conversation_path('c1')]['sync_merged_from'] = ['donor']
    plane.docs[_conversation_path('donor')] = {'deleted': True, 'sync_merged_into': 'c1'}
    storage.delete_privacy_conversation_audio.side_effect = conversation_tombstones.HeldMerge('held')
    inactive = conversations.MemoryService.return_value.retract_inactive_conversation_memories
    with TestClient(erased.app) as client:
        assert client.delete(DEV_MEMORIES).status_code == 503
    inactive.assert_not_called()
    assert _owed(plane, PARTIAL)['retract_memories']
    inactive.side_effect = RuntimeError('retry')
    with pytest.raises(RuntimeError, match='retry'):
        _run_due(plane, erased, 16)
    assert _owed(plane, PARTIAL) and _conversation_path('c1') in plane.docs
    inactive.reset_mock(side_effect=True)
    assert _run_due(plane, erased, 61) == ['erased']
    inactive.assert_called_once_with(UID, 'c1', frozenset({'c1', 'donor'}))
    assert _owed(plane, PARTIAL) is None
