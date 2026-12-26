"""POST /v1/conversations/from-segments stores the transcript and leaves the notes to the finalization job."""

import asyncio
import copy
import threading
from collections import Counter
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import ServiceUnavailable
import pytest
from redis.exceptions import RedisError

import database.conversations as conversations_db
from database import conversation_terminal_title, conversation_tombstones, legal_holds, recording_text_replay
from database.recording_text_replay import RecordingTextUnclear, require_storable, require_upload_storable
import routers.developer as developer
from models.conversation_enums import ConversationStatus
from utils.batch_pipeline import realtime_webhooks
from utils.byok import set_byok_keys
from utils.conversations import deleted_upload, finalizer
from utils.other import endpoints, from_segments_uploader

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


class Ref:
    def __init__(self, path, store=None):
        self.path, self.store = path, store

    def collection(self, name):
        return Ref(f'{self.path}/{name}'.lstrip('/'), self.store)

    document = collection

    def get(self, *, field_paths, transaction):
        return next(self.store.get_all([self], field_paths=field_paths, transaction=transaction))


class Store(Ref):
    """The conversation rows and the finalization outbox. The worker is ``finish``."""

    def __init__(self):
        super().__init__('', self)
        self.rows = {}
        self.jobs = []
        self.tombstones = {}
        self.unavailable = None
        self.unreadable = False
        self.before_create = lambda: None
        self.after_admit = lambda conversation_id: None
        self.on_read = lambda: None
        self.hold = 'none'
        self.persisted = []
        self.byok_keys = {}

    def get_all(self, refs, *, field_paths, transaction, timeout=None):
        if self.unreadable:
            raise ServiceUnavailable('down')
        assert len(refs) <= 100
        for ref in refs:
            _users, _uid, collection, key = ref.path.split('/')
            rows = self.rows if collection == 'conversations' else self.tombstones
            row = {k: v for k, v in rows[key].items() if k in field_paths} if key in rows else None
            yield SimpleNamespace(reference=ref, exists=row is not None, to_dict=lambda row=row: copy.deepcopy(row))

    def create(self, uid, data, **_kwargs):
        self.before_create()
        require_upload_storable(self, uid, data)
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

    def update(self, ref, fields):
        self.rows[ref.path.split('/')[-1]].update(fields)

    def hide(self, _uid, conversation_id, *, legal_hold_deferred, arm_erasure, taken_back):
        assert legal_hold_deferred and not arm_erasure
        self.rows[conversation_id]['deleted'] = True
        self.tombstones[conversation_id] = {'taken_back': True} if taken_back else {}

    def read_mark(self, _uid, identity):
        return copy.deepcopy(self.tombstones.get(identity))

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
    monkeypatch.setattr(conversation_tombstones, 'read_mark', store.read_mark)
    monkeypatch.setattr(recording_text_replay.firestore, 'transactional', lambda body: body)
    monkeypatch.setattr(recording_text_replay, 'run_transactional', lambda client, body: body(client))
    monkeypatch.setattr(deleted_upload, 'assert_account_deletion_permitted', store.check_hold)
    monkeypatch.setattr(deleted_upload, 'get_firestore_client', lambda: store)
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
        store.tombstones[conversation_id] = {}

    store.after_admit = delete

    response = client.post(PATH, json=_body())
    retry = client.post(PATH, json=_body())

    assert response.status_code == retry.status_code == 200
    assert response.json()['status'] == retry.json()['status'] == 'deleted'
    assert store.rows == {}


def _claim(conversation_id, start, end):
    at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return {
        'conversation_id': conversation_id,
        'start': at + timedelta(seconds=start),
        'end': at + timedelta(seconds=end),
    }


def _recording(start=0, end=120, **fields):
    span = _claim('', start, end)
    times = {'started_at': span['start'], 'finished_at': span['end']}
    return {'recording': True, 'claims': [_claim('kept', 60, 120)], **times, **fields}


def _merged(start, end, into='whole', **fields):
    return _recording(start, end, claims=[], deleted=True, sync_merged_into=into, **fields)


def _whole(*parts, **fields):
    return _recording(sync_merged_from=list(parts or ['session-1']), **fields)


def _spelling(source='user', undone=False):
    """A corrected word, as the chat, the review page and Omi's own nightly pass all store it."""
    entry = {'kind': 'spelling', 'before': 'Jon', 'after': 'John', 'source': source, 'undone': undone}
    return {'has_transcript_corrections': True, 'transcript_correction_overlay': {'source': [entry]}}


