"""POST /v1/conversations/from-segments stores the transcript and leaves the notes to the finalization job."""

import copy
import threading
from datetime import datetime, timezone
from unittest.mock import MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

import database.conversations as conversations_db
from database import conversation_tombstones, legal_holds
import routers.developer as developer
from models.conversation_enums import ConversationStatus
from utils.byok import set_byok_keys
from utils.conversations import deleted_upload, finalizer

PATH = '/v1/conversations/from-segments'


DISPATCH_BINDING = (
    'SYNC_TASKS_PROJECT',
    'SYNC_TASKS_LOCATION',
    'LISTEN_FINALIZATION_TASKS_QUEUE',
    'LISTEN_FINALIZATION_TASKS_HANDLER_URL',
    'LISTEN_FINALIZATION_TASKS_INVOKER_SA',
)
HOLD_ERRORS = {
    'none': None,
    'active': legal_holds.LegalHoldActive('held'),
    'unreadable': legal_holds.LegalHoldAuthorityUnavailable('down'),
}


class Store:
    """The conversation rows and the finalization outbox. The worker is ``finish``."""

    def __init__(self):
        self.rows = {}
        self.jobs = []
        self.tombstones = set()
        self.unavailable = None
        self.after_admit = lambda conversation_id: None
        self.on_read = lambda: None
        self.hold = 'none'
        self.persisted = []
        self.byok_keys = {}

    def create(self, _uid, data, **_kwargs):
        if data['id'] in self.rows:
            return False
        self.rows[data['id']] = copy.deepcopy(data)
        return True

    def get(self, _uid, conversation_id, **_kwargs):
        self.on_read()
        return self.snapshot(_uid, conversation_id)

    def snapshot(self, _uid, conversation_id, **_kwargs):
        return copy.deepcopy(self.rows.get(conversation_id))

    def persist(self, _uid, data, **_kwargs):
        self.persisted.append(data['id'])
        return True

    def delete(self, _uid, conversation_id):
        self.rows.pop(conversation_id, None)

    def is_deleted(self, _uid, identity):
        return identity in self.tombstones

    def check_hold(self, _uid):
        if HOLD_ERRORS[self.hold]:
            raise HOLD_ERRORS[self.hold]

    def hide(self, _uid, conversation_id, *, legal_hold_deferred, arm_erasure):
        assert legal_hold_deferred and not arm_erasure
        self.rows[conversation_id]['deleted'] = True

    def request_finalization(self, _uid, conversation_id, **kwargs):
        if self.unavailable:
            raise self.unavailable
        assert kwargs['require_cloud_tasks'] is True
        assert kwargs['trigger'] is developer.ProcessingTrigger.CLIENT_FINALIZE
        row = self.rows[conversation_id]
        if row['status'] != ConversationStatus.in_progress:
            return {'created': False, 'route': 'noop'}
        row.update(status=ConversationStatus.processing, finalization_job_id=f'job-{conversation_id}')
        self.jobs.append(conversation_id)
        self.after_admit(conversation_id)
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
    monkeypatch.setenv('LISTEN_FINALIZATION_DISPATCH_MODE', 'cloud_tasks')
    for name in DISPATCH_BINDING:
        monkeypatch.setenv(name, 'configured')
    monkeypatch.setattr(developer, 'record_product_event', MagicMock())
    monkeypatch.setattr(developer, 'process_conversation', MagicMock(side_effect=AssertionError('ran in request')))
    monkeypatch.setattr(developer.lifecycle_service, 'request_finalization', store.request_finalization)
    monkeypatch.setattr(conversations_db, 'create_conversation_if_absent_with_lifecycle', store.create)
    monkeypatch.setattr(conversations_db, 'persist_processing_result_with_lifecycle', store.persist)
    monkeypatch.setattr(conversations_db, 'get_conversation', store.get)
    monkeypatch.setattr(conversations_db, 'get_conversation_raw_snapshot', store.snapshot)
    monkeypatch.setattr(conversations_db, 'delete_conversation', store.delete)
    monkeypatch.setattr(conversation_tombstones, 'accept_deletion', store.hide)
    monkeypatch.setattr(conversation_tombstones, 'is_deleted', store.is_deleted)
    monkeypatch.setattr(deleted_upload, 'assert_account_deletion_permitted', store.check_hold)
    return store


