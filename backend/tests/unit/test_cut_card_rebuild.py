"""A card with a deleted piece keeps its full stored text. Nothing may be made from the deleted lines again."""

import json
import zlib
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import ServiceUnavailable

from database import processing_attention
from routers import conversations as routes, pending_work
from tests.unit.test_recording_reader_visibility import AT, UID, _row, store
from utils.conversations import media_disclosure
from utils.llm.gateway_error_contract import RETRYABLE_CONVERSATION_PROCESSING_ERROR_DETAIL
from utils.other import endpoints as auth

LINES = [
    dict(id='a', start=0, end=2, is_user=True, text='kept before'),
    dict(id='b', start=3, end=5, is_user=True, text='withdrawn words'),
    dict(id='c', start=7, end=9, is_user=True, text='kept after'),
]


def _seconds(value):
    return AT + timedelta(seconds=value)


def _claim(cid, start, end):
    return dict(conversation_id=cid, start=_seconds(start), end=_seconds(end))


def _set_lines(card, lines):
    card['transcript_segments'] = zlib.compress(json.dumps(lines).encode())


@pytest.fixture
def card(store, monkeypatch):
    """One card around a piece the owner deleted; its text is older than the deletion."""
    card = store._rows['visible']
    card.update(v3_recording_ids=['source'], structured=dict(title='full title', overview='full overview'))
    _set_lines(card, LINES)
    store._rows['source'] = _row(
        'source',
        recording=True,
        claims=[_claim('visible', 0, 3), _claim('visible', 6, 10)],
        deleted_spans=[_claim('gone', 3, 6)],
    )
    store.written = {}
    read = store.get_all

    def get_all(references, field_paths=None, **kwargs):
        for doc in read(references, field_paths, **kwargs):
            if doc.exists:
                doc.update_time = store.written.get(doc.reference.id)
            yield doc

    monkeypatch.setattr(store, 'get_all', get_all)
    monkeypatch.setattr(routes, 'live_recap_enabled', lambda uid: False)
    return card


def _undelete(store):
    store._rows['source'].update(claims=[_claim('visible', 0, 10)], deleted_spans=[])


def _unreadable(store, monkeypatch):
    read = store.get_all

    def get_all(references, field_paths=None, **kwargs):
        if any(ref.id == 'source' for ref in references):
            raise ServiceUnavailable('synthetic')
        return read(references, field_paths, **kwargs)

    monkeypatch.setattr(store, 'get_all', get_all)


@pytest.fixture
def run(monkeypatch):
    """What reached the processing pipeline, which calls the model, writes tasks and memories, and notifies apps."""
    seen = []

    def process(uid, language_code, conversation, **kwargs):
        seen.append([line.text for line in conversation.transcript_segments])
        conversation.structured.title = conversation.structured.overview = 'new summary'
        return conversation

    monkeypatch.setattr(routes, 'process_conversation', process)
    monkeypatch.setattr(
        routes, 'schedule_reprocessed_learning', lambda uid, conversation, *args, **kwargs: conversation
    )
    monkeypatch.setattr(processing_attention, 'claim', lambda *args, **kwargs: (dict(operation_id='op'), True))
    monkeypatch.setattr(processing_attention, 'owns_live_claim', lambda *args: True)
    monkeypatch.setattr(
        processing_attention, 'finish', lambda uid, operation, state, *args: operation.update(state=state)
    )
    return seen


@pytest.fixture
def http():
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[auth.get_current_user_uid] = lambda: UID
    app.dependency_overrides[routes._reserve_reprocess_slot] = lambda: 1
    return TestClient(app)


@pytest.mark.parametrize('params', [{}, {'app_id': 'app'}])
@pytest.mark.parametrize('text_rebuilt', [False, True])
def test_reprocess_of_a_cut_card_answers_as_a_read_does_and_makes_nothing(card, run, http, params, text_rebuilt):
    if text_rebuilt:
        _set_lines(card, [LINES[0], LINES[2]])
    answer = http.post('/v1/conversations/visible/reprocess', params=params)
    assert answer.status_code == 200
    assert answer.json() == http.get('/v1/conversations/visible').json()
    assert [line['text'] for line in answer.json()['transcript_segments']] == ['kept before', 'kept after']
    assert answer.json()['structured']['title'] == answer.json()['structured']['overview'] == ''
    assert run == []


@pytest.mark.parametrize(
    'case', ['nothing_deleted', 'legacy_source_lost', 'deleted_elsewhere', 'claimed_late', 'no_speech']
)
def test_reprocess_still_works_where_nothing_of_the_card_was_deleted(store, card, run, http, case):
    _undelete(store)
    if case == 'legacy_source_lost':
        del store._rows['source']
    elif case == 'deleted_elsewhere':
        store._rows['source']['deleted_spans'] = [_claim('gone', 20, 30)]
    elif case == 'claimed_late':
        store._rows['source']['claims'] = [_claim('visible', 0.5, 10)]
    elif case == 'no_speech':
        _set_lines(card, [])
    answer = http.post('/v1/conversations/visible/reprocess')
    assert answer.status_code == 200
    assert answer.json()['structured']['overview'] == 'new summary'
    assert run == [[] if case == 'no_speech' else [line['text'] for line in LINES]]


