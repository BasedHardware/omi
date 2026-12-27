"""POST /v1/conversations/from-segments stores the transcript and leaves the notes to the finalization job."""

import asyncio
import copy
import threading
from collections import Counter
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock
import zlib

import fakeredis
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from google.api_core.exceptions import DeadlineExceeded, ServiceUnavailable
from google.cloud import firestore
import pytest
from redis.exceptions import RedisError

import database.conversations as conversations_db
from database import conversation_tombstones, legal_holds, recording_text_replay, redis_db
from database.recording_text_replay import RemovedSpeech, require_untouched
from database.transcript_pointer import MultipartTranscriptUnreadable, TranscriptPointerFetchError
import routers.developer as developer
from models.conversation_enums import ConversationStatus
from utils.batch_pipeline import realtime_webhooks
from utils.byok import set_byok_keys
from utils.conversations import deleted_upload, finalizer
from utils.other import from_segments_uploader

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

WITHOUT_AN_END = 'a request must not wait for this read without an end'


class Ref:
    def __init__(self, path, store=None):
        self.path, self.store = path, store

    def collection(self, name):
        return Ref(f'{self.path}/{name}'.lstrip('/'), self.store)

    document = collection

    def get(self, *, field_paths=None, transaction=None, timeout=None):
        assert timeout or '/recording_sessions/' not in self.path, WITHOUT_AN_END
        return next(self.store.get_all([self], field_paths=field_paths, transaction=transaction))

    def where(self, *, filter):
        return Query(self, filter)


class Query:
    """One equality, as Firestore answers it: only documents that have the field."""

    def __init__(self, collection, condition):
        self.collection, self.condition, self.most = collection, condition, None

    def select(self, fields):
        assert not fields, 'the ids are enough'
        return self

    def limit(self, most):
        self.most = most
        return self

    def stream(self, *, transaction, timeout):
        assert timeout, WITHOUT_AN_END
        if self.collection.store.slow == self.collection.path.split('/')[2]:
            raise DeadlineExceeded('slow')

        def value(row):
            for name in self.condition.field_path.split('.'):
                row = (row or {}).get(name)
            return row

        rows = self.collection.store.table(self.collection.path)
        return [SimpleNamespace(id=key) for key in rows if value(rows[key]) == self.condition.value][: self.most]


