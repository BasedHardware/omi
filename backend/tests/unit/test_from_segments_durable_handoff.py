"""POST /v1/conversations/from-segments stores the transcript and leaves the notes to the finalization job."""

import asyncio
from types import SimpleNamespace
import copy
import threading
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

import database.conversations as conversations_db
from database import conversation_tombstones, legal_holds
import routers.developer as developer
from models.conversation_enums import ConversationStatus
from utils.batch_pipeline import realtime_webhooks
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
        self.rows[data['id']]['updated_at'] = datetime.now(timezone.utc)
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


class _Provider:
    """Counts the calls a person's key would be charged for."""

    def __init__(self, error):
        self.error = error
        self.calls = 0

    def __call__(self, _uid, _language, conversation, **_kwargs):
        self.calls += 1
        if self.error is not None:
            raise self.error
        conversation.status = ConversationStatus.completed
        return conversation


@pytest.fixture
def claims(store, monkeypatch):
    def claim(_uid, conversation_id, expected, target, extra_updates=None, **_kwargs):
        row = store.rows[conversation_id]
        if 'expected_updated_at' in _kwargs and row.get('updated_at') != _kwargs['expected_updated_at']:
            return False
        if not conversations_db._conversation_claim_matches(row, expected, _kwargs.get('expected_fields')):
            return False
        row['status'] = target
        for path, value in (extra_updates or {}).items():
            field, _, key = path.partition('.')
            if key:
                row[field][key] = value
            else:
                row[field] = value
        return True

    monkeypatch.setattr(conversations_db, 'claim_conversation_status', claim)


def _provider_down():
    return httpx.ConnectError('connection refused')


def _provider_status():
    request = httpx.Request('POST', 'https://provider.invalid')
    return httpx.HTTPStatusError('down', request=request, response=httpx.Response(503, request=request))


@pytest.mark.parametrize(
    ('error', 'charged_calls'),
    [
        (lambda: httpx.ReadTimeout('slow'), 1),
        (_provider_down, developer.lifecycle_service.OWN_KEY_AUTOMATIC_NOTES_TRIES),
        (_provider_status, 1),
        (lambda: httpx.ReadError('lost response'), 1),
        (lambda: httpx.WriteError('partial upload'), 1),
    ],
    ids=['timeout', 'connect', 'http-status', 'lost-response', 'partial-write'],
)
def test_a_client_that_repeats_for_ever_stops_charging_the_persons_own_key(
    store, client, byok, claims, error, charged_calls
):
    provider = developer.process_conversation.side_effect = _Provider(error())

    answers = [client.post(PATH, json=_body()).status_code for _ in range(charged_calls + 3)]

    assert provider.calls == charged_calls
    assert answers == [503] * charged_calls + [200] * 3
    [row] = store.rows.values()
    assert row['status'] == ConversationStatus.completed
    assert not row.get('deferred')
    assert row['transcript_segments'][0]['text'] == 'hello world'


def test_a_failure_that_passes_still_gets_its_notes_on_the_persons_own_key(store, client, byok, claims):
    provider = developer.process_conversation.side_effect = _Provider(_provider_down())
    assert client.post(PATH, json=_body()).status_code == 503

    provider.error = None

    assert client.post(PATH, json=_body()).status_code == 200
    assert provider.calls == 2
    assert len(store.persisted) == 1


def test_a_timeout_on_omis_own_provider_keeps_the_row_retryable(store, client, claims, monkeypatch):
    monkeypatch.setenv('LISTEN_FINALIZATION_DISPATCH_MODE', 'inline')
    monkeypatch.setattr(developer, 'FROM_SEGMENTS_RESPONSE_WAIT_SECONDS', 5.0)
    provider = developer.process_conversation.side_effect = _Provider(httpx.ReadTimeout('slow'))

    assert [client.post(PATH, json=_body()).status_code for _ in range(3)] == [503] * 3
    assert provider.calls == 3


def test_own_key_upload_cancels_the_notes_call_before_http_timeout(store, client, byok, claims, monkeypatch):
    _exercise_shaped_notes(store, client, monkeypatch, 'http')