REMOVED = [_claim('removed', 0, 60)]
CUT = _recording(deleted_spans=REMOVED)
CORRECTED = {'has_user_transcript_corrections': True}


def _checks(outcome, reason='none'):
    return deleted_upload.OMI_FROM_SEGMENTS_TEXT_CHECKS_TOTAL.labels(outcome=outcome, reason=reason)._value.get()


def _refused(answer):
    """Not ``deleted``, which makes a Mac erase its copy, and not ``completed``, after which it may."""
    return answer.status_code == 422 and answer.json()['detail']['code'] == 'recording_text_not_stored'


@pytest.mark.parametrize('inline', [True, False], ids=['inline', 'durable'])
@pytest.mark.parametrize(
    ('rows', 'marks'),
    [
        ({'session-1': CUT}, {}),
        ({'session-1': _recording(claims=[], deleted_spans=REMOVED, v3_audio_purge_pending=True)}, {}),
        ({'session-1': _recording(claims=[], v3_audio_purge_pending=True)}, {}),
        ({'session-1': _recording(claims=[], v3_audio_erased=True)}, {}),
        ({'session-1': _recording(send_blocked_spans=REMOVED)}, {}),
        ({'session-1': _recording(claims=[*REMOVED, _claim('kept', 60, 120)])}, {'removed': {}}),
        ({'session-1': _recording(deleted=True)}, {}),
        ({'session-1': _merged(0, 60), 'whole': _whole(deleted_spans=REMOVED)}, {}),
        ({'session-1': _merged(0, 60, deleted_spans=REMOVED), 'whole': _whole()}, {}),
        ({'session-1': _merged(0, 60), 'whole': _whole()}, {'whole': {}}),
        (
            {'session-1': _merged(0, 60, 'between'), 'whole': _whole('between', deleted_spans=REMOVED)},
            {'between': {'sync_merged_into': 'whole'}},
        ),
        ({'session-1': _recording(**CORRECTED)}, {}),
        ({'session-1': _recording(), 'kept': CORRECTED}, {}),
        ({'session-1': _recording(), 'kept': _spelling()}, {}),
        ({'session-1': _recording(**_spelling())}, {}),
        ({'session-1': _merged(60, 120), 'whole': _whole(), 'kept': CORRECTED}, {}),
        ({'session-1': _recording(), 'kept': {'pre_pairing_quarantined': True}}, {}),
    ],
    ids=[
        'part',
        'every_part',
        'being_erased',
        'erased',
        'held',
        'cut_not_written_yet',
        'hidden',
        'merged_then_part',
        'part_then_merged',
        'merged_then_deleted',
        'merged_twice',
        'corrected',
        'corrected_conversation',
        'respelled_conversation',
        'respelled',
        'merged_then_corrected',
        'recorded_before_the_pairing',
    ],
)
def test_text_whose_owner_removed_words_is_never_stored_again(store, client, request, monkeypatch, inline, rows, marks):
    sent = MagicMock()
    monkeypatch.setattr(developer, 'dispatch_uploaded_transcript', sent)
    if inline:
        request.getfixturevalue('byok')
    store.rows, store.tombstones = copy.deepcopy(rows), copy.deepcopy(marks)
    refused = _checks('refused')

    answers = [client.post(PATH, json=_body()) for _ in range(2)]

    assert all(map(_refused, answers))
    assert (store.rows, store.jobs) == (rows, [])
    assert _checks('refused') == refused + 2
    sent.assert_not_called()