@pytest.fixture
def client(store):
    async def authenticate():
        set_byok_keys(store.byok_keys)
        return 'uid1'

    app = FastAPI()
    app.include_router(developer.router)
    app.dependency_overrides[developer.get_current_user_uid] = authenticate
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def byok(store, monkeypatch):
    """Requests carry their own keys, so their notes run in the request, which waits for them."""
    monkeypatch.setattr(developer, 'FROM_SEGMENTS_RESPONSE_WAIT_SECONDS', 5.0)
    store.byok_keys = {'openai': 'synthetic'}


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


def test_notes_that_finish_within_the_wait_answer_200(store, client):
    store.after_admit = lambda _conversation_id: store.finish()

    response = client.post(PATH, json=_body())

    assert response.status_code == 200
    assert response.json()['status'] == 'completed'


def test_retries_while_processing_never_create_a_second_conversation_or_job(store, client):
    assert [client.post(PATH, json=_body()).status_code for _ in range(3)] == [503, 503, 503]
    assert len(store.rows) == 1
    assert len(store.jobs) == 1


def test_retry_admits_a_row_stored_before_the_job_was(store, client):
    store.unavailable = developer.lifecycle_service.FinalizationDispatchUnavailable('contended')
    assert client.post(PATH, json=_body()).status_code == 503
    assert store.jobs == []

    store.unavailable = None
    client.post(PATH, json=_body())

    assert len(store.rows) == 1
    assert len(store.jobs) == 1


def test_delete_while_processing_wins(store, client):
    def delete(conversation_id):
        del store.rows[conversation_id]
        store.tombstones.add(conversation_id)

    store.after_admit = delete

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


def test_byok_upload_runs_with_the_request_keys_and_never_enters_the_queue(store, client, byok):
    def process(_uid, _language, conversation, **_kwargs):
        conversation.status = ConversationStatus.completed
        return conversation

    developer.process_conversation.side_effect = process

    response = client.post(PATH, json=_body())

    assert response.status_code == 200
    assert store.jobs == []
    assert store.persisted == [response.json()['id']]


@pytest.mark.parametrize('identity', ['row', 'session'])
def test_delete_wins_while_the_row_is_still_there(store, client, identity):
    def finish_and_delete(conversation_id):
        store.finish()
        store.tombstones.add(conversation_id if identity == 'row' else 'session-1')

    store.after_admit = finish_and_delete

    assert client.post(PATH, json=_body()).json()['status'] == 'deleted'


@pytest.mark.asyncio
@pytest.mark.parametrize(('tombstoned', 'removes_row'), [('c1', False), ('session-1', True)])
async def test_finalization_job_stops_for_a_deleted_upload(store, tombstoned, removes_row):
    store.tombstones.add(tombstoned)
    store.rows['c1'] = {'id': 'c1', 'external_data': {'from_segments_client_session_id': 'session-1'}}

    disposition, _data, _conversation = await finalizer._load_admitted_conversation(
        'uid1', 'c1', 'job', 1, 1, developer.ProcessingTrigger.CLIENT_FINALIZE
    )

    assert disposition == finalizer.ConversationFinalizationDisposition.fenced
    assert (store.rows == {}) is removes_row


def test_delete_during_notes_answers_deleted_instead_of_asking_for_a_retry(store, client):
    store.after_admit = lambda _conversation_id: store.tombstones.add('session-1')

    response = client.post(PATH, json=_body())

    assert response.status_code == 200
    assert response.json()['status'] == 'deleted'


def _row_after(store, hold):
    """What a delete leaves: nothing without a hold, a hidden row under one, the untouched row if unreadable."""
    rows = [bool(row.get('deleted')) for row in store.rows.values()]
    assert rows == {'none': [], 'active': [True], 'unreadable': [False]}[hold]


