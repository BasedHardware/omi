"""POST /v1/conversations/from-segments stores the transcript and leaves the notes to the finalization job."""

import asyncio
import copy
import json
import threading
from datetime import datetime, timezone
from unittest.mock import MagicMock

import fakeredis
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

import database.conversations as conversations_db
from database import conversation_tombstones, legal_holds, own_key_pause, redis_db
import routers.conversations as conversation_routes
import routers.developer as developer
from models.conversation import Conversation
from models.conversation_enums import ConversationStatus
from utils.batch_pipeline import realtime_webhooks
from utils.byok import set_byok_keys
from utils.conversations import deleted_upload, finalizer, home_step, home_titles, own_key_uploads, summary_delivery
from utils.conversations.merge_conversations import validate_merge_compatibility
from utils.conversations.projection_payload import clear_summary_retryable
from utils.conversations.smart_merge_policy import predecessor_status_skip
from utils.llm.gateway_error_contract import (
    BYOK_INVALID_KEY_ERROR_DETAIL,
    BYOK_QUOTA_ERROR_DETAIL,
    BYOK_RATE_LIMIT_ERROR_DETAIL,
    BYOK_ROUTE_UNAVAILABLE_ERROR_DETAIL,
)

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
        self.tapped = True  # A person started the delete that wrote the markers.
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
        self.rows[data['id']].update(copy.deepcopy(data))
        return True

    def delete(self, _uid, conversation_id):
        self.rows.pop(conversation_id, None)

    def claim(self, _uid, conversation_id, expected, claimed, extra_updates=None, expected_fields=None):
        row = self.rows[conversation_id]
        if row['status'] != expected or any(row.get(name) != value for name, value in (expected_fields or {}).items()):
            return False
        row['status'] = claimed
        for path, value in (extra_updates or {}).items():
            *parents, name = path.split('.')
            target = row
            for parent in parents:
                target = target.setdefault(parent, {})
            target[name] = value
        return True

    def is_deleted(self, _uid, identity):
        return identity in self.tombstones

    def check_hold(self, _uid):
        if HOLD_ERRORS[self.hold]:
            raise HOLD_ERRORS[self.hold]

    def erases_voice_samples(self, _uid, *marker_ids):
        return self.tapped and any(marker_id in self.tombstones for marker_id in marker_ids)

    def hide(self, _uid, conversation_id, *, legal_hold_deferred, arm_erasure, voice_samples_too, follows):
        assert legal_hold_deferred and not arm_erasure and voice_samples_too is self.tapped
        assert conversation_id in follows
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
    monkeypatch.setattr(conversations_db, 'claim_conversation_status', store.claim)
    monkeypatch.setattr(conversation_tombstones, 'accept_deletion', store.hide)
    monkeypatch.setattr(conversation_tombstones, 'is_deleted', store.is_deleted)
    monkeypatch.setattr(conversation_tombstones, 'erases_voice_samples', store.erases_voice_samples)
    monkeypatch.setattr(deleted_upload, 'assert_account_deletion_permitted', store.check_hold)
    store.voices = []
    monkeypatch.setattr(
        deleted_upload,
        'delete_voice_samples_taught_from',
        lambda uid, ids, *, retain: store.voices.append((ids, retain)),
    )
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
    """What a delete leaves: nothing without a hold, a hidden row under one, the untouched row if unreadable.

    The voices cut from it go, or are hidden under a hold.
    """
    rows = [bool(row.get('deleted')) for row in store.rows.values()]
    assert rows == {'none': [], 'active': [True], 'unreadable': [False]}[hold]
    taken = store.tapped and hold != 'unreadable'
    assert [retain for _ids, retain in store.voices] == ([hold == 'active'] if taken else [])
    assert hold != 'active' or [ids for ids, _retain in store.voices] == [[row_id] for row_id in store.rows if taken]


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


@pytest.mark.parametrize('hold', ['none', 'active'])
def test_an_upload_whose_voices_cannot_go_keeps_its_row_and_the_retry_takes_both(store, monkeypatch, hold):
    store.hold = hold
    store.tombstones.add('session-1')
    store.rows['c1'] = {'id': 'c1', 'external_data': {'from_segments_client_session_id': 'session-1'}}
    with monkeypatch.context() as outage:
        outage.setattr(deleted_upload, 'delete_voice_samples_taught_from', MagicMock(side_effect=RuntimeError))
        with pytest.raises(HTTPException) as refused:
            deleted_upload.remove_deleted_upload_or_retry('uid1', 'c1')
    assert refused.value.status_code == 503 and 'deleted' not in store.rows['c1']
    deleted_upload.remove_deleted_upload_or_retry('uid1', 'c1')
    _row_after(store, hold)