def test_admission_wait_is_cancelled_before_dispatch(store, client, byok, claims, monkeypatch):
    _exercise_shaped_notes(store, client, monkeypatch, 'admission')


def test_successful_notes_skip_repair_and_a_second_app_call(store, client, byok, claims, monkeypatch):
    _exercise_shaped_notes(store, client, monkeypatch, 'success')


def _exercise_shaped_notes(store, client, monkeypatch, stage):
    from importlib import import_module
    from utils.llm import conversation_processing as notes
    from utils.llm.conversation_prompt_context import ConversationPromptPrefix

    from utils.other.request_deadline import take_unused_upload_attempt

    monkeypatch.setenv('OMI_SHAPED_AGENT_MODE', 'on')
    if stage != 'success':
        monkeypatch.setattr(developer, 'FROM_SEGMENTS_RESPONSE_WAIT_SECONDS', 1.0)
    coordinator = import_module('utils.conversations.process_conversation')
    monkeypatch.setattr(coordinator, 'get_available_apps', MagicMock())
    monkeypatch.setattr(notes, 'repaired_notes_steps', MagicMock(side_effect=AssertionError('second call')))
    cancelled = threading.Event()
    calls = []

    from utils.llm import clients, shaped_notes_transport

    store.byok_keys = {'anthropic': 'synthetic'}
    monkeypatch.setattr(clients, 'should_route_features_through_gateway', lambda: True)
    monkeypatch.setattr(clients, '_anthropic_chat_cache', {})

    async def pending(request):
        assert request.headers['x-api-key'] == 'synthetic'
        assert not take_unused_upload_attempt(), 'model transport ran without consuming its permit'
        calls.append(1)
        if stage == 'success':
            return httpx.Response(
                200,
                json={
                    'id': 'message',
                    'type': 'message',
                    'role': 'assistant',
                    'model': 'claude-test',
                    'content': [{'type': 'text', 'text': '{"title":"A test","overview":"Synthetic meeting."}'}],
                    'stop_reason': 'end_turn',
                    'usage': {'input_tokens': 1, 'output_tokens': 1},
                },
            )
        await blocked()

    async def blocked(*args):
        try:
            await asyncio.sleep(3)
        finally:
            cancelled.set()

    if stage == 'admission':
        monkeypatch.setattr(notes.v3_models, 'within_notes_admission', blocked)
    bounded = MagicMock(wraps=notes.await_within_request_deadline)
    monkeypatch.setattr(notes, 'await_within_request_deadline', bounded)

    def transport():
        return httpx.AsyncClient(transport=httpx.MockTransport(pending))

    monkeypatch.setattr(shaped_notes_transport, 'httpx', SimpleNamespace(AsyncClient=transport))
    monkeypatch.setattr(notes, 'agentic_notes_payload', MagicMock(side_effect=AssertionError('extra attempt')))
    monkeypatch.setattr(
        notes, 'invoke_notes_model_with_route_fallback', MagicMock(side_effect=AssertionError('reroute'))
    )
    prefix = ConversationPromptPrefix(
        conversation_id='c', context='unused', shaped_context=' '.join(['word'] * 6000), has_usable_content=True
    )

    def process(uid, lang, conversation, **kwargs):
        conversation.structured = notes.get_conversation_notes(
            prefix,
            started_at=datetime.now(timezone.utc),
            language_code='en',
            output_language_code='en',
            tz='UTC',
            task_intelligence_capture=False,
        )

        conversation.status = ConversationStatus.completed
        coordinator.trigger_conversation_apps(uid, conversation)
        return conversation

    developer.process_conversation.side_effect = process
    if stage == 'success':
        assert client.post(PATH, json=_body()).status_code == 200
        assert calls == [1]
        notes.repaired_notes_steps.assert_not_called()
        coordinator.get_available_apps.assert_not_called()
        return
    assert client.post(PATH, json=_body()).status_code == 503
    assert cancelled.is_set()
    bounded.assert_called_once()
    assert client.post(PATH, json=_body()).status_code == 200
    assert calls == ([] if stage == 'admission' else [1])
    assert not store.jobs and not store.persisted