@pytest.mark.asyncio
@pytest.mark.parametrize('hold', list(HOLD_ERRORS))
async def test_finalization_job_erases_a_deleted_upload_unless_a_hold_may_retain_it(store, hold):
    store.hold = hold
    store.tombstones.add('session-1')
    store.rows['c1'] = {'id': 'c1', 'external_data': {'from_segments_client_session_id': 'session-1'}}
    load = finalizer._load_admitted_conversation('uid1', 'c1', 'job', 1, 1, developer.ProcessingTrigger.CLIENT_FINALIZE)

    if hold == 'unreadable':
        with pytest.raises(legal_holds.LegalHoldAuthorityUnavailable):  # the job retries
            await load
    else:
        assert (await load)[0] == finalizer.ConversationFinalizationDisposition.fenced
    _row_after(store, hold)


@pytest.mark.parametrize('inline', [True, False], ids=['inline', 'durable'])
@pytest.mark.parametrize('hold', list(HOLD_ERRORS))
def test_upload_answers_deleted_only_once_its_row_is_gone_or_hidden(store, client, request, inline, hold):
    """The delete is recorded under the client session id only, which does not hide the row."""
    if inline:
        request.getfixturevalue('byok')

    def process(_uid, _language, conversation, **_kwargs):
        store.tombstones.add('session-1')
        return conversation

    def finish_and_delete(_conversation_id):
        store.finish()
        store.tombstones.add('session-1')

    developer.process_conversation.side_effect = process
    store.after_admit = finish_and_delete

    for attempt_hold in (hold, 'active' if hold == 'unreadable' else hold):  # the retry can read the hold
        store.hold = attempt_hold
        response = client.post(PATH, json=_body())
        if attempt_hold == 'unreadable':
            assert response.status_code == 503
            assert response.headers['Retry-After']
        else:
            assert response.json()['status'] == 'deleted'
        _row_after(store, attempt_hold)
    assert store.persisted == []


def test_an_upload_no_retry_can_match_waits_for_its_notes(store, client):
    body = _body()
    del body['client_session_id'], body['started_at']
    polls = []

    def finish_after_the_ordinary_wait():
        polls.append(1)
        if len(polls) == 20:  # 20 polls of 0.01 s: past the 0.05 s wait of an upload that can be sent again
            store.finish()

    store.on_read = finish_after_the_ordinary_wait

    response = client.post(PATH, json=body)

    assert response.status_code == 200
    assert response.json()['status'] == 'completed'
    assert len(store.rows) == len(store.jobs) == 1


def test_inline_notes_run_outside_the_shared_postprocess_pool(store, client, byok):
    threads = []

    def process(_uid, _language, conversation, **_kwargs):
        threads.append(threading.current_thread().name)
        conversation.status = ConversationStatus.completed
        return conversation

    developer.process_conversation.side_effect = process

    assert client.post(PATH, json=_body()).status_code == 200
    assert [name.startswith('from-segments') for name in threads] == [True]


@pytest.mark.parametrize('state', ['in_progress', 'completed', 'deferred', 'empty'])
def test_longer_upload_saves_tail_before_ack_without_calling_a_key(store, client, byok, monkeypatch, state):
    conversation_id = developer._from_segments_conversation_id('uid1', 'session-1')
    now = datetime.now(timezone.utc)
    row = store.rows[conversation_id] = {
        'id': conversation_id,
        'external_data': {'from_segments_client_session_id': 'session-1'},
        'status': {'deferred': 'processing', 'empty': 'completed'}.get(state, state),
        'deferred': state == 'deferred',
        'updated_at': now,
        'transcript_segments': [] if state == 'empty' else [{'id': 'original', 'text': 'hello', 'speaker': 'edited'}],
    }

    def extend(_uid, cid, segments, *, finish_upload):
        assert cid == conversation_id and finish_upload == ('session-1', now, [] if state == 'empty' else ['hello'])
        row.update(transcript_segments=row['transcript_segments'] + segments, status='completed', deferred=False)
        return True

    monkeypatch.setattr(conversations_db, 'update_conversation_segments', extend)
    for _ in range(2):
        assert client.post(PATH, json=_body()).status_code == 200
    if state == 'empty':
        assert [s['text'] for s in row['transcript_segments']] == ['hello world']
    else:
        assert [s['text'] for s in row['transcript_segments']] == ['hello', 'world']
        assert row['transcript_segments'][0]['speaker'] == 'edited'
    assert store.jobs == []
    developer.process_conversation.assert_not_called()