@pytest.mark.parametrize('hold', ['none', 'active'])
def test_an_upload_whose_delete_no_person_started_keeps_its_voices(store, hold):
    store.hold, store.tapped = hold, False
    store.tombstones.add('session-1')
    store.rows['c1'] = {'id': 'c1', 'external_data': {'from_segments_client_session_id': 'session-1'}}
    deleted_upload.remove_deleted_upload_or_retry('uid1', 'c1')
    _row_after(store, hold)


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
def test_an_on_device_mac_recording_reaches_the_realtime_webhook_and_apps_once(store, client, sinks, request, inline):
    if inline:
        request.getfixturevalue('byok')
    developer.process_conversation.side_effect = lambda _uid, _language, conversation, **_kwargs: conversation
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


class OwnKey:
    """The person's provider account. ``refusal`` is what it answers; None writes the notes."""

    def __init__(self, store, clock):
        self.store, self.clock = store, clock
        self.refusal = BYOK_QUOTA_ERROR_DETAIL
        self.error = None
        self.runs = []
        self.discards = False
        self.before_answer = lambda: None

    def process(self, uid, _language, conversation, **_kwargs):
        self.runs.append(conversation.external_data['from_segments_client_session_id'])
        assert conversation.structured.title == ''  # The stand-in title must not outlive the notes.
        refusal = self.refusal
        self.before_answer()
        if self.error:
            raise self.error
        if refusal:
            raise HTTPException(status_code=429, detail=refusal)
        conversation.status = ConversationStatus.completed
        conversation.discarded = self.discards
        conversation.structured.title, conversation.structured.overview = 'Greeting', 'They said hello.'
        # What process_conversation persists and returns after enrichment.
        self.store.persist(
            uid, {**clear_summary_retryable(conversation.model_dump()), 'terminal_no_derived_effects': None}
        )
        conversation.own_key_refusal = None
        return conversation

    def row(self, session):
        return self.store.rows[developer._from_segments_conversation_id('uid1', session)]


@pytest.fixture
def own_key(store, byok, monkeypatch):
    clock = MagicMock(return_value=1_000_000.0)
    monkeypatch.setattr(redis_db, 'r', fakeredis.FakeRedis())
    monkeypatch.setattr(own_key_pause.time, 'time', clock)
    monkeypatch.setattr(own_key_uploads.users_db, 'is_byok_active', lambda _uid: True)
    own_key = OwnKey(store, clock)
    developer.process_conversation.side_effect = own_key.process
    return own_key


# Lists replace a title that repeats the first eight words, and Home hides such a card.
TEXT = 'We should call the plumber tomorrow about the kitchen sink'


def _send(client, session, text=TEXT):
    segments = [{'text': text, 'start': 0.0, 'end': 1.5}]
    return client.post(PATH, json=_body(client_session_id=session, transcript_segments=segments))


def _shown_without_notes(row, refusal='byok_quota'):
    """The card every released client lists and opens: finished, with its text, and never "Processing"."""
    listed = home_titles.neutralize_minimum_title(row)
    wire = Conversation.model_validate(listed).model_dump(mode='json')
    return (
        wire['status'] == 'completed'
        and not wire['discarded']
        and wire['transcript_segments'][0]['text'] == TEXT
        and wire['structured']['title'] == 'We should call the plumber tomorrow about the'
        and wire['structured']['overview'] == ''
        and wire['own_key_refusal'] == refusal
        and home_step.classify(listed) == 'ready'
    )


@pytest.mark.parametrize(
    'detail',
    [
        BYOK_QUOTA_ERROR_DETAIL,
        BYOK_INVALID_KEY_ERROR_DETAIL,
        BYOK_RATE_LIMIT_ERROR_DETAIL,
        BYOK_ROUTE_UNAVAILABLE_ERROR_DETAIL,
    ],
    ids=lambda detail: detail['code'],
)
def test_a_refused_own_key_shows_the_conversation_with_its_text_and_the_reason(store, client, own_key, detail):
    own_key.refusal = detail

    first = _send(client, 'a')
    repeat = _send(client, 'a')

    assert [first.status_code, repeat.status_code] == [429, 429]
    # What a released Mac reads is unchanged.
    assert first.json() == repeat.json() == {'detail': detail}
    assert first.headers['Retry-After'] == '60'
    assert own_key.runs == ['a']
    assert _shown_without_notes(own_key.row('a'), detail['code'])
    assert store.jobs == []


