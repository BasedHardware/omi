"""POST /v1/conversations/from-segments stores the transcript and leaves the notes to the finalization job."""

import copy
from datetime import datetime, timezone
from unittest.mock import MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

import database.conversations as conversations_db
import routers.developer as developer
from models.conversation_enums import ConversationStatus
from utils.conversations import finalizer

PATH = '/v1/conversations/from-segments'


class Store:
    """The conversation rows and the finalization outbox. The worker is ``finish``."""

    def __init__(self):
        self.rows = {}
        self.jobs = []
        self.tombstones = set()

    def create(self, _uid, data):
        if data['id'] in self.rows:
            return False
        self.rows[data['id']] = copy.deepcopy(data)
        return True

    def get(self, _uid, conversation_id, **_kwargs):
        return copy.deepcopy(self.rows.get(conversation_id))

    def request_finalization(self, _uid, conversation_id, **kwargs):
        assert kwargs['require_cloud_tasks'] is True
        assert kwargs['trigger'] is developer.ProcessingTrigger.CLIENT_FINALIZE
        row = self.rows[conversation_id]
        if row['status'] != ConversationStatus.in_progress:
            return {'created': False, 'route': 'noop'}
        row.update(status=ConversationStatus.processing, finalization_job_id=f'job-{conversation_id}')
        self.jobs.append(conversation_id)
        return {'created': True, 'route': 'cloud_tasks'}

    def finish(self):
        for conversation_id in self.jobs:
            if conversation_id in self.rows:
                self.rows[conversation_id]['status'] = ConversationStatus.completed


@pytest.fixture
def store(monkeypatch):
    store = Store()
    monkeypatch.setattr(developer, 'FROM_SEGMENTS_RESPONSE_WAIT_SECONDS', 0.05)
    monkeypatch.setattr(developer, 'FROM_SEGMENTS_POLL_SECONDS', 0.01)
    monkeypatch.setattr(developer, 'is_listen_finalization_dispatch_configured', lambda: True)
    monkeypatch.setattr(developer, 'is_listen_finalization_dispatch_enabled', lambda: True)
    monkeypatch.setattr(developer, 'record_finalized_meeting_receipt', lambda *_a, **_k: None)
    monkeypatch.setattr(developer, 'record_product_event', MagicMock())
    monkeypatch.setattr(developer, 'process_conversation', MagicMock(side_effect=AssertionError('ran in request')))
    monkeypatch.setattr(developer.lifecycle_service, 'create_unadmitted_conversation', store.create)
    monkeypatch.setattr(developer.lifecycle_service, 'request_finalization', store.request_finalization)
    monkeypatch.setattr(conversations_db, 'get_conversation', store.get)
    monkeypatch.setattr(
        developer.conversation_tombstones, 'is_deleted', lambda _uid, identity: identity in store.tombstones
    )
    return store


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(developer.router)
    app.dependency_overrides[developer.get_current_user_uid] = lambda: 'uid1'
    with TestClient(app) as test_client:
        yield test_client


def _body(**overrides):
    return {
        'transcript_segments': [{'text': 'hello world', 'start': 0.0, 'end': 1.5}],
        'source': 'desktop',
        'started_at': datetime(2026, 1, 1, tzinfo=timezone.utc).isoformat(),
        'client_session_id': 'session-1',
        **overrides,
    }


def test_slow_notes_answer_retryable_and_the_stored_transcript_completes_later(store, client):
    first = client.post(PATH, json=_body())

    assert first.status_code == 503
    assert first.headers['Retry-After']
    [(conversation_id, row)] = store.rows.items()
    assert row['transcript_segments'][0]['text'] == 'hello world'
    # The job is durable before the response: a process kill from here on loses nothing.
    assert store.jobs == [conversation_id]

    store.finish()
    replay = client.post(PATH, json=_body())

    assert replay.status_code == 200
    assert replay.json()['id'] == conversation_id
    assert replay.json()['status'] == 'completed'
    assert store.jobs == [conversation_id]
    developer.record_product_event.assert_called_once()


def test_notes_that_finish_within_the_wait_answer_200(store, client, monkeypatch):
    monkeypatch.setattr(developer, 'FROM_SEGMENTS_RESPONSE_WAIT_SECONDS', 5.0)
    admit = store.request_finalization

    def admit_and_finish(*args, **kwargs):
        result = admit(*args, **kwargs)
        store.finish()
        return result

    monkeypatch.setattr(developer.lifecycle_service, 'request_finalization', admit_and_finish)

    response = client.post(PATH, json=_body())

    assert response.status_code == 200
    assert response.json()['status'] == 'completed'