@pytest.mark.parametrize(
    ('rows', 'marks'),
    [
        ({'session-1': _recording()}, {}),
        ({'session-1': _recording(claims=None, deleted_spans=None, send_blocked_spans=[])}, {}),
        ({'session-1': {'status': 'completed'}}, {}),
        ({'session-1': _recording(deleted=True, v3_rederive_live_undone='run')}, {}),
        ({'session-1': _merged(60, 120), 'whole': _whole(deleted_spans=REMOVED)}, {}),
        ({'session-1': _merged(60, 120), 'whole': _whole(claims=REMOVED)}, {'removed': {}}),
        (
            {
                'session-1': _merged(60, 120, 'between'),
                'between': _merged(0, 120, sync_merged_from=['session-1']),
                'whole': _whole('between', deleted_spans=REMOVED),
            },
            {},
        ),
        (
            {'session-1': _merged(60, 120, 'between'), 'whole': _whole('between', deleted_spans=REMOVED)},
            {'between': {'sync_merged_into': 'whole'}},
        ),
        ({'session-1': _merged(0, 60), 'whole': _whole(), 'kept': CORRECTED}, {}),
        ({'session-1': _whole('other')}, {}),
        ({'session-1': _recording()}, {'kept': {'kept_by_merge': True}}),
        ({'session-1': _recording(), 'kept': _spelling(undone=True)}, {}),
        ({'session-1': _recording(), 'kept': _spelling('dream')}, {}),
        ({'session-1': _recording(), 'kept': {'deleted': True, 'sync_merged_into': 'other'}}, {}),
        ({'session-1': _recording(), 'kept': {'deleted': True, 'v3_claims_transferred_to': 'other'}}, {}),
        ({'session-1': _recording(claims=[_claim(f'c{n}', n, n + 1) for n in range(120)])}, {}),
    ],
    ids=[
        'recording',
        'empty_marks',
        'conversation',
        'taken_back_by_the_server',
        'other_part_of_the_merge',
        'other_part_not_written_yet',
        'other_part_after_two_merges',
        'other_part_after_a_merge_without_a_row',
        'other_part_corrected',
        'absorbed_another',
        'marked_by_a_merge',
        'respelling_undone',
        'respelled_by_omi',
        'its_conversation_was_merged',
        'its_conversation_was_moved',
        'more_conversations_than_one_read_takes',
    ],
)
def test_text_of_a_recording_that_lost_nothing_is_stored(store, client, rows, marks):
    store.rows, store.tombstones = copy.deepcopy(rows), copy.deepcopy(marks)
    clear = _checks('clear')

    assert client.post(PATH, json=_body()).status_code == 503

    assert len(store.jobs) == 1
    assert set(store.rows) == {*rows, *store.jobs}
    assert _checks('clear') == clear + 1


@pytest.mark.parametrize(
    ('rows', 'marks', 'reason'),
    [
        ({'session-1': _recording(claims=[{'conversation_id': None}])}, {}, 'identity'),
        ({'session-1': _recording(id='another')}, {}, 'identity'),
        ({'session-1': _recording(owner_uid='someone')}, {}, 'identity'),
        ({'session-1': _merged(0, 60, 'a/b')}, {}, 'identity'),
        ({'session-1': _recording(claims='x')}, {}, 'marks'),
        ({'session-1': _recording(deleted_spans=['x'])}, {}, 'marks'),
        ({'session-1': _recording(deleted_spans=0)}, {}, 'marks'),
        ({'session-1': _recording(send_blocked_spans={})}, {}, 'marks'),
        ({'session-1': _recording(sync_merged_from='x')}, {}, 'marks'),
        ({'session-1': _recording(), 'kept': {'deleted': True}}, {}, 'marks'),
        ({'session-1': _recording(), 'kept': {**_spelling(), 'transcript_correction_overlay': 5}}, {}, 'marks'),
        ({'session-1': _whole('other', deleted_spans=REMOVED)}, {}, 'merged_from'),
        ({'session-1': _whole('other'), 'kept': CORRECTED}, {}, 'merged_from'),
        ({'session-1': _merged(0, 60, finished_at=None), 'whole': _whole(deleted_spans=REMOVED)}, {}, 'merged_into'),
        ({'session-1': _merged(0, 60), 'whole': _whole(deleted_spans=[{'start': None}])}, {}, 'merged_into'),
        (
            {'session-1': _merged(0, 60), 'whole': _whole(deleted_spans=[_claim('', 90, 80)])},
            {},
            'merged_into',
        ),
        ({'session-1': _merged(0, 60), 'whole': CUT}, {}, 'merged_into'),
        ({'session-1': _merged(0, 60)}, {}, 'merged_into'),
        ({'session-1': {**_merged(0, 60), 'deleted': False}, 'whole': _whole()}, {}, 'merged_into'),
        ({'session-1': _merged(0, 60, v3_claims_transferred_to='other'), 'whole': _whole()}, {}, 'merged_into'),
        ({'session-1': _recording(v3_claims_transferred_to='other')}, {}, 'merged_into'),
        (
            {'session-1': _recording(deleted=True, v3_rederive_live_undone='run', v3_claims_transferred_to='other')},
            {},
            'merged_into',
        ),
        ({'session-1': _recording(claims=[_claim(f'c{n}', n, n + 1) for n in range(501)])}, {}, 'marks'),
        (
            {'session-1': _merged(0, 60, sync_merged_from=['other']), 'whole': _whole(deleted_spans=REMOVED)},
            {},
            'merged_into',
        ),
        ({'whole': _whole(deleted_spans=REMOVED)}, {'session-1': {'sync_merged_into': 'whole'}}, 'merged_into'),
        (
            {
                'session-1': _merged(0, 60, 'whole', sync_merged_from=['whole']),
                'whole': _merged(0, 60, 'session-1', sync_merged_from=['session-1']),
            },
            {},
            'merge_loop',
        ),
        (
            {
                'session-1': _merged(0, 60, 'r0'),
                **{f'r{n}': _merged(0, 60, f'r{n + 1}', sync_merged_from=[f'r{n - 1}']) for n in range(1, 20)},
                'r0': _merged(0, 60, 'r1', sync_merged_from=['session-1']),
            },
            {},
            'merge_depth',
        ),
    ],
)
def test_a_doubt_keeps_the_text_with_the_client_and_never_calls_it_saved(store, client, rows, marks, reason):
    store.rows, store.tombstones = copy.deepcopy(rows), copy.deepcopy(marks)
    before = _checks('unclear', reason)

    assert _refused(client.post(PATH, json=_body()))

    assert (store.rows, store.jobs) == (rows, [])
    assert _checks('unclear', reason) == before + 1