def test_a_refusal_after_the_wait_shows_the_conversation_too(client, own_key, monkeypatch):
    monkeypatch.setattr(developer, 'FROM_SEGMENTS_RESPONSE_WAIT_SECONDS', 0.05)
    answer, refused = threading.Event(), threading.Event()
    own_key.before_answer = lambda: answer.wait(5)
    refuse = own_key_pause.refuse
    monkeypatch.setattr(own_key_pause, 'refuse', lambda *args: (refuse(*args), refused.set())[0])

    assert _send(client, 'a').status_code == 503
    answer.set()
    assert refused.wait(5)
    repeat = _send(client, 'a')

    assert (repeat.status_code, repeat.json()['detail']['code']) == (429, 'byok_quota')
    assert own_key.runs == ['a']
    assert _shown_without_notes(own_key.row('a'))


def test_the_other_uploads_of_the_account_are_shown_without_a_run(store, client, own_key):
    _send(client, 'a')

    answers = [_send(client, session) for session in ('b', 'c')]

    assert [answer.json()['detail']['code'] for answer in answers] == ['byok_quota', 'byok_quota']
    assert own_key.runs == ['a']
    assert _shown_without_notes(own_key.row('b')) and _shown_without_notes(own_key.row('c'))
    assert store.jobs == []


def test_an_upload_that_waited_for_a_retry_is_shown_once_the_key_is_refused(client, own_key):
    own_key.error = TimeoutError('provider')
    assert _send(client, 'a').status_code == 503
    assert own_key.row('a')['status'] == ConversationStatus.in_progress
    own_key.error = None
    _send(client, 'b')

    assert _send(client, 'a').status_code == 429
    assert own_key.runs == ['a', 'b']
    assert _shown_without_notes(own_key.row('a'))


def test_no_memories_tasks_or_automatic_notes_before_the_key_works(client, own_key):
    _send(client, 'a')
    _send(client, 'b')

    for session in ('a', 'b'):
        row = own_key.row(session)
        assert row['terminal_no_derived_effects'] is True
        titled = {**row, 'summary_title_provenance': 'server_minimum', 'data_protection_level': 'enhanced'}
        assert summary_delivery.refusal(titled) == 'local_only'
        assert predecessor_status_skip(row) == 'predecessor_not_completed'
    assert validate_merge_compatibility([own_key.row('a'), own_key.row('b')])[0] is False


@pytest.mark.parametrize('identity', ['row', 'session'])
@pytest.mark.parametrize('shown', [False, True], ids=['first run', 'card on screen'])
def test_a_delete_while_the_provider_refuses_the_key_wins(store, client, own_key, identity, shown):
    if shown:
        _send(client, 'a')
        own_key.clock.return_value += 60
    conversation_id = developer._from_segments_conversation_id('uid1', 'a')
    own_key.before_answer = lambda: store.tombstones.add(conversation_id if identity == 'row' else 'a')

    response = _send(client, 'a')

    assert (response.status_code, response.json()['status']) == (200, 'deleted')
    assert conversation_id not in store.rows


def test_no_card_is_shown_while_nobody_can_tell_whether_it_was_deleted(client, own_key, monkeypatch):
    unreadable = MagicMock(side_effect=ConnectionError('down'))
    own_key.before_answer = lambda: monkeypatch.setattr(conversation_tombstones, 'is_deleted', unreadable)

    assert _send(client, 'a').json()['detail']['code'] == 'byok_quota'
    assert own_key.row('a')['status'] == ConversationStatus.processing


def test_noise_does_not_become_a_conversation_while_the_account_waits(client, own_key):
    _send(client, 'a')
    own_key.refusal, own_key.discards = None, True

    assert _send(client, 'noise', text='Um, uh.').json()['discarded'] is True
    assert _send(client, 'b').status_code == 429