def test_retries_while_processing_never_create_a_second_conversation_or_job(store, client):
    assert [client.post(PATH, json=_body()).status_code for _ in range(3)] == [503, 503, 503]
    assert len(store.rows) == 1
    assert len(store.jobs) == 1


def test_retry_admits_a_row_stored_before_the_job_was(store, client, monkeypatch):
    unavailable = developer.lifecycle_service.FinalizationDispatchUnavailable('contended')
    monkeypatch.setattr(developer.lifecycle_service, 'request_finalization', MagicMock(side_effect=unavailable))
    assert client.post(PATH, json=_body()).status_code == 503
    assert store.jobs == []

    monkeypatch.setattr(developer.lifecycle_service, 'request_finalization', store.request_finalization)
    client.post(PATH, json=_body())

    assert len(store.rows) == 1
    assert len(store.jobs) == 1


def test_delete_while_processing_wins(store, client, monkeypatch):
    admit = store.request_finalization

    def admit_then_delete(uid, conversation_id, **kwargs):
        result = admit(uid, conversation_id, **kwargs)
        del store.rows[conversation_id]
        store.tombstones.add(conversation_id)
        return result

    monkeypatch.setattr(developer.lifecycle_service, 'request_finalization', admit_then_delete)

    response = client.post(PATH, json=_body())
    retry = client.post(PATH, json=_body())

    assert response.status_code == retry.status_code == 200
    assert response.json()['status'] == retry.json()['status'] == 'deleted'
    assert store.rows == {}


def test_unkeyed_upload_keeps_one_identity_across_retries(store, client):
    body = _body()
    del body['client_session_id']

    assert client.post(PATH, json=body).status_code == 503
    assert client.post(PATH, json=body).status_code == 503

    assert len(store.rows) == 1
    assert len(store.jobs) == 1


def test_byok_upload_runs_with_the_request_keys_and_never_enters_the_queue(store, client, monkeypatch):
    monkeypatch.setattr(developer, 'has_byok_keys', lambda: True)
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', lambda *_a, **_k: True)
    monkeypatch.setattr(developer.lifecycle_service, 'persist_processed_conversation', MagicMock())
    monkeypatch.setattr(developer, 'FROM_SEGMENTS_RESPONSE_WAIT_SECONDS', 5.0)

    def process(_uid, _language, conversation, **_kwargs):
        conversation.status = ConversationStatus.completed
        return conversation

    monkeypatch.setattr(developer, 'process_conversation', process)

    response = client.post(PATH, json=_body())

    assert response.status_code == 200
    assert store.jobs == []


@pytest.mark.parametrize('identity', ['row', 'session'])
def test_delete_wins_while_the_row_is_still_there(store, client, monkeypatch, identity):
    admit = store.request_finalization

    def admit_finish_and_delete(uid, conversation_id, **kwargs):
        result = admit(uid, conversation_id, **kwargs)
        store.finish()
        store.tombstones.add(conversation_id if identity == 'row' else 'session-1')
        return result

    monkeypatch.setattr(developer.lifecycle_service, 'request_finalization', admit_finish_and_delete)

    assert client.post(PATH, json=_body()).json()['status'] == 'deleted'


@pytest.mark.asyncio
@pytest.mark.parametrize(('tombstoned', 'removes_row'), [('c1', False), ('session-1', True)])
async def test_finalization_job_stops_for_a_deleted_upload(monkeypatch, tombstoned, removes_row):
    row = {'id': 'c1', 'external_data': {'from_segments_client_session_id': 'session-1'}}
    delete = MagicMock()
    monkeypatch.setattr(finalizer.conversations_db, 'get_conversation', MagicMock(return_value=row))
    monkeypatch.setattr(finalizer.conversations_db, 'delete_conversation', delete)
    monkeypatch.setattr(finalizer.conversation_tombstones, 'is_deleted', lambda _uid, identity: identity == tombstoned)

    disposition, _data, _conversation = await finalizer._load_admitted_conversation(
        'uid1', 'c1', 'job', 1, 1, developer.ProcessingTrigger.CLIENT_FINALIZE
    )

    assert disposition == finalizer.ConversationFinalizationDisposition.fenced
    assert delete.called is removes_row


def test_delete_during_notes_answers_deleted_instead_of_asking_for_a_retry(store, client, monkeypatch):
    admit = store.request_finalization

    def admit_and_delete(uid, conversation_id, **kwargs):
        result = admit(uid, conversation_id, **kwargs)
        store.tombstones.add('session-1')
        return result

    monkeypatch.setattr(developer.lifecycle_service, 'request_finalization', admit_and_delete)

    response = client.post(PATH, json=_body())

    assert response.status_code == 200
    assert response.json()['status'] == 'deleted'