@pytest.mark.parametrize('read', ['is_deleted', 'read_mark'])
def test_a_marker_that_cannot_be_read_asks_for_a_retry(store, client, monkeypatch, read):
    monkeypatch.setattr(conversation_tombstones, 'is_deleted', lambda *_: True)
    monkeypatch.setattr(conversation_tombstones, read, MagicMock(side_effect=ServiceUnavailable('down')))
    before = _checks('unclear', 'unreadable')

    answer = client.post(PATH, json=_body())

    assert answer.status_code == 503
    assert answer.headers['Retry-After']
    assert store.rows == {}
    assert _checks('unclear', 'unreadable') == before + 1


def test_marks_that_cannot_be_read_ask_for_a_retry(store, client):
    store.unreadable = True
    before = _checks('unclear', 'unreadable')

    answer = client.post(PATH, json=_body())

    assert answer.status_code == 503
    assert answer.headers['Retry-After']
    assert (store.rows, store.jobs) == ({}, [])
    assert _checks('unclear', 'unreadable') == before + 1


@pytest.fixture
def used(monkeypatch):
    """How much of each hourly limit is used up."""
    used = Counter()

    def check(_key, policy, limit, _window):
        used[policy] += 1
        return used[policy] <= limit, 0, 60

    def release(_key, policy):
        used[policy] -= 1

    monkeypatch.setattr(endpoints, 'check_rate_limit', check)
    monkeypatch.setattr(from_segments_uploader, 'check_rate_limit', check)
    monkeypatch.setattr(from_segments_uploader, 'release_rate_limit', release)
    monkeypatch.setattr(from_segments_uploader, 'get_effective_limit', lambda _policy: (REFUSED_AN_HOUR, 3600))
    return used


REFUSED_AN_HOUR = 40


def test_refused_texts_never_keep_a_new_recording_waiting(store, client, used):
    store.rows['session-1'] = CUT
    for _ in range(REFUSED_AN_HOUR):
        assert _refused(client.post(PATH, json=_body()))
    assert used['conversations:from-segments'] == 0

    assert client.post(PATH, json=_body(client_session_id='new')).status_code == 503
    assert len(store.jobs) == 1
    assert used['conversations:from-segments'] == 1

    # Past their own limit refused texts use up uploads again, so nobody can ask without an end.
    answers = [client.post(PATH, json=_body()).status_code for _ in range(30)]
    assert answers == [422] * 29 + [429]


def test_every_other_answer_uses_up_an_upload(store, client, used):
    store.tombstones['gone'] = {'deleted_at': datetime.now(timezone.utc)}
    assert client.post(PATH, json=_body(client_session_id='gone')).json()['status'] == 'deleted'
    assert client.post(PATH, json=_body()).status_code == 503
    assert used['conversations:from-segments'] == 2
    assert used['conversations:from-segments-refused'] == 0