def test_one_upload_tries_again_after_a_growing_pause(client, own_key):
    pauses = [int(_send(client, 'a').headers['Retry-After'])]
    for attempt in range(8):
        own_key.clock.return_value += pauses[-1] - 1
        assert int(_send(client, 'early').headers['Retry-After']) == 1
        assert len(own_key.runs) == attempt + 1
        own_key.clock.return_value += 1
        pauses.append(int(_send(client, f'probe-{attempt}').headers['Retry-After']))
        assert _send(client, 'late').status_code == 429
        assert len(own_key.runs) == attempt + 2

    assert pauses == [60, 120, 240, 480, 960, 1920, 3600, 3600, 3600]


def test_nothing_joins_a_running_probe_and_its_card_stays_readable(client, own_key):
    _send(client, 'a')
    own_key.clock.return_value += 60
    joined, shown = [], []

    def meanwhile():
        joined.append(_send(client, 'b'))
        shown.append(_shown_without_notes(own_key.row('a')))

    own_key.before_answer = meanwhile

    _send(client, 'a')

    assert [answer.status_code for answer in joined] == [429]
    assert shown == [True]
    assert own_key.runs == ['a', 'a']


def test_uploads_already_running_at_the_first_refusal_count_as_one(client, own_key):
    def refuse_another_meanwhile():
        own_key.before_answer = lambda: None
        assert _send(client, 'b').headers['Retry-After'] == '60'

    own_key.before_answer = refuse_another_meanwhile

    assert _send(client, 'a').headers['Retry-After'] == '60'
    assert own_key.runs == ['a', 'b']


def test_the_notes_come_on_the_same_cards_once_the_key_works(client, own_key):
    for session in ('a', 'b', 'c'):
        _send(client, session)
    own_key.refusal = None
    own_key.clock.return_value += 60

    answers = [_send(client, session) for session in ('b', 'a', 'c')]

    assert [answer.json().get('status') for answer in answers] == ['completed'] * 3
    assert own_key.runs == ['a', 'b', 'a', 'c']
    assert len(own_key.store.rows) == 3
    for session in ('a', 'b', 'c'):
        row = own_key.row(session)
        assert row['structured']['overview'] == 'They said hello.'
        assert row['own_key_refusal'] is None and row['terminal_no_derived_effects'] is None
        assert 'own_key_refusal' not in Conversation.model_validate(row).model_dump(mode='json')
    assert _send(client, 'a').json()['status'] == 'completed'
    assert own_key.runs == ['a', 'b', 'a', 'c']


def test_two_repeats_of_one_card_write_its_notes_once(client, own_key):
    _send(client, 'a')
    own_key.refusal = None
    own_key.store.byok_keys = {'openai': 'replaced'}
    joined = []
    own_key.before_answer = lambda: joined.append(_send(client, 'a'))

    assert _send(client, 'a').json()['status'] == 'completed'

    assert [answer.status_code for answer in joined] == [503]
    assert own_key.runs == ['a', 'a']


@pytest.mark.parametrize('error', [TimeoutError('provider'), RuntimeError('bug')], ids=['timeout', 'bug'])
def test_a_card_on_screen_outlives_any_other_failure(client, own_key, error):
    _send(client, 'a')
    own_key.store.byok_keys = {'openai': 'replaced'}
    own_key.error = error
    with TestClient(client.app, raise_server_exceptions=False) as lenient:
        assert _send(lenient, 'a').status_code in (500, 503)

    assert _shown_without_notes(own_key.row('a'))
    own_key.error = own_key.refusal = None
    assert _send(client, 'a').json()['status'] == 'completed'


def test_a_refusal_never_marks_a_card_that_got_its_notes_meanwhile(client, own_key):
    _send(client, 'a')
    own_key.clock.return_value += 60

    def finish_elsewhere():
        own_key.row('a').update(own_key_refusal=None, structured={'title': 'Greeting', 'overview': 'They said hello.'})

    own_key.before_answer = finish_elsewhere

    assert _send(client, 'a').status_code == 429
    assert own_key.row('a')['own_key_refusal'] is None


def test_new_keys_run_at_once(store, client, own_key):
    own_key.refusal = BYOK_INVALID_KEY_ERROR_DETAIL
    _send(client, 'a')
    own_key.refusal = None
    store.byok_keys = {'openai': 'replaced'}

    assert _send(client, 'a').json()['status'] == 'completed'
    assert _send(client, 'b').json()['status'] == 'completed'