def test_reprocess_asks_for_a_retry_when_the_deletion_state_is_unreadable(store, card, run, http, monkeypatch):
    _unreadable(store, monkeypatch)
    released = Mock()
    monkeypatch.setattr(routes.redis_db, 'release_rate_limit', released)
    answer = http.post('/v1/conversations/visible/reprocess')
    assert answer.status_code == 503 and answer.headers['Retry-After'] == '2'
    assert answer.json() == {'detail': RETRYABLE_CONVERSATION_PROCESSING_ERROR_DETAIL}
    assert run == []
    released.assert_called_once()


@pytest.mark.parametrize('case', ['withdrawn', 'text_rebuilt', 'claimed_late', 'unreadable'])
def test_attention_and_automatic_retries_never_read_deleted_lines(store, card, run, monkeypatch, case):
    card['structured'] = dict(title='', overview='')
    if case == 'text_rebuilt':
        _set_lines(card, [LINES[0], LINES[2]])
    elif case == 'claimed_late':
        store._rows['source'].update(claims=[_claim('visible', 0.5, 10)], deleted_spans=[])
    elif case == 'unreadable':
        _unreadable(store, monkeypatch)
    monkeypatch.setattr(processing_attention, 'generation', lambda row: 'g')
    operation = dict(conversation_id='visible', generation='g')
    if case == 'unreadable':
        with pytest.raises(routes.HTTPException) as error:
            pending_work.run_claimed_retry(UID, 'item', operation, Mock())
        assert error.value.status_code == 503
    else:
        pending_work.run_claimed_retry(UID, 'item', operation, Mock())
    everything = [line['text'] for line in LINES]
    ran = dict(text_rebuilt=[['kept before', 'kept after']], claimed_late=[everything]).get(case, [])
    assert run == ran
    assert operation['state'] == ('succeeded' if ran else 'failed')


def test_app_prompt_test_reads_only_the_remaining_lines(card, http, monkeypatch):
    seen = []
    monkeypatch.setattr(routes, 'require_generated_compute', lambda *args: None)
    monkeypatch.setattr(
        routes, 'generate_summary_with_prompt', lambda text, prompt, language_code: seen.append(text) or 'summary'
    )
    answer = http.post('/v1/conversations/visible/test-prompt', json=dict(prompt='Summarize'))
    assert answer.json() == {'summary': 'summary'}
    assert seen == ['kept before\nkept after']


def test_a_reduced_card_has_the_latest_revision_behind_it(store, card):
    read = lambda **own: media_disclosure.project_card(UID, 'visible', {**row, **own}, owner=True)
    row = dict(card, transcript_segments=LINES)
    assert 'updated_at' not in read()
    # Deleting a piece writes the recording. The card row keeps its own, older revision.
    store.written['source'] = _seconds(60)
    assert read(updated_at=_seconds(50))['updated_at'] == _seconds(60)
    assert read(updated_at=_seconds(50))['updated_at'] == _seconds(60)
    assert read(updated_at=_seconds(70))['updated_at'] == _seconds(70)
    assert 'updated_at' not in read()
    # The marker comes first, while the recording still names the deleted card.
    store._rows['source']['claims'].append(_claim('next', 0, 1))
    store._rows['source']['claims'].append(_claim('live', 8, 9))
    store.tombstones.add('next')
    store.written['next'] = _seconds(80)
    assert read(updated_at=_seconds(50))['updated_at'] == _seconds(80)
    # The same for a live card that its recording claims from a moment after its start.
    store._rows['source'].update(claims=[_claim('visible', 0.5, 10)], deleted_spans=[])
    late = read(updated_at=_seconds(50))
    assert late['updated_at'] == _seconds(60) and not late.cut
    # A legacy card without a usable source keeps its own.
    del store._rows['source']
    assert read(updated_at=_seconds(50))['updated_at'] == _seconds(50)


def test_a_merged_recording_gives_the_revision_of_the_one_that_absorbed_it(store, card):
    target = store._rows.pop('source')
    store._rows['target'] = dict(target, id='target', sync_merged_from=['source'])
    store._rows['source'] = _row('source', recording=True, deleted=True, sync_merged_into='target')
    store.written.update(source=_seconds(90), target=_seconds(60))
    row = dict(card, transcript_segments=LINES, updated_at=_seconds(50))
    assert media_disclosure.project_card(UID, 'visible', row, owner=True)['updated_at'] == _seconds(60)


def test_an_untouched_card_keeps_its_own_revision(store, card):
    _undelete(store)
    store.written['source'] = _seconds(60)
    row = dict(card, transcript_segments=LINES, updated_at=_seconds(50))
    assert media_disclosure.project_card(UID, 'visible', row, owner=True) is row