@pytest.mark.parametrize('marked', [False, True], ids=['erased', 'legal_hold'])
@pytest.mark.parametrize('inline', [True, False], ids=['inline', 'durable'])
def test_a_text_taken_back_after_its_notes_were_asked_for_uses_up_an_upload(
    store, client, request, used, inline, marked
):
    """Otherwise deleting a part each time would give notes without an end."""

    def cut(upload):
        store.rows['session-1'] = copy.deepcopy(CUT)
        store.rows[upload].update(deleted=True, taken_back=True)
        if marked:
            store.tombstones[upload] = {'taken_back': True}

    def process(_uid, _language, conversation, **_kwargs):
        cut(conversation.id)
        return conversation

    if inline:
        request.getfixturevalue('byok')
        developer.process_conversation.side_effect = process
    store.after_admit = cut

    assert _refused(client.post(PATH, json=_body()))
    assert used['conversations:from-segments'] == 1
    assert used['conversations:from-segments-refused'] == 0


def test_a_refusal_stays_one_when_its_upload_cannot_be_given_back(store, client, used, monkeypatch):
    store.rows['session-1'] = CUT
    monkeypatch.setattr(from_segments_uploader, 'release_rate_limit', MagicMock(side_effect=RedisError('down')))
    assert _refused(client.post(PATH, json=_body()))


@pytest.mark.parametrize('recording_id', ['a/b', '..', '__x__', 'x' * 1501])
def test_an_id_that_names_no_recording_is_refused(store, client, monkeypatch, recording_id):
    monkeypatch.setattr(conversation_tombstones, 'is_deleted', MagicMock(side_effect=AssertionError('looked up')))

    assert client.post(PATH, json=_body(client_session_id=recording_id)).status_code == 422


def test_a_merged_recording_without_a_row_has_no_known_place_in_the_whole(store):
    store.tombstones['session-1'] = {'sync_merged_into': 'whole'}
    store.rows['whole'] = _whole()
    require_storable(store, 'uid1', 'session-1')

    store.rows['whole'] = _whole(deleted_spans=REMOVED)
    with pytest.raises(RecordingTextUnclear, match='merged_into'):
        require_storable(store, 'uid1', 'session-1')


@pytest.mark.parametrize('identity', ['upload', 'recording'])
def test_only_the_owners_delete_is_answered_deleted(store, client, identity):
    """A Mac erases its copy on ``deleted``. A merge leaves a marker too, and its words live on."""
    client.post(PATH, json=_body())
    [upload] = store.rows
    row, key = store.rows.pop(upload), upload if identity == 'upload' else 'session-1'

    store.tombstones = {key: {}}
    assert client.post(PATH, json=_body()).json()['status'] == 'deleted'

    for mark in ({'kept_by_merge': True}, {'sync_merged_into': 'whole'}):
        store.rows, store.tombstones, store.jobs = {'whole': _whole()}, {key: mark}, []
        answer = client.post(PATH, json=_body())
        if identity == 'upload':  # it was saved, and then became a part of another conversation
            assert (answer.json()['status'], answer.json()['discarded']) == ('completed', False)
            assert store.jobs == []
        elif 'kept_by_merge' in mark:  # nothing says where its words are
            assert _refused(answer)
        else:
            assert answer.status_code == 503 and store.jobs == [upload]
    assert row['id'] == upload


@pytest.mark.parametrize('inline', [True, False], ids=['inline', 'durable'])
def test_a_part_deleted_after_the_upload_arrived_is_not_stored(store, client, request, inline):
    if inline:
        request.getfixturevalue('byok')
    store.rows['session-1'] = _recording()
    store.before_create = lambda: store.rows.update({'session-1': copy.deepcopy(CUT)})

    assert _refused(client.post(PATH, json=_body()))
    assert store.rows == {'session-1': CUT}


def test_a_part_deleted_before_the_retry_takes_the_stored_text_back(store, client):
    store.unavailable = developer.lifecycle_service.FinalizationDispatchUnavailable('contended')
    assert client.post(PATH, json=_body()).status_code == 503
    store.unavailable = None
    store.rows['session-1'] = copy.deepcopy(CUT)

    assert _refused(client.post(PATH, json=_body()))
    assert store.rows == {'session-1': CUT}
    assert store.jobs == []