def test_late_timeout_does_not_settle_a_newer_admission(store, client, byok, claims):
    def late(*args, **kwargs):
        [row] = store.rows.values()
        row['processing_admitted_at'] = datetime.now(timezone.utc)
        raise httpx.ReadTimeout('slow')

    developer.process_conversation.side_effect = late
    assert client.post(PATH, json=_body()).status_code == 503
    [row] = store.rows.values()
    assert row['status'] == ConversationStatus.processing
    assert 'own_key_notes_failures' not in row['external_data']


def test_rejected_own_key_stops_on_the_next_upload(store, client, byok, claims):
    provider = developer.process_conversation.side_effect = _Provider(
        developer.HTTPException(status_code=429, detail={'code': 'byok_quota'})
    )
    assert [client.post(PATH, json=_body()).status_code for _ in range(3)] == [429, 200, 200]
    assert provider.calls == 1
    assert not store.jobs


@pytest.mark.parametrize('remove_key', [False, True])
@pytest.mark.parametrize('resuming', [False, True])
def test_lost_settlement_cannot_buy_another_attempt(store, client, byok, claims, monkeypatch, remove_key, resuming):
    if resuming:
        developer.process_conversation.side_effect = _Provider(_provider_down())
        assert client.post(PATH, json=_body()).status_code == 503

    def timeout(*args, **kwargs):
        [row] = store.rows.values()
        assert row['external_data']['from_segments_own_key_attempt'] is True
        raise httpx.ReadTimeout('slow')

    developer.process_conversation.side_effect = timeout
    original = conversations_db.claim_conversation_status

    def fail_settlement(*args, **kwargs):
        if args[2] == ConversationStatus.processing:
            raise RuntimeError('storage unavailable')
        return original(*args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(conversations_db, 'claim_conversation_status', fail_settlement)
        assert client.post(PATH, json=_body()).status_code == 503
    [row] = store.rows.values()
    assert row['status'] == ConversationStatus.processing
    assert row['external_data']['from_segments_own_key_attempt'] is True
    assert row['external_data']['from_segments_own_key_revision'] == (row.get('sync_content_revision') or 0)
    if remove_key:
        store.byok_keys = {}
    row['processing_admitted_at'] -= timedelta(hours=1)
    for _ in range(3):
        assert client.post(PATH, json=_body()).status_code == 200
    assert row['status'] == ConversationStatus.completed
    assert row['external_data']['from_segments_transcript_only']
    assert developer.process_conversation.call_count == 1 + int(resuming)
    assert not store.jobs and not store.persisted


def test_result_after_deadline_cannot_publish(store, client, byok, claims):
    from utils.other.request_deadline import set_request_deadline

    def late(_uid, _lang, conversation, **kwargs):
        conversation.status = ConversationStatus.completed
        set_request_deadline(0)
        return conversation

    developer.process_conversation.side_effect = late
    assert client.post(PATH, json=_body()).status_code == 503
    assert client.post(PATH, json=_body()).status_code == 200
    assert not store.persisted and not store.jobs
    developer.process_conversation.assert_called_once()


def test_expired_creation_releases_an_unused_attempt(store, client, byok, claims, monkeypatch):
    from utils.other.request_deadline import set_request_deadline

    def slow_create(*args, **kwargs):
        set_request_deadline(0)
        return store.create(*args, **kwargs)

    monkeypatch.setattr(conversations_db, 'create_conversation_if_absent_with_lifecycle', slow_create)
    assert client.post(PATH, json=_body()).status_code == 503
    developer.process_conversation.assert_not_called()
    [row] = store.rows.values()
    assert row['status'] == ConversationStatus.in_progress
    assert not row['external_data']['from_segments_own_key_attempt']
    assert row['external_data']['own_key_notes_failures'] == 0
    developer.process_conversation.side_effect = _Provider(None)
    assert client.post(PATH, json=_body()).status_code == 200
    developer.process_conversation.assert_called_once()


@pytest.mark.parametrize('race', ['metadata', 'job', 'owner', 'shortened'])
def test_stale_reservation_cannot_settle_after_takeover(store, client, byok, claims, monkeypatch, race):
    developer.process_conversation.side_effect = httpx.ReadTimeout('slow')
    original = conversations_db.claim_conversation_status
    monkeypatch.setattr(conversations_db, 'claim_conversation_status', lambda *args, **kwargs: False)
    assert client.post(PATH, json=_body()).status_code == 503
    [row] = store.rows.values()
    row['processing_admitted_at'] -= timedelta(hours=1)

    def takeover(*args, **kwargs):
        if race == 'metadata':
            row['external_data']['from_segments_own_key_attempt'] = False
        elif race == 'shortened':
            row['transcript_segments'][0]['text'] = 'hello'
            row['updated_at'] += timedelta(seconds=1)
        elif race == 'job':
            row['finalization_job_id'] = 'new-job'
        else:
            row['processing_admitted_at'] = datetime.now(timezone.utc)
        return original(*args, **kwargs)

    monkeypatch.setattr(conversations_db, 'claim_conversation_status', takeover)
    assert client.post(PATH, json=_body()).status_code == 503
    assert row['status'] == ConversationStatus.processing
    assert not row['external_data'].get('from_segments_transcript_only')
    developer.process_conversation.assert_called_once()


def test_a_later_connect_error_cannot_release_an_already_dispatched_request(store, client, byok, claims):
    from utils.other.request_deadline import claim_upload_model_call

    def lost(*args, **kwargs):
        claim_upload_model_call()
        raise httpx.ConnectError('a later dependency failed')

    developer.process_conversation.side_effect = lost
    assert [client.post(PATH, json=_body()).status_code for _ in range(3)] == [503, 200, 200]
    developer.process_conversation.assert_called_once()


@pytest.mark.parametrize('template', [False, True])
@pytest.mark.parametrize('response', ['ok', 'reset', 'slow', 'missing', 'blank'])
def test_single_upload_call_uses_the_chosen_format(store, client, claims, byok, monkeypatch, template, response):
    from contextlib import nullcontext
    from importlib import import_module
    from utils.llm import clients, shaped_notes_transport

    coordinator = import_module('utils.conversations.process_conversation')
    transcript = (
        'The engineering group reviewed the test plan for Friday and discussed the schedule for next week. '
        'We agreed to move the demonstration to another date so the team can finish the final round of testing.'
    )
    app = SimpleNamespace(
        id='test',
        name='Template',
        memory_prompt='Use custom format',
        description='test',
        enabled=True,
        works_with_memories=lambda: True,
    )
    monkeypatch.setattr(coordinator.redis_db, 'get_user_preferred_app', lambda _: app.id if template else None)
    monkeypatch.setattr(coordinator.notification_db, 'get_user_time_zone', lambda _: 'UTC')
    monkeypatch.setattr(coordinator, 'track_usage', lambda *args: nullcontext())
    monkeypatch.setenv('OMI_SHAPED_AGENT_MODE', 'on')
    monkeypatch.setenv('CONVERSATION_RELEVANCE_JEV_PERCENT', '100')
    for name, answer in {
        'resolve_output_language': 'en',
        'conversation_transcripts_for_llm': (transcript, transcript, {}),
        'adjacent_conversation': None,
        'occasion_retention': None,
        'calendar_overlap_retains_conversation': False,
        'before_notes': None,
        'rich_notes_inputs': (None, None, False, [], 0),
        'conversation_known_spellings': [],
        '_fetch_dedup_candidates_for_query': [],
        'record_app_usage': None,
        'get_available_apps': [app],
        'jev_discard_probability': None,
        'should_discard_conversation': False,
    }.items():
        monkeypatch.setattr(coordinator, name, MagicMock(return_value=answer))
    monkeypatch.setattr(clients, 'should_route_features_through_gateway', lambda: False)
    if response == 'slow':
        monkeypatch.setattr(developer, 'FROM_SEGMENTS_RESPONSE_WAIT_SECONDS', 1.5)
    calls = []
    cancelled = threading.Event()

    class Interrupted(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'{"choices":[{"message":{"content":"started'
            raise httpx.ReadError('response body interrupted')

    async def provider(request):
        calls.append(request.content)
        assert request.headers['authorization'] == 'Bearer synthetic'
        if response == 'reset':
            return httpx.Response(200, headers={'content-type': 'application/json'}, stream=Interrupted())
        if response == 'slow':
            try:
                await asyncio.sleep(5)
            finally:
                cancelled.set()
        import json

        output = {
            'title': 'Test plan',
            'overview': 'Synthetic appointment.',
            'action_items': [{'description': 'Send the revised test plan to the team', 'completed': False}],
        }
        if template:
            assert b'template_result' in request.content
            if response != 'missing':
                output['template_result'] = ' ' if response == 'blank' else 'Selected format'
        content = json.dumps(output)
        return httpx.Response(
            200,
            json={
                'id': 'msg',
                'object': 'chat.completion',
                'created': 10,
                'model': 'gpt-4o',
                'choices': [
                    {'index': 0, 'message': {'role': 'assistant', 'content': content}, 'finish_reason': 'stop'}
                ],
            },
        )

    monkeypatch.setattr(
        shaped_notes_transport,
        'httpx',
        SimpleNamespace(AsyncClient=lambda: httpx.AsyncClient(transport=httpx.MockTransport(provider))),
    )

    def process(uid, language, conversation, *, trigger, **kwargs):
        conversation.structured, conversation.discarded = coordinator._get_structured(
            uid, language, conversation, trigger=trigger
        )
        conversation.status = ConversationStatus.completed
        coordinator.trigger_conversation_apps(uid, conversation)
        return conversation

    developer.process_conversation.side_effect = process
    body = _body(transcript_segments=[{'text': transcript, 'start': 0.0, 'end': 40.0}])
    first = client.post(PATH, json=body)
    if response in ('ok', 'missing', 'blank'):
        assert first.status_code == 200
        processed = developer.process_conversation.call_args.args[2]
        assert processed.structured.overview
        assert len(processed.structured.action_items) == 1
        if template and response == 'ok':
            assert [(x.app_id, x.content) for x in processed.apps_results] == [(app.id, 'Selected format')]
            coordinator.record_app_usage.assert_called_once()
        else:
            assert processed.structured.overview
    else:
        assert first.status_code == 503
        assert cancelled.is_set() == (response == 'slow')
        assert [client.post(PATH, json=body).status_code for _ in range(6)] == [200] * 6
        coordinator.record_app_usage.assert_not_called()
    assert len(calls) == 1
    assert (b'Use custom format' in calls[0]) == template
    coordinator.should_discard_conversation.assert_not_called()


class Sinks:
    """The owner's realtime webhook and one realtime app, with the Redis claims that guard them."""

    def __init__(self, monkeypatch):
        self.webhook, self.app, claims = [], [], set()

        async def webhook(uid, segments, **_kwargs):
            self.webhook.append((uid, [s['text'] for s in segments]))

        async def app(uid, segments, conversation_id, **_kwargs):
            self.app.append((uid, [s['text'] for s in segments], conversation_id))

        def claim(segment_id, part_index):
            fresh = (segment_id, part_index) not in claims
            claims.add((segment_id, part_index))
            return fresh

        def submit(make):
            asyncio.run(make())
            return True

        monkeypatch.setattr(realtime_webhooks, 'realtime_transcript_webhook', webhook)
        monkeypatch.setattr(realtime_webhooks, 'trigger_realtime_integrations', app)
        monkeypatch.setattr(realtime_webhooks, 'try_claim_batch_realtime_webhook_delivery', claim)
        monkeypatch.setattr(realtime_webhooks, 'user_webhook_status_db', lambda *_: True)
        monkeypatch.setattr(realtime_webhooks, 'get_user_webhook_db', lambda *_: 'https://example.invalid/rt')
        monkeypatch.setattr(realtime_webhooks, 'get_enabled_apps', lambda _uid: ['app'])
        monkeypatch.setattr(realtime_webhooks, '_has_realtime_app', lambda _uid: True)
        monkeypatch.setattr(realtime_webhooks._dispatcher, 'submit', submit)


@pytest.fixture
def sinks(monkeypatch):
    return Sinks(monkeypatch)


MAC = {'X-App-Platform': 'macos'}
WINDOWS = {'X-App-Platform': 'windows'}
ON_DEVICE = 'macos-local-7-1767225600000'


def _recent(**overrides):
    return _body(started_at=datetime.now(timezone.utc).isoformat(), **overrides)


@pytest.mark.parametrize('inline', [False, True], ids=['durable', 'inline'])
def test_an_on_device_mac_recording_reaches_the_realtime_webhook_and_apps_once(
    store, client, sinks, request, inline, monkeypatch
):
    if inline:
        from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

        request.getfixturevalue('byok')
        db = StrictFirestore({('users', 'uid1'): {}}, require_begun=True)
        monkeypatch.setattr(conversations_db, 'db', db)

        def persist(uid, data, **kwargs):
            db.rows[('users', uid, 'conversations', data['id'])] = copy.deepcopy(data)
            return True

        monkeypatch.setattr(conversations_db, 'persist_processing_result_with_lifecycle', persist)

    def success(_uid, _language, conversation, **_kwargs):
        conversation.status = ConversationStatus.completed
        return conversation

    developer.process_conversation.side_effect = success
    body = _recent(client_session_id=ON_DEVICE)

    for _ in range(3):  # the app resends the same upload until it reads the finished conversation
        client.post(PATH, json=body, headers=MAC)
        [conversation_id] = store.rows
        store.rows[conversation_id]['status'] = ConversationStatus.completed

    assert sinks.webhook == [('uid1', ['hello world'])]
    assert sinks.app == [('uid1', ['hello world'], conversation_id)]


SESSION = '6f0f4f0e-0000-4000-8000-000000000001'


@pytest.mark.parametrize(
    ('body', 'headers'),
    [
        (_recent(client_session_id=f'local-{SESSION}'), WINDOWS),
        (_recent(client_session_id=SESSION), MAC),
        (_recent(), {'X-App-Platform': 'ios'}),
        (_body(client_session_id=ON_DEVICE), MAC),
    ],
    ids=['Windows, maybe a rescued live session', 'Mac cloud session', 'phone', 'recorded long ago'],
)
def test_an_upload_a_live_socket_may_have_delivered_is_not_sent(store, client, sinks, body, headers):
    client.post(PATH, json=body, headers=headers)

    assert len(store.rows) == 1
    assert sinks.webhook == sinks.app == []


def test_own_key_http_budget_includes_an_unresponsive_prepare(store, client, byok, monkeypatch):
    cancelled = threading.Event()
    original = developer.run_blocking

    async def block_prepare(executor, fn, *args, **kwargs):
        if getattr(fn, 'func', None) is developer._prepare_conversation_from_segments:
            try:
                await asyncio.sleep(0.5)
            finally:
                cancelled.set()
            raise AssertionError('preparation outlived the HTTP budget')
        return await original(executor, fn, *args, **kwargs)

    monkeypatch.setattr(developer, 'FROM_SEGMENTS_RESPONSE_WAIT_SECONDS', 0.1)
    monkeypatch.setattr(developer, 'run_blocking', block_prepare)
    assert client.post(PATH, json=_body()).status_code == 503
    assert cancelled.is_set() and not store.rows
    developer.process_conversation.assert_not_called()


@pytest.mark.parametrize('state', ['completed', 'processing', 'different', 'not_alias'])
def test_own_key_recognizes_only_an_exact_cloud_id(store, client, byok, state):
    body = _body()
    body['client_conversation_id'] = body.pop('client_session_id')
    cloud_id = 'other' if state == 'not_alias' else 'session-1'
    store.rows[cloud_id] = {
        'id': cloud_id,
        'status': 'processing' if state == 'processing' else 'completed',
        'transcript_segments': [{'text': 'newer words' if state == 'different' else 'hello world'}],
    }

    def process(_uid, _language, conversation, **_kwargs):
        conversation.status = ConversationStatus.completed
        return conversation

    developer.process_conversation.side_effect = process
    response = client.post(PATH, json=body)
    assert response.status_code == (503 if state in ('different', 'processing') else 200)
    if state == 'completed':
        assert response.json()['id'] == cloud_id
    assert developer.process_conversation.call_count == int(state == 'not_alias')
    assert len(store.rows) == 1 + int(state == 'not_alias')
    assert not store.jobs


@pytest.mark.parametrize('cloud', [False, True])
@pytest.mark.parametrize('incoming', ['hello world extended', 'other words', 'hello'])
def test_completed_upload_preserves_each_version_and_replays_the_receipt(
    store, client, byok, monkeypatch, cloud, incoming
):
    from database import helpers
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreSnapshot

    original = 'session-1' if cloud else developer._from_segments_conversation_id('uid1', 'session-1')
    now = datetime.now(timezone.utc)
    row = {
        'id': original,
        'status': 'completed',
        'started_at': now,
        'created_at': now,
        'updated_at': now,
        'external_data': {} if cloud else {'from_segments_client_session_id': 'session-1'},
        'transcript_segments': [{'text': 'hello world', 'start': 0, 'end': 1.5}],
    }
    store.rows[original] = copy.deepcopy(row)
    path = ('users', 'uid1', 'conversations')
    db = StrictFirestore({(*path, original): copy.deepcopy(row), ('users', 'uid1'): {}}, require_begun=True)
    monkeypatch.setattr(conversations_db, 'db', db)
    monkeypatch.setattr(StrictFirestoreSnapshot, 'update_time', now, raising=False)
    monkeypatch.setattr(helpers.redis_db, 'get_user_data_protection_level', lambda uid: 'standard')
    body = _body(transcript_segments=[{'text': incoming, 'start': 0, 'end': 1.5}])
    first = client.post(PATH, json=body, headers=MAC)
    assert first.status_code == 200
    receipt = first.json()
    assert receipt['id'] != original
    assert receipt['recovered_from_session_id'] == 'session-1'
    assert not receipt['meeting_treatment_eligible']
    saved = db.rows[(*path, receipt['id'])]
    decoded = conversations_db.decode_transcript_segments_verified(
        'uid1', saved['transcript_segments'], bool(saved.get('transcript_segments_compressed'))
    )
    assert [part['text'] for part in decoded] == [incoming]
    before = copy.deepcopy(db.rows)
    assert client.post(PATH, json=body, headers=MAC).json() == receipt
    assert db.rows == before and db.rows[(*path, original)] == row
    # Retiring this copy also prevents a new content ID from reviving it.
    db.rows[('users', 'uid1', 'deleted_conversations', receipt['id'])] = {'client_session_id': 'session-1'}
    body['transcript_segments'][0]['text'] += ' again'
    assert client.post(PATH, json=body, headers=MAC).status_code == 503
    assert len(db.rows) == len(before) + 1
    developer.process_conversation.assert_not_called()
    assert not store.jobs


@pytest.mark.parametrize('edit', ['revision', 'append', 'replace', 'shorten'])
def test_stale_attempt_never_settles_new_input(store, client, byok, claims, monkeypatch, edit):
    developer.process_conversation.side_effect = httpx.ReadTimeout('lost')
    with monkeypatch.context() as mp:
        mp.setattr(conversations_db, 'claim_conversation_status', lambda *a, **kw: False)
        assert client.post(PATH, json=_body()).status_code == 503
    [row] = store.rows.values()
    row['processing_admitted_at'] -= timedelta(hours=1)
    if edit == 'revision':
        row['sync_content_revision'] = 2
    text = {'revision': 'hello world', 'append': 'hello world extra', 'replace': 'new words', 'shorten': 'hello'}[edit]
    row['transcript_segments'][0]['text'] = text
    before = copy.deepcopy(row)
    assert (
        client.post(PATH, json=_body(transcript_segments=[{'text': text, 'start': 0, 'end': 1.5}])).status_code == 503
    )
    assert row == before
    developer.process_conversation.assert_called_once()


def test_old_unmarked_attempt_is_not_rebought_during_cutover(store, client, byok, claims, monkeypatch):
    developer.process_conversation.side_effect = httpx.ReadError('lost gateway 200')
    with monkeypatch.context() as mp:
        mp.setattr(conversations_db, 'claim_conversation_status', lambda *a, **kw: False)
        assert client.post(PATH, json=_body()).status_code == 503
    [row] = store.rows.values()
    row['processing_admitted_at'] -= timedelta(hours=1)
    row['external_data'] = {'from_segments_client_session_id': 'session-1'}
    client.post(PATH, json=_body())
    developer.process_conversation.assert_called_once()


@pytest.mark.parametrize('stale', [False, True])
@pytest.mark.parametrize('change', ['none', 'deleted', 'locked', 'session', 'owner', 'account', 'revision', 'words'])
def test_timeout_delivers_saved_words_once(store, client, byok, claims, sinks, monkeypatch, change, stale):
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

    body = _recent(client_session_id=ON_DEVICE)
    queued = []
    monkeypatch.setattr(realtime_webhooks._dispatcher, 'submit', lambda make: queued.append(make) or True)
    developer.process_conversation.side_effect = httpx.ReadTimeout('lost')
    with monkeypatch.context() as mp:
        if stale:
            mp.setattr(conversations_db, 'claim_conversation_status', lambda *a, **kw: False)
        assert client.post(PATH, json=body, headers=MAC).status_code == 503
    [row] = store.rows.values()
    if stale:
        row['processing_admitted_at'] -= timedelta(hours=1)
    assert [client.post(PATH, json=body, headers=MAC).status_code for _ in range(2)] == [200, 200]
    assert len(queued) == 1
    user = ('users', 'uid1')
    original = (*user, 'conversations', row['id'])
    db = StrictFirestore({user: {}, original: copy.deepcopy(row)}, require_begun=True)
    monkeypatch.setattr(conversations_db, 'db', db)
    if change == 'account':
        db.rows[('account_deletions', 'uid1')] = {'wipe_status': 'pending_deletion'}
    if change == 'owner':
        del db.rows[user]
    if change == 'session':
        db.rows[(*user, 'deleted_conversations', ON_DEVICE)] = {}
    if change == 'revision':
        db.rows[original]['sync_content_revision'] = 2
    if change == 'words':
        db.rows[original]['transcript_segments'][0]['text'] = 'new words'
    if change in ('deleted', 'locked'):
        db.rows[original]['deleted' if change == 'deleted' else 'is_locked'] = True
    for _ in range(2):
        asyncio.run(queued[0]())
    assert sinks.webhook == ([('uid1', ['hello world'])] if change == 'none' else [])
    assert sinks.app == ([('uid1', ['hello world'], row['id'])] if change == 'none' else [])
    developer.process_conversation.assert_called_once()


def test_retry_of_accepted_input_respects_a_later_server_cut(store, client, byok):
    original = developer._from_segments_conversation_id('uid1', 'session-1')
    store.rows[original] = {
        'id': original,
        'status': 'completed',
        'updated_at': datetime.now(timezone.utc),
        'sync_content_revision': 1,
        'external_data': {
            'from_segments_client_session_id': 'session-1',
            'from_segments_own_key_input': conversations_db.upload_word_digest(original, ('hello', 'world')),
            'from_segments_own_key_revision': 0,
        },
        'transcript_segments': [{'text': 'hello', 'start': 0, 'end': 1.5}],
    }
    before = copy.deepcopy(store.rows)
    response = client.post(PATH, json=_body(), headers=MAC)
    assert response.status_code == 200
    assert response.json()['id'] == original
    assert store.rows == before
    developer.process_conversation.assert_not_called()


def test_connection_refusal_does_not_consume_the_delivery(store, client, byok, claims, sinks, monkeypatch):
    queued = []
    monkeypatch.setattr(realtime_webhooks._dispatcher, 'submit', lambda make: queued.append(make) or True)
    developer.process_conversation.side_effect = _provider_down()
    assert client.post(PATH, json=_recent(client_session_id=ON_DEVICE), headers=MAC).status_code == 503
    assert not queued