class Store(Ref):
    """The conversation rows and the finalization outbox. The worker is ``finish``."""

    def __init__(self):
        super().__init__('', self)
        self.rows = {}
        self.jobs = []
        self.tombstones = {}
        self.sessions = {}
        self.tapped = True  # A person started the delete that wrote the markers.
        self.unavailable = None
        self.unreadable = False
        self.slow = None  # The collection whose query runs out of time.
        self.before_create = lambda: None
        self.before_trim = lambda: None
        self.after_admit = lambda conversation_id: None
        self.on_read = lambda: None
        self.hold = 'none'
        self.persisted = []
        self.byok_keys = {}

    def table(self, path):
        tables = {'conversations': self.rows, conversation_tombstones.COLLECTION: self.tombstones}
        return {**tables, 'recording_sessions': self.sessions}[path.split('/')[2]]

    def get_all(self, refs, *, field_paths, transaction, timeout=None):
        if self.unreadable:
            raise ServiceUnavailable('down')
        assert len(refs) <= 100
        assert timeout or field_paths != recording_text_replay._FIELDS, WITHOUT_AN_END
        for ref in refs:
            rows, key = self.table(ref.path), ref.path.split('/')[-1]
            row = rows.get(key)
            if row is not None and field_paths is not None:
                row = {k: v for k, v in row.items() if k in field_paths}
            yield SimpleNamespace(
                reference=ref,
                exists=row is not None,
                to_dict=lambda row=row: copy.deepcopy(row),
                update_time=repr(rows.get(key)),  # Another one after every write.
            )

    def create(self, uid, data, **_kwargs):
        self.before_create()
        require_untouched(self, uid, data, lambda: data['transcript_segments'])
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

    def check_hold(self, *_args, **_kwargs):
        if HOLD_ERRORS[self.hold]:
            raise HOLD_ERRORS[self.hold]

    def trim(self, _uid, conversation_id, segments, *, firestore_client, guard, row_updates):
        self.before_trim()
        guard(None)
        if conversation_id not in self.rows:
            return False
        row = self.rows[conversation_id]
        row['transcript_segments'] = copy.deepcopy(segments)
        for path, value in row_updates.items():
            parent, name = path.split('.')
            if value is firestore.DELETE_FIELD:
                row[parent].pop(name, None)
            else:
                row[parent][name] = value
        return True

    def erases_voice_samples(self, _uid, *marker_ids):
        return self.tapped and any(marker_id in self.tombstones for marker_id in marker_ids)

    def hide(self, _uid, conversation_id, *, legal_hold_deferred, arm_erasure, voice_samples_too):
        assert legal_hold_deferred and not arm_erasure and voice_samples_too is self.tapped
        self.rows[conversation_id]['deleted'] = True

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
    monkeypatch.setattr(conversation_tombstones, 'erases_voice_samples', store.erases_voice_samples)
    monkeypatch.setattr(deleted_upload, 'assert_account_deletion_permitted', store.check_hold)
    monkeypatch.setattr(deleted_upload, 'assert_legal_hold_inactive_transaction', store.check_hold)
    monkeypatch.setattr(deleted_upload, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(conversations_db, 'update_conversation_segments', store.trim)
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
        store.tombstones[conversation_id] = {}

    store.after_admit = delete

    response = client.post(PATH, json=_body())
    retry = client.post(PATH, json=_body())

    assert response.status_code == retry.status_code == 200
    assert response.json()['status'] == retry.json()['status'] == 'deleted'
    assert store.rows == {}


AT = datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest.mark.parametrize('removed', ['gone', 'hidden'])
def test_a_card_deleted_after_its_answer_stays_deleted(store, client, removed):
    """The client hears ``completed`` and asks again before it shows the card, or later."""
    store.after_admit = lambda _conversation_id: store.finish()
    assert client.post(PATH, json=_body()).json()['status'] == 'completed'
    [upload] = store.rows
    store.tombstones[upload] = {}
    if removed == 'gone':
        store.rows.clear()
    else:
        store.rows[upload]['deleted'] = True

    assert [client.post(PATH, json=_body()).json()['status'] for _ in range(2)] == ['deleted', 'deleted']
    assert store.jobs == [upload]
    assert not [row for row in store.rows.values() if not row.get('deleted')]


def _claim(conversation_id, start, end):
    return {
        'conversation_id': conversation_id,
        'start': AT + timedelta(seconds=start),
        'end': AT + timedelta(seconds=end),
    }


def _recording(start=0, end=120, **fields):
    span = _claim('', start, end)
    times = {'started_at': span['start'], 'finished_at': span['end']}
    return {'recording': True, 'claims': [_claim('kept', 60, 120)], **times, **fields}


def _merged(start, end, into='whole', **fields):
    return _recording(start, end, claims=[], deleted=True, sync_merged_into=into, **fields)


def _whole(*parts, **fields):
    return _recording(sync_merged_from=list(parts or ['session-1']), **fields)


def _chain(length, **fields):
    """Pieces that arrived newest first, so each one became a part of the next. Every link is there."""
    ids = ['session-1', *(f'r{n}' for n in range(length - 1)), 'whole']
    rows = {
        key: _merged(0, 120, ids[place + 1], sync_merged_from=ids[max(place - 1, 0) : place])
        for place, key in enumerate(ids[:-1])
    }
    return {**rows, 'whole': _whole(ids[-2], **fields)}


def _spelling(source='user', undone=False):
    """A corrected word, as the chat, the review page and Omi's own nightly pass all store it."""
    entry = {'kind': 'spelling', 'before': 'Jon', 'after': 'John', 'source': source, 'undone': undone}
    return {'has_transcript_corrections': True, 'transcript_correction_overlay': {'source': [entry]}}


def _passage(text, start, end):
    return {'text': text, 'start': start, 'end': end}


def _both(**overrides):
    """The whole recording as the client kept it: words in its first minute and at the end of its second."""
    passages = [_passage('opening', 0.0, 5.0), _passage('ending', 115.0, 120.0)]
    return _body(**{'transcript_segments': passages, **overrides})


OPENING = [_claim('removed', 0, 60)]
ENDING = [_claim('removed', 60, 120)]
CUT = _recording(deleted_spans=OPENING)
CORRECTED = {'has_user_transcript_corrections': True}


def _checks(outcome, reason='none'):
    return deleted_upload.OMI_FROM_SEGMENTS_TEXT_CHECKS_TOTAL.labels(outcome=outcome, reason=reason)._value.get()


def _not_stored(answer):
    """Not ``deleted``, which makes a Mac erase its copy, and not ``completed``, after which it may."""
    return answer.status_code == 422 and answer.json()['detail']['code'] == 'recording_text_not_stored'


def _uploads(store):
    return [row for row in store.rows.values() if 'transcript_segments' in row]


def _words(row):
    return [passage['text'] for passage in row['transcript_segments']]


@pytest.mark.parametrize('inline', [True, False], ids=['inline', 'durable'])
@pytest.mark.parametrize(
    ('rows', 'marks'),
    [
        ({'session-1': _recording(claims=[], deleted_spans=OPENING, v3_audio_purge_pending=True)}, {}),
        ({'session-1': _recording(claims=[], v3_audio_purge_pending=True)}, {}),
        ({'session-1': _recording(claims=[], v3_audio_erased=True)}, {}),
        ({'session-1': _recording(deleted=True)}, {}),
        ({'session-1': _recording(pre_pairing_quarantined=True)}, {}),
        ({'session-1': _recording(deleted_spans=[*OPENING, *ENDING])}, {}),
        ({'session-1': _recording(**CORRECTED)}, {}),
        ({'session-1': _recording(**_spelling())}, {}),
        ({'session-1': _merged(0, 60), 'whole': _whole()}, {'whole': {}}),
        ({'session-1': _merged(0, 60), 'whole': _whole(deleted=True)}, {}),
        (_chain(3, deleted_spans=[*OPENING, *ENDING]), {}),
    ],
    ids=[
        'every_part',
        'being_erased',
        'erased',
        'hidden',
        'recorded_before_the_pairing',
        'both_parts',
        'corrected',
        'respelled',
        'merged_then_deleted',
        'merged_then_hidden',
        'merged_then_both_parts',
    ],
)
def test_text_that_lost_all_its_words_is_never_stored_again(store, client, request, monkeypatch, inline, rows, marks):
    sent = MagicMock()
    monkeypatch.setattr(developer, 'dispatch_uploaded_transcript', sent)
    if inline:
        request.getfixturevalue('byok')
    store.rows, store.tombstones = copy.deepcopy(rows), copy.deepcopy(marks)
    refused = _checks('refused')

    answers = [client.post(PATH, json=_both()) for _ in range(2)]

    assert all(map(_not_stored, answers))
    assert (store.rows, store.jobs) == (rows, [])
    assert _checks('refused') == refused + 2
    sent.assert_not_called()


@pytest.mark.parametrize('inline', [True, False], ids=['inline', 'durable'])
@pytest.mark.parametrize(
    ('rows', 'marks', 'kept'),
    [
        ({'session-1': CUT}, {}, 'ending'),
        ({'session-1': _recording(deleted_spans=ENDING)}, {}, 'opening'),
        ({'session-1': _recording(send_blocked_spans=OPENING)}, {}, 'ending'),
        ({'session-1': _recording(claims=[*OPENING, _claim('kept', 60, 120)])}, {'removed': {}}, 'ending'),
        ({'session-1': _recording(), 'kept': {'deleted': True}}, {}, 'opening'),
        ({'session-1': _recording(), 'kept': {'pre_pairing_quarantined': True}}, {}, 'opening'),
        ({'session-1': _recording(), 'kept': {'owner_uid': 'someone'}}, {}, 'opening'),
        ({'session-1': _recording(), 'kept': {'id': 'another'}}, {}, 'opening'),
        ({'session-1': _recording(), 'kept': CORRECTED}, {}, 'opening'),
        ({'session-1': _recording(), 'kept': _spelling()}, {}, 'opening'),
        ({'session-1': _recording(0, 60, **CORRECTED)}, {}, 'ending'),
        ({'session-1': _merged(0, 60), 'whole': _whole(deleted_spans=OPENING)}, {}, 'ending'),
        ({'session-1': _merged(0, 60), 'whole': _whole(deleted_spans=ENDING)}, {}, 'opening'),
        ({'session-1': _merged(0, 60), 'whole': _whole(), 'kept': CORRECTED}, {}, 'opening'),
        ({'session-1': _merged(0, 60, deleted_spans=OPENING), 'whole': _whole()}, {}, 'ending'),
        (_chain(40, deleted_spans=OPENING), {}, 'ending'),
        (
            {'session-1': _merged(0, 60, 'between'), 'whole': _whole('between', deleted_spans=OPENING)},
            {'between': {'sync_merged_into': 'whole'}},
            'ending',
        ),
        (
            {'session-1': _whole('other', deleted_spans=ENDING), 'other': _merged(60, 120, 'session-1')},
            {},
            'opening',
        ),
        ({'session-1': _whole('other', deleted_spans=OPENING, sync_live_target=True)}, {}, 'ending'),
    ],
    ids=[
        'part',
        'last_part',
        'held',
        'cut_not_written_yet',
        'hidden_without_a_marker',
        'recorded_before_the_pairing',
        'anothers_conversation',
        'another_conversation',
        'corrected_conversation',
        'respelled_conversation',
        'corrected_and_the_client_has_more',
        'merged_then_its_part',
        'merged_then_the_other_part',
        'merged_then_corrected',
        'part_then_merged',
        'merged_forty_times',
        'merged_twice_without_a_row',
        'absorbed_another_which_lost_its_words',
        'live_while_it_absorbed_another',
    ],
)
def test_words_nobody_removed_are_stored_and_the_client_is_never_told_that_all_were(
    store, client, request, monkeypatch, caplog, inline, rows, marks, kept
):
    sent = MagicMock()
    monkeypatch.setattr(developer, 'dispatch_uploaded_transcript', sent)
    if inline:
        request.getfixturevalue('byok')
        developer.process_conversation.side_effect = lambda _uid, _language, conversation, **_kwargs: conversation
    store.rows, store.tombstones = copy.deepcopy(rows), copy.deepcopy(marks)
    partial, clear = _checks('partial'), _checks('clear')

    first = client.post(PATH, json=_both())

    [upload] = _uploads(store)
    assert _words(upload) == [kept]
    assert _not_stored(first) if inline else first.status_code == 503
    assert sent.call_args.args[1].transcript_segments[0].text == kept
    store.rows[upload['id']]['status'] = ConversationStatus.completed

    assert all(_not_stored(client.post(PATH, json=_both())) for _ in range(2))
    assert _uploads(store) == [upload | {'status': ConversationStatus.completed}]
    assert store.jobs == ([] if inline else [upload['id']])
    assert (_checks('partial'), _checks('clear')) == (partial + 2 + inline, clear)
    assert caplog.text.count('from_segments_text_partial') == 2 + inline


def _continued(**fields):
    """The conversation in which the server went on with the recording. The client doesn't know its id."""
    return _recording(external_data={'recording_origin_id': 'session-1'}, **fields)


GONE_ON = {'deleted_at': AT, 'recording_origin_id': 'session-1'}
POINTER = {'live_continuation': {'conversation_id': 'later-1', 'recording_session_id': 'generated'}}


@pytest.mark.parametrize('inline', [True, False], ids=['inline', 'durable'])
@pytest.mark.parametrize(
    ('row', 'mark', 'session'),
    [
        (_continued(deleted_spans=OPENING), None, {}),
        (_continued(**CORRECTED), None, {}),
        (_continued(deleted=True), None, {}),
        (None, GONE_ON, {}),
        (None, {'deleted_at': AT}, POINTER),
    ],
    ids=['one_part_deleted', 'corrected', 'hidden', 'deleted', 'deleted_before_marks_named_the_recording'],
)
def test_words_removed_where_the_server_went_on_with_the_recording_never_return(
    store, client, request, inline, row, mark, session
):
    if inline:
        request.getfixturevalue('byok')
    store.rows = {'later-1': row} if row else {}
    store.tombstones = {'later-1': mark} if mark else {}
    store.sessions = {'session-1': session}

    refused, elsewhere = _checks('refused', 'continued'), _checks('refused')

    assert all(_not_stored(client.post(PATH, json=_both())) for _ in range(2))
    assert _uploads(store) == []
    assert (_checks('refused', 'continued'), _checks('refused')) == (refused + 2, elsewhere)


@pytest.mark.parametrize('inline', [True, False], ids=['inline', 'durable'])
@pytest.mark.parametrize('when', ['choosing', 'storing'])
@pytest.mark.parametrize('slow', ['conversations', conversation_tombstones.COLLECTION])
def test_a_slow_search_for_later_conversations_asks_for_a_retry(store, client, request, inline, when, slow):
    """The client keeps its text and comes back. Never a refusal, and nothing is stored without the answer."""
    if inline:
        request.getfixturevalue('byok')
        developer.process_conversation.side_effect = lambda _uid, _language, conversation, **_kwargs: conversation
    if when == 'choosing':
        store.slow = slow
    else:
        store.before_create = lambda: setattr(store, 'slow', slow)
    unreadable = _checks('unclear', 'unreadable')

    answer = client.post(PATH, json=_both())

    assert (answer.status_code, bool(answer.headers['Retry-After'])) == (503, True)
    assert (_uploads(store), store.jobs) == ([], [])
    assert _checks('unclear', 'unreadable') == unreadable + 1
    store.slow, store.before_create = None, lambda: None
    store.after_admit = lambda _conversation_id: store.finish()
    assert client.post(PATH, json=_both()).status_code == 200
    assert len(_uploads(store)[0]['transcript_segments']) == 2


@pytest.mark.parametrize('when', ['between', 'before_the_retry'])
def test_a_part_deleted_there_while_the_text_is_being_sent_is_not_missed(store, client, when):
    def cut():
        store.rows['later-1'] = _continued(deleted_spans=OPENING)

    if when == 'between':
        store.before_create = cut
    else:
        store.unavailable = developer.lifecycle_service.FinalizationDispatchUnavailable('contended')
    assert client.post(PATH, json=_both()).status_code == 503
    assert len(_uploads(store)) == (when == 'before_the_retry')

    store.unavailable = None
    cut()
    assert _not_stored(client.post(PATH, json=_both()))
    stored = [(row['status'], row['transcript_segments']) for row in _uploads(store)]
    assert stored == ([('in_progress', [])] if when == 'before_the_retry' else [])


def test_a_recording_that_went_on_untouched_is_stored_whole(store, client):
    """Neither the server's own cleanup of an empty conversation nor another recording's delete says anything."""
    store.rows = {'later-1': _continued(), 'other': _recording(external_data={'recording_origin_id': 'session-2'})}
    store.tombstones = {'elsewhere': {'recording_origin_id': 'session-2'}, 'unnamed': {}}
    store.sessions = {'session-1': {'live_continuation': {'conversation_id': 'was-empty'}}}
    store.after_admit = lambda _conversation_id: store.finish()

    assert client.post(PATH, json=_both()).json()['status'] == 'completed'
    assert [_words(row) for row in _uploads(store)] == [['opening', 'ending']]


def test_a_recording_that_names_itself_as_the_last_one_is_judged_by_its_own_times(store, client):
    store.rows = {'session-1': _recording(deleted_spans=OPENING)}
    store.sessions = {'session-1': {'live_continuation': {'conversation_id': 'session-1'}}}

    client.post(PATH, json=_both())
    assert [_words(row) for row in _uploads(store)] == [['ending']]


def test_too_many_continuations_to_look_at_store_nothing(store, client):
    store.rows = {f'later-{n}': _continued() for n in range(101)}
    unclear = _checks('unclear', 'marks')

    assert _not_stored(client.post(PATH, json=_both()))
    assert _checks('unclear', 'marks') == unclear + 1
    del store.rows['later-0']
    client.post(PATH, json=_both())
    assert len(_uploads(store)) == 1


def test_a_delete_marks_which_recording_the_conversation_belonged_to():
    def mark(external):
        return conversation_tombstones.deletion_metadata('later-1', {'external_data': external}, AT)

    assert mark({'recording_origin_id': 'session-1', 'other': 'x'})['recording_origin_id'] == 'session-1'
    assert 'recording_origin_id' not in {**mark({}), **mark(None)}


@pytest.mark.parametrize('times', [(70.0, 65.0), (float('nan'), 70.0), (65.0, float('inf'))])
def test_a_passage_without_usable_times_is_never_taken_for_an_untouched_one(times):
    removed = RemovedSpeech(AT, ((AT, AT + timedelta(seconds=60)),))

    assert removed.spares(_passage('ending', 65.0, 70.0))
    assert not removed.spares(_passage('ending', *times))


@pytest.mark.parametrize('inline', [True, False], ids=['inline', 'durable'])
def test_a_text_sent_long_after_its_recording_changes_nothing_its_owner_did(store, client, request, inline):
    """A Mac that had given up sends again after an update. Since then one part was deleted and one corrected."""
    if inline:
        request.getfixturevalue('byok')
        developer.process_conversation.side_effect = lambda _uid, _language, conversation, **_kwargs: conversation
    store.after_admit = lambda _conversation_id: store.finish()
    claims = [_claim('corrected', 40, 80), _claim('kept', 80, 120)]
    corrected = {'transcript_segments': [_passage('as its owner wrote it', 0.0, 5.0)], **CORRECTED}
    store.rows = {
        'session-1': _recording(claims=claims, deleted_spans=[_claim('removed', 0, 40)]),
        'corrected': corrected,
    }
    store.tombstones = {'removed': {}}
    before = copy.deepcopy(store.rows)
    heard = [_passage('deleted', 0.0, 5.0), _passage('as it was heard', 45.0, 50.0), _passage('untouched', 85.0, 90.0)]

    assert _not_stored(client.post(PATH, json=_body(transcript_segments=heard)))
    after = copy.deepcopy(store.rows)
    [upload] = [after[key] for key in after.keys() - before.keys()]
    assert _words(upload) == ['untouched']
    assert {key: after[key] for key in before} == before

    if inline:
        store.rows[upload['id']]['status'] = after[upload['id']]['status'] = ConversationStatus.completed
    assert all(_not_stored(client.post(PATH, json=_body(transcript_segments=heard))) for _ in range(3))
    assert store.rows == after


def test_a_passage_that_crosses_the_edge_of_a_cut_stays_with_the_client(store, client):
    """Its words can't be told apart, and one that only touches the edge has none of them."""
    store.rows['session-1'] = CUT
    edges = [(0, 60), (59.9, 61), (60, 61)]
    client.post(PATH, json=_body(transcript_segments=[_passage(str(n), *edge) for n, edge in enumerate(edges)]))

    [upload] = _uploads(store)
    assert _words(upload) == ['2']


def test_what_describes_the_whole_text_is_not_kept_with_a_part_of_it(store, client):
    unit = {'id': 'u', 'start_ms': 0, 'end_ms': 5000}
    evidence = {
        'capability': 'stable_artifact',
        'capture_root': 'session-1',
        'clock_domain': 'desktop_session_ms',
        'lineage': 'complete',
        'units': [unit],
    }
    client.post(PATH, json=_both(capture_evidence=evidence))
    [upload] = _uploads(store)
    assert upload['external_data']['capture_evidence']['units']

    store.rows = {'session-1': CUT}
    client.post(PATH, json=_both(capture_evidence=evidence))
    [upload] = _uploads(store)
    assert upload['external_data']['capture_evidence']['coverage'] == 'unknown'


@pytest.mark.parametrize(
    ('rows', 'marks'),
    [
        ({'session-1': _recording()}, {}),
        ({'session-1': _recording(claims=None, deleted_spans=None, send_blocked_spans=[])}, {}),
        ({'session-1': {'status': 'completed'}}, {}),
        ({'session-1': _recording(deleted=True, v3_rederive_live_undone='run')}, {}),
        ({'session-1': _merged(300, 420), 'whole': _whole(deleted_spans=OPENING)}, {}),
        ({'session-1': _merged(300, 420), 'whole': _whole(claims=OPENING)}, {'removed': {}}),
        (_chain(200), {}),
        ({'session-1': _whole('other')}, {}),
        ({'session-1': _merged(0, 60), 'whole': _whole()}, {'session-1': {'sync_merged_into': 'whole'}}),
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
        'merged_two_hundred_times',
        'absorbed_another',
        'marker_of_its_own_merge',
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

    assert client.post(PATH, json=_both()).status_code == 503
    store.finish()

    assert client.post(PATH, json=_both()).json()['status'] == 'completed'
    assert set(store.rows) == {*rows, *store.jobs}
    assert _words(store.rows[store.jobs[0]]) == ['opening', 'ending']
    assert _checks('clear') == clear + 1


@pytest.mark.parametrize(
    ('rows', 'marks', 'reason'),
    [
        ({'session-1': _recording(claims=[{'conversation_id': None}])}, {}, 'identity'),
        ({'session-1': _recording(id='another')}, {}, 'identity'),
        ({'session-1': _recording(owner_uid='someone')}, {}, 'identity'),
        ({'session-1': _merged(0, 60, 'a/b')}, {}, 'identity'),
        ({'session-1': _whole('a/b', deleted_spans=OPENING)}, {}, 'identity'),
        ({'session-1': _recording(claims='x')}, {}, 'marks'),
        ({'session-1': _recording(deleted_spans=['x'])}, {}, 'marks'),
        ({'session-1': _recording(deleted_spans=0)}, {}, 'marks'),
        ({'session-1': _recording(send_blocked_spans={})}, {}, 'marks'),
        ({'session-1': _recording(sync_merged_from='x')}, {}, 'marks'),
        ({'session-1': _recording(finished_at=None, **CORRECTED)}, {}, 'marks'),
        ({'session-1': _recording(), 'kept': {**_spelling(), 'transcript_correction_overlay': 5}}, {}, 'marks'),
        ({'session-1': _recording(claims=[_claim(f'c{n}', n, n + 1) for n in range(501)])}, {}, 'marks'),
        ({'session-1': _merged(0, 60), 'whole': _whole(deleted_spans=[{'start': None}])}, {}, 'marks'),
        ({'session-1': _merged(0, 60), 'whole': _whole(deleted_spans=[_claim('', 90, 80)])}, {}, 'marks'),
        ({'session-1': _whole('other', deleted_spans=OPENING)}, {}, 'merged_from'),
        ({'session-1': _whole('other'), 'kept': CORRECTED}, {}, 'merged_from'),
        (
            {'session-1': _whole('other', deleted_spans=ENDING), 'other': _merged(0, 60, 'session-1')},
            {},
            'merged_from',
        ),
        ({'session-1': _recording(started_at=None, deleted_spans=OPENING)}, {}, 'merged_from'),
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
        ({'whole': _whole(deleted_spans=OPENING)}, {'session-1': {'sync_merged_into': 'whole'}}, 'merged_into'),
        ({'session-1': _recording(), 'whole': _whole()}, {'session-1': {'sync_merged_into': 'whole'}}, 'merged_into'),
        ({'session-1': _recording()}, {'session-1': {'kept_by_merge': True}}, 'merged_into'),
        ({}, {'session-1': {'kept_by_merge': True}}, 'merged_into'),
        (
            {
                'session-1': _merged(0, 60, 'whole', sync_merged_from=['whole']),
                'whole': _merged(0, 60, 'session-1', sync_merged_from=['session-1']),
            },
            {},
            'merge_loop',
        ),
        (_chain(256), {}, 'merge_depth'),
    ],
)
def test_a_doubt_keeps_the_text_with_the_client_and_never_calls_it_saved(store, client, rows, marks, reason):
    store.rows, store.tombstones = copy.deepcopy(rows), copy.deepcopy(marks)
    before = _checks('unclear', reason)

    assert _not_stored(client.post(PATH, json=_both()))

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


class Limits:
    """How much of each hourly limit is used up. ``hour`` names the bucket a slot was taken from."""

    def __init__(self):
        self.used, self.hour = Counter(), 1

    def check(self, _key, policy, limit, _window):
        self.used[policy] += 1
        return self.used[policy] <= limit, 0, 60

    def reserve(self, _key, policy, limit, _window):
        allowed = self.used[policy] < limit
        self.used[policy] += allowed
        return allowed, 60, self.hour if allowed else None

    def release(self, _key, policy, *, expires_at_ms):
        self.used[policy] -= expires_at_ms == self.hour


@pytest.fixture
def limits(monkeypatch):
    limits = Limits()
    monkeypatch.setattr(redis_db, 'reserve_rate_limit_slot', limits.reserve)
    monkeypatch.setattr(from_segments_uploader, 'check_rate_limit', limits.check)
    monkeypatch.setattr(from_segments_uploader, 'release_rate_limit', limits.release)
    monkeypatch.setattr(from_segments_uploader, 'get_effective_limit', lambda _policy: (REFUSED_AN_HOUR, 3600))
    return limits


REFUSED_AN_HOUR = 40
UPLOADS, REFUSED = 'conversations:from-segments', 'conversations:from-segments-refused'


@pytest.mark.parametrize('kept', [0, 1], ids=['nothing_stored', 'a_part_stored'])
def test_texts_that_stay_with_their_client_never_keep_a_new_recording_waiting(store, client, limits, kept):
    store.rows['session-1'] = CUT if kept else _recording(**CORRECTED)
    if kept:
        assert client.post(PATH, json=_both()).status_code == 503
        store.finish()
    for _ in range(REFUSED_AN_HOUR):
        assert _not_stored(client.post(PATH, json=_both()))
    assert limits.used[UPLOADS] == kept

    assert client.post(PATH, json=_body(client_session_id='new')).status_code == 503
    assert len(store.jobs) == 1 + kept
    assert limits.used[UPLOADS] == 1 + kept

    # Past their own limit they use up uploads again, so nobody can ask without an end.
    answers = [client.post(PATH, json=_both()).status_code for _ in range(30 - kept)]
    assert answers == [422] * (29 - kept) + [429]


def test_every_other_answer_uses_up_an_upload(store, client, limits):
    store.tombstones['gone'] = {'deleted_at': datetime.now(timezone.utc)}
    assert client.post(PATH, json=_body(client_session_id='gone')).json()['status'] == 'deleted'
    assert client.post(PATH, json=_body()).status_code == 503
    assert limits.used == {UPLOADS: 2}


@pytest.mark.parametrize('inline', [True, False], ids=['inline', 'durable'])
def test_a_text_stored_in_part_uses_up_an_upload(store, client, request, limits, inline):
    """Its notes are written, so asking for them without an end would not be free."""
    if inline:
        request.getfixturevalue('byok')
        developer.process_conversation.side_effect = lambda _uid, _language, conversation, **_kwargs: conversation
    store.rows['session-1'] = CUT
    store.after_admit = lambda _conversation_id: store.finish()

    assert _not_stored(client.post(PATH, json=_both()))
    assert limits.used == {UPLOADS: 1}


def test_an_upload_is_given_back_only_to_the_hour_it_came_from(store, client, limits):
    store.rows['session-1'] = _recording(**CORRECTED)

    def next_hour():
        limits.hour, limits.used[UPLOADS] = 2, 1  # with another upload in it already

    store.on_read = next_hour
    assert _not_stored(client.post(PATH, json=_both()))
    assert limits.used[UPLOADS] == 1


def test_the_real_script_gives_back_to_the_same_hour_only():
    """Redis can read its clock twice in one script, so the expiry of one hour may differ by milliseconds."""
    redis = fakeredis.FakeRedis()

    def reserve():
        return redis_db._RATE_LIMIT_RESERVE_LUA(keys=['hour'], args=[3600, 30, 1], client=redis)[3]

    def left_after_release(expires_at_ms):
        redis_db._RATE_LIMIT_RELEASE_LUA(keys=['hour'], args=[expires_at_ms], client=redis)
        return int(redis.get('hour'))

    reserve()
    for off in (-3, 0, 3):
        assert left_after_release(reserve() + off) == 1
    assert left_after_release(reserve() - 3600_000) == 2
    assert left_after_release(reserve() + 60_000) == 3


def test_a_refusal_stays_one_when_its_upload_cannot_be_given_back(store, client, limits, monkeypatch):
    store.rows['session-1'] = _recording(**CORRECTED)
    monkeypatch.setattr(from_segments_uploader, 'release_rate_limit', MagicMock(side_effect=RedisError('down')))
    assert _not_stored(client.post(PATH, json=_both()))


@pytest.mark.parametrize('recording_id', ['a/b', '..', '__x__', 'x' * 1501])
def test_an_id_that_names_no_recording_is_refused(store, client, monkeypatch, recording_id):
    monkeypatch.setattr(conversation_tombstones, 'is_deleted', MagicMock(side_effect=AssertionError('looked up')))

    assert client.post(PATH, json=_body(client_session_id=recording_id)).status_code == 422


@pytest.mark.parametrize('identity', ['upload', 'recording'])
def test_only_the_owners_delete_is_answered_deleted(store, client, identity):
    """A Mac erases its copy on ``deleted``. A merge leaves a marker too, and its words live on."""
    client.post(PATH, json=_body())
    [upload] = store.rows
    row, key = store.rows.pop(upload), upload if identity == 'upload' else 'session-1'

    # A damaged marker proves no merge.
    for mark in ({}, {'kept_by_merge': 'false'}, {'sync_merged_into': True}):
        store.tombstones = {key: mark}
        assert client.post(PATH, json=_body()).json()['status'] == 'deleted'

    for mark in ({'kept_by_merge': True}, {'sync_merged_into': 'whole'}):
        store.rows, store.tombstones, store.jobs = {'whole': _whole()}, {key: mark}, []
        answer = client.post(PATH, json=_body())
        if identity == 'upload':  # it was saved, and then became a part of another conversation
            assert (answer.json()['status'], answer.json()['discarded']) == ('completed', False)
            assert store.jobs == []
            mark['from_segments_held_back'] = True
            assert _not_stored(client.post(PATH, json=_body()))
        elif 'kept_by_merge' in mark:  # nothing says where its words are
            assert _not_stored(answer)
        else:
            assert answer.status_code == 503 and store.jobs == [upload]
    assert row['id'] == upload


def test_the_marker_of_an_upload_says_that_passages_were_held_back():
    external = {'from_segments_client_session_id': 'session-1'}
    assert 'from_segments_held_back' not in conversation_tombstones._tombstone_payload('c1', {}, None)
    for kept_by_merge in (True, False):
        row = {'external_data': {**external, 'from_segments_held_back': True}}
        payload = conversation_tombstones._tombstone_payload('c1', row, None, kept_by_merge=kept_by_merge)
        assert payload['from_segments_held_back'] is True


@pytest.mark.parametrize('inline', [True, False], ids=['inline', 'durable'])
def test_a_part_deleted_after_its_passages_were_chosen_is_not_stored(store, client, request, inline):
    if inline:
        request.getfixturevalue('byok')
        developer.process_conversation.side_effect = lambda _uid, _language, conversation, **_kwargs: conversation
    store.rows['session-1'] = _recording()
    store.before_create = lambda: store.rows.update({'session-1': copy.deepcopy(CUT)})

    answer = client.post(PATH, json=_both())
    assert answer.status_code == 503 and answer.headers['Retry-After']
    assert store.rows == {'session-1': CUT}

    client.post(PATH, json=_both())
    [upload] = _uploads(store)
    assert _words(upload) == ['ending']


def _stored_without_a_job(store, client):
    store.unavailable = developer.lifecycle_service.FinalizationDispatchUnavailable('contended')
    assert client.post(PATH, json=_both()).status_code == 503
    store.unavailable = None
    [upload] = _uploads(store)
    return upload


def _finished(store, client, body=None):
    """The answer once the job has written the notes."""
    store.finish()
    return client.post(PATH, json=body or _both())


@pytest.mark.parametrize('hold', list(HOLD_ERRORS))
@pytest.mark.parametrize(
    ('recording', 'left'),
    [
        (None, ['opening', 'ending']),
        (_recording(), ['opening', 'ending']),
        (CUT, ['ending']),
        (_recording(deleted=True), []),
    ],
    ids=['no_recording', 'lost_nothing', 'lost_a_part', 'lost_all'],
)
def test_a_text_whose_job_never_started_loses_the_words_removed_since(store, client, hold, recording, left):
    before = _stored_without_a_job(store, client)
    store.hold = hold
    store.rows.update({'session-1': copy.deepcopy(recording)} if recording else {})

    answers = [client.post(PATH, json=_both()) for _ in range(3)]

    [row] = _uploads(store)
    outdated = len(left) < 2
    if outdated and hold != 'none':
        # Nothing may be erased now. The text stays out of the list.
        assert all(_not_stored(answer) if hold == 'active' else answer.status_code == 503 for answer in answers)
        assert (row, store.jobs) == (before, [])
        return
    assert (_words(row), len(store.jobs)) == (left, bool(left))
    assert row['external_data'].get('from_segments_held_back', False) is outdated
    assert ('capture_evidence' in row['external_data']) is not outdated
    if not left:
        assert all(map(_not_stored, answers))
        return
    assert [answer.status_code for answer in answers] == [503] * 3
    answer = _finished(store, client)
    assert _not_stored(answer) if outdated else answer.json()['status'] == 'completed'
    assert _words(_uploads(store)[0]) == left


@pytest.mark.parametrize('recording', [CUT, _recording(deleted=True), _recording(claims='x')])
@pytest.mark.parametrize(
    'change',
    [
        {'user_title': 'Mine'},
        {'user_overview': 'My note'},
        {'has_user_transcript_corrections': True},
        {'user_corrections': [{'from': 'a', 'to': 'b'}]},
        {'manual_speaker_assignments': {'one': {}}},
        {'folder_user_set': True},
        {'starred': True},
        {'visibility': 'shared'},
        {'user_action_items_revision': 'r'},
        {'user_events_revision': 'r'},
        {'calendar_event': {'event_id': 'x', 'title': 'Mine', 'start_time': AT, 'end_time': AT}},
        {'sync_merged_from': ['other']},
        {'deleted_spans': OPENING},
        {'has_transcript_corrections': True, 'transcript_correction_overlay': 'damaged'},
        {'processing_admitted_at': AT},
        {'finalization_job_id': 'job'},
    ],
    ids=lambda change: next(iter(change)),
)
def test_a_conversation_a_person_did_something_to_stays_whole(store, client, change, recording):
    """The phone shows it before its job starts, and once that started it is in the list."""
    before = _stored_without_a_job(store, client)
    store.rows[before['id']].update(change)
    store.rows['session-1'] = copy.deepcopy(recording)

    assert client.post(PATH, json=_both()).status_code == 503
    assert store.jobs == [before['id']]
    assert _finished(store, client).json()['status'] == 'completed'
    row = store.rows[before['id']]
    assert _words(row) == ['opening', 'ending']
    assert {key: row[key] for key in change} == change or 'finalization_job_id' in change


@pytest.mark.parametrize('finished', [False, True], ids=['before_its_job', 'finished'])
def test_a_part_its_owner_cut_out_of_this_very_conversation_stays_cut(store, client, finished):
    upload = _stored_without_a_job(store, client)
    if finished:
        client.post(PATH, json=_both())
        store.finish()
    row = store.rows[upload['id']]
    row['deleted_spans'] = copy.deepcopy(OPENING)
    cut = copy.deepcopy(row)

    client.post(PATH, json=_both())
    answer = _finished(store, client)

    assert answer.json() == {**answer.json(), 'id': upload['id'], 'status': 'completed'}
    assert list(store.rows) == [upload['id']]
    assert (row['deleted_spans'], _words(row)) == (OPENING, ['opening', 'ending'])
    assert not finished or row == cut


@pytest.mark.parametrize(
    'write',
    [
        {'data_protection_level': 'enhanced'},
        {'folder_id': 'chosen-by-omi'},
        {'home_source_version': 7},
        {'has_transcript_corrections': True, 'transcript_correction_overlay': {'source': [{'source': 'dream'}]}},
        {'user_corrections': []},
        {'something_new': 1},
    ],
    ids=['encryption_changed', 'filed_by_omi', 'reindexed', 'respelled_by_omi', 'no_corrections', 'unknown'],
)
@pytest.mark.parametrize('during_the_retry', [False, True])
def test_a_write_of_our_own_never_keeps_words_that_a_person_deleted(
    store, client, monkeypatch, write, during_the_retry
):
    """No person did anything to this conversation, so what they deleted elsewhere leaves it. The write stays."""
    monkeypatch.setattr('database.review_store.require_doc', lambda _uid, overlay: overlay)
    before = _stored_without_a_job(store, client)
    store.rows['session-1'] = copy.deepcopy(CUT)

    def write_it():
        # Every write makes a new version, also one that changes nothing.
        store.rows[before['id']].update(copy.deepcopy(write), version=2)
        store.before_trim = lambda: None

    if during_the_retry:
        store.before_trim = write_it
        assert client.post(PATH, json=_both()).status_code == 503
        assert (_words(store.rows[before['id']]), store.jobs) == (['opening', 'ending'], [])
    else:
        write_it()

    assert client.post(PATH, json=_both()).status_code == 503
    assert _not_stored(_finished(store, client))
    row = store.rows[before['id']]
    assert (_words(row), len(store.jobs)) == (['ending'], 1)
    assert {key: row[key] for key in write} == write


def test_a_mark_that_cannot_be_read_keeps_the_conversation_whole_and_is_counted(store, client):
    before = _stored_without_a_job(store, client)
    store.rows[before['id']].update({'has_transcript_corrections': True, 'transcript_correction_overlay': 'damaged'})
    store.rows['session-1'] = copy.deepcopy(CUT)
    other_counts = lambda: [_checks('refused'), _checks('partial'), _checks('unclear', 'marks')]
    others, counted = other_counts(), _checks('left_alone', 'marks')

    client.post(PATH, json=_both())

    assert (_checks('left_alone', 'marks'), other_counts()) == (counted + 1, others)
    assert _finished(store, client).json()['status'] == 'completed'
    assert _words(store.rows[before['id']]) == ['opening', 'ending']


@pytest.mark.parametrize(
    ('error', 'counted'),
    [
        (ValueError('damaged'), 1),
        (zlib.error('damaged'), 1),
        (MultipartTranscriptUnreadable('a part is gone'), 1),
        (ServiceUnavailable('later'), 0),
        (TranscriptPointerFetchError('later'), 0),
        (HTTPException(status_code=404), 0),
    ],
    ids=['value', 'packed', 'part', 'database', 'object', 'answer'],
)
def test_a_stored_text_that_nobody_can_open_is_counted(store, client, monkeypatch, error, counted):
    _stored_without_a_job(store, client)
    before = _checks('left_alone', 'unreadable')
    monkeypatch.setattr(developer.conversations_db, 'get_conversation', MagicMock(side_effect=error))

    with suppress(type(error)):
        client.post(PATH, json=_both())

    assert (_checks('left_alone', 'unreadable') - before, store.jobs) == (counted, [])


@pytest.mark.parametrize('touch', [{'user_title': 'Mine'}, {'processing_admitted_at': AT}], ids=['edited', 'started'])
def test_words_that_a_conversation_kept_go_when_its_owner_deletes_it(store, client, touch):
    """It kept words that they deleted in another conversation. Deleting this one takes them along for good."""
    before = _stored_without_a_job(store, client)
    store.rows[before['id']].update(touch)
    store.rows['session-1'] = copy.deepcopy(CUT)
    client.post(PATH, json=_both())
    assert _finished(store, client).json()['status'] == 'completed'
    assert _words(store.rows.pop(before['id'])) == ['opening', 'ending']
    store.tombstones[before['id']] = {}

    assert [client.post(PATH, json=_both()).json()['status'] for _ in range(2)] == ['deleted', 'deleted']
    assert _uploads(store) == []


@pytest.mark.parametrize(
    'change',
    [{'user_title': 'Mine'}, {'status': ConversationStatus.processing, 'finalization_job_id': 'job'}],
    ids=['edited', 'started'],
)
def test_a_change_during_the_retry_wins(store, client, change):
    before = _stored_without_a_job(store, client)
    store.rows['session-1'] = copy.deepcopy(CUT)
    store.before_trim = lambda: store.rows[before['id']].update(change)

    answer = client.post(PATH, json=_both())

    assert answer.status_code == 503 and answer.headers['Retry-After']
    assert store.rows[before['id']] == {**before, **change} and store.jobs == []
    client.post(PATH, json=_both())
    assert _words(store.rows[before['id']]) == ['opening', 'ending']


def test_words_removed_during_the_retry_are_taken_out_by_the_next(store, client):
    before = _stored_without_a_job(store, client)
    store.rows['session-1'] = copy.deepcopy(CUT)
    store.before_trim = lambda: store.rows.update({'session-1': _recording(deleted=True)})

    assert client.post(PATH, json=_both()).status_code == 503
    assert (store.rows[before['id']], store.jobs) == (before, [])
    assert _not_stored(client.post(PATH, json=_both()))
    assert (_words(store.rows[before['id']]), store.jobs) == ([], [])


def test_a_conversation_deleted_during_the_retry_asks_for_another(store, client):
    before = _stored_without_a_job(store, client)
    store.rows['session-1'] = copy.deepcopy(CUT)
    reads = iter([lambda: None, lambda: store.rows.pop(before['id'])])
    store.on_read = lambda: next(reads)()

    answer = client.post(PATH, json=_both())

    assert answer.status_code == 503 and answer.headers['Retry-After']
    assert (list(store.rows), store.jobs) == (['session-1'], [])


@pytest.mark.parametrize(('recording', 'left'), [(_recording(), ['opening', 'ending']), (CUT, ['ending'])])
def test_notes_written_in_the_request_get_only_the_words_that_are_left(
    store, client, request, monkeypatch, recording, left
):
    """Such a request writes the whole conversation back, so a removed word in it would return."""
    before = _stored_without_a_job(store, client)
    store.rows['session-1'] = copy.deepcopy(recording)
    request.getfixturevalue('byok')
    monkeypatch.setattr(developer.lifecycle_service, 'admit_processing', lambda *_args, **_kwargs: True)
    written = []
    monkeypatch.setattr(
        conversations_db,
        'persist_processing_result_with_lifecycle',
        lambda _uid, data, **_kwargs: written.append(copy.deepcopy(data)) or True,
    )
    developer.process_conversation.side_effect = lambda _uid, _language, conversation, **_kwargs: conversation

    answer = client.post(PATH, json=_both())

    [conversation] = written
    assert (conversation['id'], _words(conversation)) == (before['id'], left)
    assert _not_stored(answer) if recording == CUT else answer.status_code == 200


@pytest.mark.parametrize('admitted', [True, False], ids=['started', 'only_claimed'])
def test_a_conversation_whose_notes_were_cut_short_is_its_owners(store, client, monkeypatch, admitted):
    """It was in the list from the start, also when the request that wrote its notes died before any other write."""
    before = _stored_without_a_job(store, client)
    long_ago = datetime.now(timezone.utc) - timedelta(hours=1)
    store.rows[before['id']].update(status='processing', **({'processing_admitted_at': long_ago} if admitted else {}))
    store.rows[before['id']]['external_data']['from_segments_claimed_at'] = long_ago
    store.rows['session-1'] = copy.deepcopy(CUT)
    monkeypatch.setattr(
        developer.lifecycle_service,
        'rollback_processing_admission',
        lambda _uid, conversation_id: store.rows[conversation_id].update(status='in_progress'),
    )

    client.post(PATH, json=_both())
    assert _finished(store, client).json()['status'] == 'completed'
    assert _words(store.rows[before['id']]) == ['opening', 'ending']


def test_a_text_that_could_not_be_changed_asks_for_a_retry(store, client, monkeypatch):
    before = _stored_without_a_job(store, client)
    store.rows['session-1'] = copy.deepcopy(CUT)
    monkeypatch.setattr(conversations_db, 'update_conversation_segments', lambda *_, **__: False)

    assert client.post(PATH, json=_both()).status_code == 503
    assert (store.rows[before['id']], store.jobs) == (before, [])


@pytest.mark.parametrize(
    'passages',
    [
        [_passage('opening', 0, 5)],
        [_passage('ending', 70, 75)],
        [_passage('Opening!', 1, 6), _passage('the ending', 69, 76)],
    ],
    ids=['only_the_removed', 'only_the_untouched', 'heard_differently'],
)
@pytest.mark.parametrize(('recording', 'left'), [(_recording(), ['opening', 'ending']), (CUT, ['ending'])])
def test_what_a_retry_brings_never_replaces_the_stored_text(store, client, passages, recording, left):
    """The stored text is only compared with what was removed. Its last untouched words can't be lost to a retry."""
    _stored_without_a_job(store, client)
    store.rows['session-1'] = copy.deepcopy(recording)
    body = _both(transcript_segments=passages)

    assert client.post(PATH, json=body).status_code == 503
    answer = _finished(store, client, body)

    assert answer.status_code == (422 if recording == CUT else 200)
    [row] = _uploads(store)
    assert (_words(row), len(store.jobs)) == (left, 1)


def test_words_removed_twice_before_the_job_starts_are_both_taken_out(store, client):
    before = _stored_without_a_job(store, client)
    store.unavailable = developer.lifecycle_service.FinalizationDispatchUnavailable('contended')
    store.rows['session-1'] = copy.deepcopy(CUT)
    assert client.post(PATH, json=_both()).status_code == 503
    assert _words(store.rows[before['id']]) == ['ending']

    store.rows['session-1']['deleted_spans'].append(_claim('later', 60, 120))
    assert _not_stored(client.post(PATH, json=_both()))
    assert (_words(store.rows[before['id']]), store.jobs) == ([], [])


@pytest.mark.parametrize(
    ('mark', 'status'),
    [
        ({'deletion_origin': 'device_gesture'}, 200),
        ({'sync_merged_into': 'whole'}, 409),
        ({'kept_by_merge': True, 'sync_merged_into': 'whole'}, 409),
        ({'sync_merged_into': 'whole', 'from_segments_held_back': True}, 422),
    ],
)
def test_a_retired_chunk_upload_is_told_deleted_only_after_the_owners_delete(store, client, mark, status):
    client.post(PATH, json=_both())
    [upload] = _uploads(store)
    store.tombstones[upload['id']] = mark
    finished = (AT + timedelta(seconds=120)).isoformat()

    answer = client.post(PATH, json=_both(chunk_index=0, chunk_count=2, finished_at=finished))

    assert answer.status_code == status
    assert status != 200 or answer.json()['status'] == 'deleted'


@pytest.mark.parametrize('inline', [True, False], ids=['inline', 'durable'])
@pytest.mark.parametrize(
    'later', [CUT, _recording(**CORRECTED), _recording(claims='x')], ids=['cut', 'edit', 'damaged']
)
def test_a_later_change_elsewhere_never_touches_a_conversation_in_the_list(store, client, request, inline, later):
    """It is in the list while its notes are written. Then deleting one card must not take the other with it."""

    def change(_uid, _language, conversation, **_kwargs):
        store.rows['session-1'] = copy.deepcopy(later)
        return conversation

    if inline:
        request.getfixturevalue('byok')
        developer.process_conversation.side_effect = change
    store.rows['session-1'] = _recording()
    store.after_admit = lambda _conversation_id: (change(None, None, None), store.finish())

    answers = [client.post(PATH, json=_both())]
    [upload] = _uploads(store)
    store.rows[upload['id']]['status'] = ConversationStatus.completed
    answers.append(client.post(PATH, json=_both()))

    assert [answer.json()['status'] for answer in answers] == ['processing' if inline else 'completed', 'completed']
    assert _words(store.rows[upload['id']]) == ['opening', 'ending']


@pytest.mark.asyncio
@pytest.mark.parametrize('mark', [{'kept_by_merge': True}, {'sync_merged_into': 'whole'}, None])
async def test_the_job_leaves_an_upload_whose_recording_only_lost_a_part(store, mark):
    row = {'id': 'c1', 'status': 'processing', 'external_data': {'from_segments_client_session_id': 'session-1'}}
    store.rows = {'c1': row, 'session-1': copy.deepcopy(CUT)}
    store.tombstones = {'session-1': mark} if mark else {}

    assert await finalizer._upload_was_deleted('uid1', 'c1', row) is False
    assert store.rows['c1'] == row


@pytest.mark.parametrize(('hidden', 'status'), [({}, None), ({'sync_merged_into': 'other'}, 'completed')])
def test_a_row_hidden_while_the_request_waits_is_not_called_deleted(store, client, hidden, status):
    """Without its owner's marker nobody knows of a delete, and a Mac would erase its copy."""
    store.after_admit = lambda conversation_id: store.rows[conversation_id].update(
        status='completed', deleted=True, **hidden
    )

    answer = client.post(PATH, json=_body())

    assert answer.json()['status'] == status if status else answer.status_code == 503


def test_notes_that_could_not_be_saved_are_never_answered_completed(store, client, byok, monkeypatch):
    developer.process_conversation.side_effect = lambda _uid, _language, conversation, **_kwargs: conversation
    monkeypatch.setattr(conversations_db, 'persist_processing_result_with_lifecycle', lambda *_, **__: False)

    assert client.post(PATH, json=_body()).status_code == 503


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


def test_a_text_stored_in_part_is_answered_deleted_once_its_owner_deletes_it(store, client, byok):
    store.rows['session-1'] = CUT

    def delete(_uid, _language, conversation, **_kwargs):
        store.tombstones[conversation.id] = {}
        return conversation

    developer.process_conversation.side_effect = delete

    assert client.post(PATH, json=_both()).json()['status'] == 'deleted'
    assert list(store.rows) == ['session-1']


def test_delete_during_notes_answers_deleted_instead_of_asking_for_a_retry(store, client):
    store.after_admit = lambda _conversation_id: store.tombstones.update({'session-1': {}})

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


@pytest.mark.parametrize('hold', ['none', 'active'])
def test_an_upload_whose_voices_cannot_go_keeps_its_row_and_the_retry_takes_both(store, monkeypatch, hold):
    store.hold = hold
    store.tombstones['session-1'] = {}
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
    store.tombstones['session-1'] = {}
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