@pytest.mark.parametrize('hold', list(HOLD_ERRORS))
def test_a_text_the_server_took_back_is_never_answered_deleted(store, client, hold):
    """Under a legal hold the row stays hidden with a marker, and an unreadable hold erases nothing yet."""
    store.unavailable = developer.lifecycle_service.FinalizationDispatchUnavailable('contended')
    assert client.post(PATH, json=_body()).status_code == 503
    store.unavailable, store.hold = None, hold
    store.rows['session-1'] = copy.deepcopy(CUT)

    answers = [client.post(PATH, json=_body()) for _ in range(3)]

    assert all(answer.status_code == 503 if hold == 'unreadable' else _refused(answer) for answer in answers)
    del store.rows['session-1']
    assert [row['deleted'] for row in store.rows.values()] == ([] if hold == 'none' else [True])
    assert store.jobs == []


@pytest.mark.parametrize(
    ('hidden', 'refused'), [({'deleted': True, 'taken_back': True}, True), ({'deleted': True}, False)]
)
def test_a_row_hidden_while_the_request_waits_is_not_called_deleted(store, client, hidden, refused):
    """Without its owner's marker nobody knows of a delete, and a Mac would erase its copy."""
    store.after_admit = lambda conversation_id: store.rows[conversation_id].update(status='completed', **hidden)

    answer = client.post(PATH, json=_body())

    assert _refused(answer) if refused else answer.status_code == 503


def test_a_row_that_was_only_hidden_is_removed_by_the_next_upload(store, client):
    """The worker gave up on it: hidden with status completed, and nobody was shown its words."""
    client.post(PATH, json=_body())
    [upload] = store.rows
    store.rows[upload].update(status=ConversationStatus.completed, deleted=True, taken_back=True)
    store.rows['session-1'] = copy.deepcopy(CUT)

    assert _refused(client.post(PATH, json=_body()))
    assert store.rows == {'session-1': CUT}


def test_a_part_deleted_while_the_request_wrote_the_notes_takes_the_text_back(store, client, byok):
    def process(_uid, _language, conversation, **_kwargs):
        store.rows['session-1'] = copy.deepcopy(CUT)
        return conversation

    developer.process_conversation.side_effect = process

    assert _refused(client.post(PATH, json=_body()))
    assert store.rows == {'session-1': CUT}
    assert store.persisted == []


def test_notes_that_could_not_be_saved_are_never_answered_completed(store, client, byok, monkeypatch):
    developer.process_conversation.side_effect = lambda _uid, _language, conversation, **_kwargs: conversation
    monkeypatch.setattr(conversations_db, 'persist_processing_result_with_lifecycle', lambda *_, **__: False)

    assert client.post(PATH, json=_body()).status_code == 503


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('state', 'recording', 'taken_back'),
    [
        ({'status': 'in_progress'}, CUT, True),
        ({'status': 'processing'}, CUT, True),
        ({'status': 'processing', 'deferred': True}, CUT, False),
        ({'status': 'completed'}, CUT, False),
        ({'status': 'processing'}, None, False),
    ],
)
async def test_the_worker_takes_back_a_text_only_before_it_was_shown(store, caplog, state, recording, taken_back):
    upload = {'id': 'c1', **state, 'external_data': {'from_segments_client_session_id': 'session-1'}}
    store.rows = {'c1': upload, **({'session-1': recording} if recording else {})}
    # The worker read the row before all this. Only what the row says now decides.
    read_earlier = {**upload, 'status': 'processing'}

    assert await finalizer._upload_was_deleted('uid1', 'c1', read_earlier) is taken_back
    assert ('c1' not in store.rows) is taken_back
    assert caplog.text.count('from_segments_text_taken_back') == taken_back


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('state', 'waits'),
    [
        ({}, True),
        ({'status': 'completed'}, False),
        ({'deleted': True}, False),
        ({'finalization_job_id': 'a newer one'}, False),
        ({'external_data': {}}, False),
    ],
)
async def test_an_upload_whose_save_was_refused_keeps_its_job_while_it_is_unfinished(store, state, waits):
    external = {'from_segments_client_session_id': 'session-1'}
    store.rows = {'c1': {'status': 'processing', 'finalization_job_id': 'job', 'external_data': external, **state}}

    assert await finalizer._upload_still_waits('uid1', 'c1', store.rows['c1'], 'job') is waits