def test_redis_does_not_show_that_two_people_use_the_same_keys(own_key, monkeypatch):
    monkeypatch.setattr(own_key_uploads.byok, 'get_byok_keys', lambda: {'openai': 'synthetic'})
    refused = MagicMock(side_effect=HTTPException(status_code=429, detail=BYOK_QUOTA_ERROR_DETAIL))

    for uid in ('uid1', 'uid2'):
        with pytest.raises(HTTPException):
            own_key_uploads.OwnKeyRun(uid).run(refused)

    first, second = (json.loads(redis_db.r.get(f'own_key_pause:v1:{uid}'))['keys'] for uid in ('uid1', 'uid2'))
    assert first != second


def test_a_run_from_before_the_refusal_does_not_end_the_pause(client, own_key):
    def refuse_another_meanwhile():
        own_key.before_answer, own_key.refusal = lambda: None, BYOK_QUOTA_ERROR_DETAIL
        assert _send(client, 'b').status_code == 429

    own_key.before_answer, own_key.refusal = refuse_another_meanwhile, None

    assert _send(client, 'a').json()['status'] == 'completed'
    assert _send(client, 'b').status_code == 429
    assert own_key.runs == ['a', 'b']


def test_a_discard_does_not_prove_that_the_key_works(client, own_key):
    _send(client, 'a')
    own_key.refusal, own_key.discards = None, True
    own_key.clock.return_value += 60

    assert _send(client, 'a').json()['discarded'] is True
    assert _send(client, 'b').status_code == 429


def test_without_redis_every_upload_runs_and_is_still_shown(client, own_key, monkeypatch):
    monkeypatch.setattr(redis_db, 'r', MagicMock(get=MagicMock(side_effect=ConnectionError('down'))))

    assert [_send(client, 'a').json()['detail']['code'] for _ in range(2)] == ['byok_quota'] * 2
    assert own_key.runs == ['a', 'a']
    assert _shown_without_notes(own_key.row('a'))


def test_a_repeat_without_keys_never_runs_on_omi_keys(store, client, own_key, monkeypatch):
    _send(client, 'a')
    store.byok_keys = {}

    repeat = _send(client, 'a')

    assert (repeat.status_code, repeat.json()['detail']['code']) == (429, 'byok_quota')
    assert own_key.runs == ['a'] and store.jobs == []

    # The person went back to Omi's plan, so the plan writes the notes.
    monkeypatch.setattr(own_key_uploads.users_db, 'is_byok_active', lambda _uid: False)
    own_key.refusal = None
    assert _send(client, 'a').json()['status'] == 'completed'
    assert own_key.row('a')['own_key_refusal'] is None


@pytest.mark.parametrize(
    ('keys', 'uses_own_keys', 'runs'),
    [({}, True, False), ({'openai': 'synthetic'}, True, True), ({}, False, True)],
    ids=['no keys in the request', 'own keys', 'went back to Omi keys'],
)
def test_generate_summary_never_runs_on_omi_keys_while_the_person_uses_their_own(
    client, own_key, monkeypatch, keys, uses_own_keys, runs
):
    _send(client, 'a')
    released, reached = [], RuntimeError('the summary run was reached')
    monkeypatch.setattr(conversation_routes, '_get_valid_conversation_by_id', lambda *_: own_key.row('a'))
    monkeypatch.setattr(conversation_routes, '_release_reprocess_slot', lambda *args: released.append(args))
    monkeypatch.setattr(conversation_routes, 'cut_view', lambda *_: None)
    monkeypatch.setattr(conversation_routes.historical_projection, 'admit_reprocess', MagicMock(side_effect=reached))
    monkeypatch.setattr(own_key_uploads.users_db, 'is_byok_active', lambda _uid: uses_own_keys)
    monkeypatch.setattr(own_key_uploads.byok, 'has_byok_keys', lambda: bool(keys))

    with pytest.raises(RuntimeError if runs else HTTPException) as caught:
        conversation_routes.reprocess_conversation('a', uid='uid1', rate_limit_expiry=7)

    if runs:
        assert caught.value is reached and released == []
    else:
        assert (caught.value.status_code, caught.value.detail) == (429, BYOK_QUOTA_ERROR_DETAIL)
        assert released == [('uid1', 7)]


def test_a_card_hidden_by_the_person_stays_hidden(client, own_key):
    _send(client, 'a')
    own_key.row('a')['discarded'] = True
    own_key.clock.return_value += 60

    assert _send(client, 'a').json()['discarded'] is True
    assert own_key.runs == ['a']