@pytest.mark.parametrize('text', ['hello there', 'hello', 'other hello world', ''])
def test_mismatched_or_uncommitted_words_never_get_acknowledged(store, client, byok, monkeypatch, text):
    cid = developer._from_segments_conversation_id('uid1', 'session-1')
    store.rows[cid] = {
        'id': cid,
        'status': 'completed',
        'updated_at': datetime.now(timezone.utc),
        'external_data': {'from_segments_client_session_id': 'session-1'},
        'transcript_segments': [{'text': text}],
    }
    write = MagicMock(return_value=False)
    monkeypatch.setattr(conversations_db, 'update_conversation_segments', write)
    assert client.post(PATH, json=_body()).status_code == 503
    assert write.call_count == int(text in ('hello', ''))
    developer.process_conversation.assert_not_called()


@pytest.mark.parametrize(
    'case', ['append', 'empty', 'revision', 'words', 'session', 'row', 'account', 'worker', 'edits']
)
def test_desktop_receipt_commits_only_against_the_verified_revision(monkeypatch, case):
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreSnapshot

    revision = datetime(2026, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(StrictFirestoreSnapshot, 'update_time', revision, raising=False)
    monkeypatch.setattr(conversations_db, 'invalidate_people_stats_cache', lambda uid: None)
    key = ('users', 'uid', 'conversations', 'row')
    row = {
        'id': 'row',
        'status': 'processing',
        'deferred': True,
        'external_data': {'from_segments_client_session_id': 'session'},
        'transcript_segments': (
            []
            if case == 'empty'
            else [{'id': 'original', 'text': 'hello', 'speaker': 'edited', 'start': 0.0, 'end': 1.0}]
        ),
    }
    if case == 'worker':
        row.update(finalization_job_id='job', finalization_status='leased')
    if case == 'edits':
        row.update(has_transcript_corrections=True)
    db = StrictFirestore({key: row}, require_begun=True)
    if case in ('row', 'session'):
        db.rows[('users', 'uid', conversation_tombstones.COLLECTION, case)] = {}
    if case == 'account':
        db.rows[('account_deletions', 'uid')] = {'wipe_status': 'in_progress'}
    expected = [] if case in ('empty', 'words') else ['hello']
    tail = [{'id': 'new', 'text': 'world', 'start': 1.0, 'end': 2.0}]
    ok = conversations_db.update_conversation_segments(
        'uid',
        'row',
        tail,
        firestore_client=db,
        finish_upload=('session', revision.replace(year=2025) if case == 'revision' else revision, expected),
    )
    saved = db.rows[key]
    if case not in ('append', 'empty'):
        assert not ok and saved == row
        return
    assert ok and saved['status'] == 'completed' and not saved['deferred']
    decoded = conversations_db.decode_transcript_segments_verified(
        'uid', saved['transcript_segments'], bool(saved.get('transcript_segments_compressed'))
    )
    assert [s['text'] for s in decoded] == expected + [s['text'] for s in tail]
    if expected:
        assert decoded[0]['id'] == 'original' and decoded[0]['speaker'] == 'edited'


def test_resegmented_server_superset_needs_no_write_or_job(store, client, monkeypatch):
    cid = developer._from_segments_conversation_id('uid1', 'session-1')
    store.rows[cid] = {
        'id': cid,
        'status': 'completed',
        'external_data': {'from_segments_client_session_id': 'session-1'},
        'transcript_segments': [{'text': 'hello'}, {'text': 'world again'}],
    }
    write = MagicMock()
    monkeypatch.setattr(conversations_db, 'update_conversation_segments', write)
    assert client.post(PATH, json=_body()).status_code == 200
    write.assert_not_called()
    developer.process_conversation.assert_not_called()
    assert not store.jobs