@pytest.mark.parametrize('path', ['dead_letter', 'orphan_terminal'])
@pytest.mark.parametrize(('recording', 'hidden'), [(CUT, True), (_recording(claims='x'), True), (_recording(), False)])
def test_a_worker_that_gives_up_never_shows_a_text_that_lost_words(store, caplog, path, recording, hidden):
    """It closes the row as kept, so that write would be the first to show it."""
    store.rows = {'session-1': recording}
    row = {
        'status': 'processing',
        'external_data': {'from_segments_client_session_id': 'session-1'},
        'transcript_segments': [{'text': 'the pilot budget is eight thousand dollars'}],
        'relevance_decision': {'verdict': 'keep', 'decided_by': 'model', 'reason': 'test', 'rules_version': 1},
    }
    ref = SimpleNamespace(_client=store, path='users/uid1/conversations/c1', id='c1')
    if path == 'dead_letter':
        ref.collection = lambda _name: SimpleNamespace(limit=lambda _n: SimpleNamespace(stream=lambda **_: []))
        closed = conversation_terminal_title.dead_letter_conversation_updates(
            'uid1', row, ref, None, 'processing_failed', None, lambda _: False
        )
    else:
        closed = conversation_terminal_title.kept_row_terminal_update('uid1', row, ref, {'status': 'completed'}, None)

    assert closed['status'] == 'completed'
    assert {closed.get('deleted', False), closed.get('taken_back', False)} == {hidden}
    assert caplog.text.count('from_segments_text_taken_back') == hidden


@pytest.mark.asyncio
@pytest.mark.parametrize(('state', 'finished'), [({}, False), ({'status': 'completed'}, True)])
async def test_a_job_whose_save_was_refused_runs_again_unless_the_upload_is_finished(
    store, monkeypatch, state, finished
):
    external = {'from_segments_client_session_id': 'session-1'}
    store.rows = {'c1': {'id': 'c1', 'status': 'processing', 'finalization_job_id': 'job', 'external_data': external}}
    conversation = SimpleNamespace(id='c1', status=ConversationStatus.processing, language='en', discarded=False)

    def process(_uid, _language, _conversation, **kwargs):
        store.rows['c1'].update(state)
        kwargs['persistence_observer'](False)
        return conversation

    monkeypatch.setattr(finalizer, 'deserialize_conversation', lambda _data: conversation)
    monkeypatch.setattr(finalizer, 'get_cached_user_geolocation', lambda _uid: None)
    monkeypatch.setattr(finalizer, 'process_conversation', process)
    monkeypatch.setattr(finalizer.finalization_jobs_db, 'defer_sync_revision_fence', lambda *_: False)
    job = finalizer.finalize_persisted_conversation(
        'uid1', 'c1', finalization_job_id='job', dispatch_generation=1, lease_epoch=1
    )

    if finished:
        assert await job == finalizer.ConversationFinalizationDisposition.fenced
    else:
        with pytest.raises(finalizer.ConversationFinalizationError, match='processing_failed'):
            await job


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
        store.tombstones[conversation_id if identity == 'row' else 'session-1'] = {}

    store.after_admit = finish_and_delete

    assert client.post(PATH, json=_body()).json()['status'] == 'deleted'


@pytest.mark.asyncio
@pytest.mark.parametrize(('tombstoned', 'removes_row'), [('c1', False), ('session-1', True)])
async def test_finalization_job_stops_for_a_deleted_upload(store, tombstoned, removes_row):
    store.tombstones[tombstoned] = {}
    store.rows['c1'] = {'id': 'c1', 'external_data': {'from_segments_client_session_id': 'session-1'}}

    disposition, _data, _conversation = await finalizer._load_admitted_conversation(
        'uid1', 'c1', 'job', 1, 1, developer.ProcessingTrigger.CLIENT_FINALIZE
    )

    assert disposition == finalizer.ConversationFinalizationDisposition.fenced
    assert (store.rows == {}) is removes_row


def test_delete_during_notes_answers_deleted_instead_of_asking_for_a_retry(store, client):
    store.after_admit = lambda _conversation_id: store.tombstones.update({'session-1': {}})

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
    store.tombstones.update({'session-1': {}})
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
        store.tombstones.update({'session-1': {}})
        return conversation

    def finish_and_delete(_conversation_id):
        store.finish()
        store.tombstones.update({'session-1': {}})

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
