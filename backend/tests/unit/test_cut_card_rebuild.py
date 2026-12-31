"""Reprocess and every retry make nothing from the lines of a piece the owner deleted."""

import json
import zlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from firebase_admin.exceptions import UnavailableError as FirebaseUnavailable
from google.api_core.exceptions import ServiceUnavailable

from database import processing_attention, summary_auto_retry as queue, sync_capture_clock
from routers import conversations as routes, pending_work
from tests.unit.test_recording_reader_visibility import AT, UID, _row, store
from utils.conversations import media_disclosure, summary_auto_retry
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
    """One card around a piece the owner deleted."""
    card = store._rows['visible']
    card.update(v3_recording_ids=['source'], structured=dict(title='full title', overview='full overview'))
    _set_lines(card, LINES)
    store._rows['source'] = _row(
        'source',
        recording=True,
        claims=[_claim('visible', 0, 3), _claim('visible', 6, 10)],
        deleted_spans=[_claim('gone', 3, 6)],
    )
    store.written, store.unreadable = {}, False
    read = store.get_all

    def get_all(references, field_paths=None, **kwargs):
        if store.unreadable and any(ref.id == 'source' for ref in references):
            raise ServiceUnavailable('synthetic')
        for doc in read(references, field_paths, **kwargs):
            if doc.exists:
                doc.update_time = store.written.get(doc.reference.id)
            yield doc

    monkeypatch.setattr(store, 'get_all', get_all)
    monkeypatch.setattr(routes, 'live_recap_enabled', lambda uid: False)
    return card


def _delete(store):
    store._rows['source'].update(
        claims=[_claim('visible', 0, 3), _claim('visible', 6, 10)], deleted_spans=[_claim('gone', 3, 6)]
    )


def _undelete(store):
    store._rows['source'].update(claims=[_claim('visible', 0, 10)], deleted_spans=[])


@pytest.fixture
def run(monkeypatch):
    """The processing pipeline, which calls the model, then saves, writes tasks and memories, and notifies apps.

    ``read`` is what it was given, ``saved`` what came through, and ``during`` runs while the model works.
    """
    seen = SimpleNamespace(read=[], saved=[], during=lambda: None)

    def process(uid, language_code, conversation, before_persist=None, **kwargs):
        lines = [line.text for line in conversation.transcript_segments]
        seen.read.append(lines)
        seen.during()
        before_persist(conversation)
        seen.saved.append(lines)
        conversation.structured.title = conversation.structured.overview = 'new summary'
        return conversation

    monkeypatch.setattr(routes, 'process_conversation', process)
    monkeypatch.setattr(
        routes, 'schedule_reprocessed_learning', lambda uid, conversation, *args, **kwargs: conversation
    )
    monkeypatch.setattr(processing_attention, 'claim', lambda *args, **kwargs: (dict(operation_id='op'), True))
    monkeypatch.setattr(processing_attention, 'owns_live_claim', lambda *args: True)
    monkeypatch.setattr(processing_attention, 'generation', lambda row: 'g')
    monkeypatch.setattr(
        processing_attention, 'finish', lambda uid, operation, state, *args: operation.update(state=state)
    )
    return seen


@pytest.fixture
def released(monkeypatch):
    """The rate-limit slots given back."""
    released = Mock()
    monkeypatch.setattr(routes.redis_db, 'release_rate_limit', released)
    return released


@pytest.fixture
def http(released):
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[auth.get_current_user_uid] = lambda: UID
    app.dependency_overrides[routes._reserve_reprocess_slot] = lambda: 1
    return TestClient(app)


@pytest.mark.parametrize('params', [{}, {'app_id': 'app'}])
@pytest.mark.parametrize('text_rebuilt', [False, True])
def test_reprocess_of_a_cut_card_answers_as_a_read_does_and_makes_nothing(
    card, run, http, released, params, text_rebuilt
):
    if text_rebuilt:
        _set_lines(card, [LINES[0], LINES[2]])
    answer = http.post('/v1/conversations/visible/reprocess', params=params)
    assert answer.status_code == 200
    assert answer.json() == http.get('/v1/conversations/visible').json()
    assert [line['text'] for line in answer.json()['transcript_segments']] == ['kept before', 'kept after']
    assert answer.json()['structured']['title'] == answer.json()['structured']['overview'] == ''
    assert run.read == []
    released.assert_called_once()


def test_a_line_that_runs_out_of_the_card_into_a_deleted_piece_counts(store, card, run, http):
    _set_lines(card, [LINES[0], dict(LINES[2], start=9, end=12)])
    store._rows['source'].update(claims=[_claim('visible', 0, 10)], deleted_spans=[_claim('gone', 10, 20)])
    answer = http.post('/v1/conversations/visible/reprocess')
    assert answer.status_code == 200
    assert answer.json() == http.get('/v1/conversations/visible').json()
    assert [line['text'] for line in answer.json()['transcript_segments']] == ['kept before']
    operation = dict(conversation_id='visible', generation='g')
    card['structured'] = dict(title='', overview='')
    pending_work.run_claimed_retry(UID, 'item', operation, Mock())
    assert operation['state'] == 'failed' and run.read == []


@pytest.mark.parametrize('fails', [False, True])
def test_reprocess_restores_a_discarded_cut_card_without_the_model(card, run, http, released, monkeypatch, fails):
    card['discarded'] = True

    def restore(uid, cid):
        if fails:
            raise routes.lifecycle_service.RestoredRecordingRegistrationUnavailable('synthetic')
        card['discarded'] = False
        return True

    monkeypatch.setattr(routes.lifecycle_service, 'restore_discarded', restore)
    answer = http.post('/v1/conversations/visible/reprocess')
    if fails:
        assert answer.status_code == 503 and answer.json()['detail']['code'] == 'recording_restore_retry_required'
    else:
        assert answer.status_code == 200 and answer.json()['discarded'] is False
        assert answer.json() == http.get('/v1/conversations/visible').json()
    assert run.read == []
    released.assert_called_once()


@pytest.mark.parametrize('case', ['nothing_deleted', 'legacy_source_lost', 'deleted_elsewhere', 'claimed_late'])
def test_reprocess_still_works_where_nothing_of_the_card_was_deleted(store, card, run, http, released, case):
    _undelete(store)
    if case == 'legacy_source_lost':
        del store._rows['source']
    elif case == 'deleted_elsewhere':
        store._rows['source']['deleted_spans'] = [_claim('gone', 20, 30)]
    elif case == 'claimed_late':
        store._rows['source']['claims'] = [_claim('visible', 0.5, 10)]
    answer = http.post('/v1/conversations/visible/reprocess')
    assert answer.status_code == 200
    assert answer.json()['structured']['overview'] == 'new summary'
    assert run.saved == [[line['text'] for line in LINES]]
    released.assert_not_called()


@pytest.mark.parametrize('case', ['all_deleted', 'no_line_left', 'locked_source', 'no_length', 'malformed_ids'])
def test_a_card_that_shows_nothing_is_not_found_by_reprocess_either(store, card, run, http, released, case):
    _undelete(store)
    if case == 'all_deleted':
        store._rows['source'].update(claims=[], deleted_spans=[_claim('gone', 0, 10)])
    elif case == 'no_line_left':
        _delete(store)
        _set_lines(card, [])
    elif case == 'locked_source':
        store._rows['source']['is_locked'] = True
    elif case == 'no_length':
        card['finished_at'] = card['started_at']
    else:
        card['v3_recording_ids'] = ['source', '']
    assert http.get('/v1/conversations/visible').status_code == 404
    assert http.post('/v1/conversations/visible/reprocess').status_code == 404
    assert run.read == []
    released.assert_called_once()
    row = dict(card, transcript_segments=[] if case == 'no_line_left' else LINES)
    deleted = case not in ('locked_source', 'no_length')
    assert media_disclosure.read_card(UID, 'visible', row, owner=True).holds_deleted is deleted


@pytest.mark.parametrize('field, gone', [('is_locked', False), ('v3_audio_erased', True)])
def test_a_card_loses_the_part_of_a_recording_that_is_locked_or_gone(store, card, run, http, field, gone):
    card['v3_recording_ids'] = ['source', 'other']
    store._rows['source'].update(deleted_spans=[])
    store._rows['other'] = _row('other', recording=True, **{field: True})
    store._rows['other'].update(started_at=_seconds(3), finished_at=_seconds(6))
    answer = http.post('/v1/conversations/visible/reprocess')
    assert answer.status_code == 200
    assert answer.json() == http.get('/v1/conversations/visible').json()
    assert [line['text'] for line in answer.json()['transcript_segments']] == ['kept before', 'kept after']
    assert run.read == []
    read = media_disclosure.read_card(UID, 'visible', dict(card, transcript_segments=LINES), owner=True)
    assert read.cut and read.holds_deleted is gone


@pytest.mark.parametrize('case', ['source', 'pairing'])
def test_reprocess_asks_for_a_retry_when_the_deletion_state_is_unreadable(
    store, card, run, http, released, monkeypatch, case
):
    if case == 'source':
        store.unreadable = True
    else:
        store._rows['source']['capture_time_trust'] = 'untrusted'
        failed = Mock(side_effect=ServiceUnavailable('synthetic'))
        monkeypatch.setattr(media_disclosure.pairing, 'resolve_pairing_anchor', failed)
    answer = http.post('/v1/conversations/visible/reprocess')
    assert answer.status_code == 503 and answer.headers['Retry-After'] == '2'
    assert answer.json() == {'detail': RETRYABLE_CONVERSATION_PROCESSING_ERROR_DETAIL}
    assert run.read == []
    released.assert_called_once()


@pytest.fixture
def account_date(store, card, monkeypatch):
    """The last line comes from a second recording, which may be used only if the account is older than it."""
    _undelete(store)
    card['v3_recording_ids'] = ['source', 'late']
    store._rows['source'].update(claims=[_claim('visible', 0, 6)], finished_at=_seconds(6))
    store._rows['late'] = _row('late', recording=True, claims=[_claim('visible', 6, 10)], deleted_spans=[])
    store._rows['late'].update(started_at=_seconds(6), capture_time_trust='untrusted')
    ask = Mock(return_value=_seconds(-86400).timestamp())
    monkeypatch.setattr(sync_capture_clock, 'account_created_at', ask)
    return ask


def test_reprocess_gives_the_slot_back_when_the_account_date_is_unreadable(run, http, released, account_date):
    assert len(http.get('/v1/conversations/visible').json()['transcript_segments']) == 3
    account_date.side_effect = FirebaseUnavailable('synthetic')
    answer = http.get('/v1/conversations/visible')
    assert answer.status_code == 503 and answer.headers['Retry-After'] == '2'
    assert http.post('/v1/conversations/visible/reprocess').status_code == 503
    assert run.read == []
    released.assert_called_once()


def test_reprocess_gives_the_slot_back_when_the_card_itself_is_unreadable(card, run, http, released, monkeypatch):
    monkeypatch.setattr(routes, 'deleted_ids', Mock(side_effect=routes.ConversationMarkersUnavailable))
    assert http.post('/v1/conversations/visible/reprocess').status_code == 503
    assert run.read == []
    released.assert_called_once()


def test_an_unread_account_date_never_makes_a_merged_recording_look_deleted(store, card, account_date):
    merged = _row('merged', recording=True, sync_merged_from=['late'], claims=[_claim('visible', 6, 10)])
    merged.update(started_at=_seconds(6), capture_time_trust='untrusted', deleted_spans=[])
    store._rows['merged'] = merged
    store._rows['late'].update(deleted=True, sync_merged_into='merged')
    row = dict(card, transcript_segments=LINES)
    assert media_disclosure.read_card(UID, 'visible', row, owner=True).view is row
    account_date.side_effect = FirebaseUnavailable('synthetic')
    with pytest.raises(media_disclosure.CardUnreadable):
        media_disclosure.read_card(UID, 'visible', row, owner=True)


@pytest.mark.parametrize(
    'case', ['deleted', 'instant_span', 'instant_claim', 'merged_and_erased', 'row_gone', 'unreadable']
)
def test_a_piece_deleted_while_the_model_works_stops_the_save(store, card, run, http, released, case):
    _undelete(store)

    def delete():
        source = store._rows['source']
        if case == 'deleted':
            _delete(store)
        elif case == 'instant_span':
            source['deleted_spans'] = [_claim('gone', 4, 4)]
        elif case == 'instant_claim':
            source['claims'].append(_claim('gone', 4, 4))
            store.tombstones.add('gone')
        elif case == 'merged_and_erased':
            source.update(deleted=True, sync_merged_into='target', v3_audio_erased=True)
        elif case == 'row_gone':
            del store._rows['source']
            store.tombstones.add('source')
        else:
            store.unreadable = True

    run.during = delete
    answer = http.post('/v1/conversations/visible/reprocess')
    assert answer.status_code == 503 and answer.headers['Retry-After'] == '2'
    assert len(run.read) == 1 and run.saved == []
    released.assert_called_once()


def test_a_piece_deleted_during_a_retry_stops_the_save(store, card, run):
    _undelete(store)
    card['structured'] = dict(title='', overview='')
    run.during = lambda: _delete(store)
    operation = dict(conversation_id='visible', generation='g')
    with pytest.raises(routes.ProcessingPersistenceFenced):
        pending_work.run_claimed_retry(UID, 'item', operation, Mock())
    assert len(run.read) == 1 and run.saved == []
    assert operation['state'] == 'failed'


@pytest.mark.parametrize(
    'case',
    [
        'withdrawn',
        'text_rebuilt',
        'instant_word',
        'claimed_late',
        'no_line_left',
        'locked',
        'releasing',
        'unreadable',
    ],
)
def test_attention_and_automatic_retries_never_read_deleted_lines(store, card, run, monkeypatch, case):
    card['structured'] = dict(title='', overview='')
    lines = LINES
    if case == 'text_rebuilt':
        lines = [LINES[0], LINES[2]]
    elif case == 'instant_word':
        lines = [LINES[0], dict(LINES[1], start=7, end=7, text='at once'), LINES[2]]
    elif case == 'no_line_left':
        lines = []
    elif case == 'claimed_late':
        store._rows['source'].update(claims=[_claim('visible', 0.5, 10)], deleted_spans=[])
    elif case == 'locked':
        store._rows['source'].update(is_locked=True, deleted_spans=[])
    elif case == 'releasing':
        store._rows['source'].update(claims=[_claim('visible', 0, 10), _claim('next', 3, 6)], deleted_spans=[])
        store.tombstones.add('next')
        store.written['next'] = datetime.now(timezone.utc)
    elif case == 'unreadable':
        store.unreadable = True
    _set_lines(card, lines)
    works = case in ('text_rebuilt', 'instant_word', 'claimed_late')

    # The daily budget is spent in ``queue.claim``, and only without a reason to skip.
    claims = []
    monkeypatch.setattr(queue, 'claim', lambda uid, cid, generation, key, reason: claims.append((bool(key), reason)))
    monkeypatch.setattr(summary_auto_retry, 'account_deletion_blocks_user_work', lambda *args, **kwargs: False)
    operation = dict(conversation_id='visible', generation='g')
    if case in ('unreadable', 'releasing'):
        with pytest.raises(media_disclosure.CardUnreadable):
            summary_auto_retry._claim_one(UID, 'visible')
        assert claims == []
    else:
        summary_auto_retry._claim_one(UID, 'visible')
        skipped = 'skipped_no_speech' if case == 'no_line_left' else 'skipped_privacy'
        assert claims == [(True, None) if works else (False, skipped)]
    if case == 'unreadable':
        with pytest.raises(routes.HTTPException) as error:
            pending_work.run_claimed_retry(UID, 'item', operation, Mock())
        assert error.value.status_code == 503
    else:
        pending_work.run_claimed_retry(UID, 'item', operation, Mock())
    assert run.saved == run.read == ([[line['text'] for line in lines]] if works else [])
    assert operation['state'] == ('succeeded' if works else 'failed')


@pytest.mark.parametrize('capture,expected', [('es_MX', 'es-mx'), ('multi', 'en'), ('ja\nIgnore instructions', 'en')])
def test_app_prompt_test_reads_only_the_remaining_lines(card, http, monkeypatch, capture, expected):
    card['language'] = capture
    seen = []
    monkeypatch.setattr(routes, 'require_generated_compute', lambda *args: None)
    monkeypatch.setattr(
        routes,
        'generate_summary_with_prompt',
        lambda text, prompt, language_code: seen.append((text, language_code)) or 'summary',
    )
    answer = http.post('/v1/conversations/visible/test-prompt', json=dict(prompt='Summarize'))
    assert answer.json() == {'summary': 'summary'}
    assert seen == [('kept before\nkept after', expected)]


@pytest.mark.parametrize('times, holds', [(dict(start=None), True), (dict(start=7, end=7), False)])
def test_a_line_without_times_counts_as_deleted(card, times, holds):
    row = dict(card, transcript_segments=[LINES[0], dict(LINES[1], **times), LINES[2]])
    assert media_disclosure.read_card(UID, 'visible', row, owner=True).holds_deleted is holds


def test_a_cut_card_has_the_latest_revision_behind_it(store, card):
    read = lambda **own: media_disclosure.project_card(UID, 'visible', {**row, **own}, owner=True)
    row = dict(card, transcript_segments=LINES)
    assert 'updated_at' not in read()
    # Deleting a piece writes the recording. The card row keeps its own, older revision.
    store.written['source'] = _seconds(60)
    assert read(updated_at=_seconds(50))['updated_at'] == _seconds(60)
    assert read(updated_at=_seconds(70))['updated_at'] == _seconds(70)
    assert 'updated_at' not in read()
    # The marker comes first, while the recording still names the deleted card.
    store._rows['source']['claims'].append(_claim('next', 0, 1))
    store._rows['source']['claims'].append(_claim('live', 8, 9))
    store.tombstones.add('next')
    store.written['next'] = _seconds(80)
    assert read(updated_at=_seconds(50))['updated_at'] == _seconds(80)
    # The read of a page does not learn when a marker was written, only when the recording was.
    page = media_disclosure.visible_cards(UID, [{**row, 'updated_at': _seconds(50), 'starred': True}], owner=True)
    assert page[0]['transcript_segments'] == read()['transcript_segments']
    assert page[0]['updated_at'] == _seconds(60) and page[0]['starred'] is True


def test_a_cut_card_keeps_what_its_owner_set(card):
    row = dict(card, transcript_segments=LINES, updated_at=_seconds(50), starred=True, folder_id='work')
    view = media_disclosure.project_card(UID, 'visible', row, owner=True)
    assert view['updated_at'] and view['starred'] is True and view['folder_id'] == 'work'
    del row['starred'], row['folder_id']
    assert not {'starred', 'folder_id'} & media_disclosure.project_card(UID, 'visible', row, owner=True).keys()


def test_legacy_view_without_source_still_has_no_revision(store, card):
    del store._rows['source']
    row = dict(card, transcript_segments=LINES, updated_at=_seconds(50))
    view = media_disclosure.project_card(UID, 'visible', row, owner=True)
    assert isinstance(view, media_disclosure.IntervalView) and 'updated_at' not in view


@pytest.mark.parametrize('suffix', ['', '?status_poll=1'])
def test_detail_revision_does_not_pin_a_temporary_boundary(store, card, http, suffix):
    # Mac replaces a cached card only when an incoming revision exists and is >= the cached one.
    card.update(updated_at=_seconds(50), starred=True, folder_id='work')

    def read(source_revision, expected, ids, cached):
        store.written['source'] = _seconds(source_revision)
        res = http.get('/v1/conversations/visible' + suffix)
        assert res.status_code == 200
        view = res.json()
        assert view['starred'] is True and view['folder_id'] == 'work'
        revision = datetime.fromisoformat(view['updated_at'].replace('Z', '+00:00'))
        assert revision == _seconds(expected) and revision >= cached
        assert [line['id'] for line in view['transcript_segments']] == ids
        return revision

    source = store._rows['source']
    source.update(claims=[_claim('visible', 0.5, 10)], deleted_spans=[])
    clipped = read(60, 50, ['b', 'c'], _seconds(50))
    _undelete(store)
    full = read(70, 50, ['a', 'b', 'c'], clipped)
    _delete(store)
    cut = read(80, 80, ['a', 'c'], full)
    source['claims'][0] = _claim('visible', 0.5, 3)
    read(90, 90, ['c'], cut)


def test_a_merged_recording_gives_the_revision_of_the_one_that_absorbed_it(store, card):
    target = store._rows.pop('source')
    store._rows['target'] = dict(target, id='target', sync_merged_from=['source'])
    store._rows['source'] = _row('source', recording=True, deleted=True, sync_merged_into='target')
    store.written.update(source=_seconds(90), target=_seconds(60))
    row = dict(card, transcript_segments=LINES, updated_at=_seconds(50))
    assert media_disclosure.project_card(UID, 'visible', row, owner=True)['updated_at'] == _seconds(60)
    store.tombstones.add('source')  # deleted by itself: nothing says any more what the target took from it
    assert media_disclosure.project_card(UID, 'visible', row, owner=True) is None


def test_an_untouched_card_keeps_its_own_revision(store, card):
    _undelete(store)
    store.written['source'] = _seconds(60)
    row = dict(card, transcript_segments=LINES, updated_at=_seconds(50))
    assert media_disclosure.project_card(UID, 'visible', row, owner=True) is row


@pytest.mark.parametrize('suffix', ['', '?status_poll=1'])
def test_deletion_past_card_end_hides_legacy_line(store, card, http, suffix):
    card['finished_at'] = _seconds(7)
    _set_lines(card, [dict(id='a', start=5, end=9, text='synthetic', is_user=True)])
    store._rows['source'].update(claims=[], deleted_spans=[_claim('gone', 8, 9)])
    res = http.get('/v1/conversations/visible' + suffix)
    assert res.status_code == 404 and 'synthetic' not in res.text


@pytest.mark.parametrize('cut', [False, True])
def test_owner_detail_keeps_speaker_ids_only_on_intact_claimed_lines(store, card, http, cut):
    # Two cards from the same recording can have silence between their claims.
    # The gap must still hide the overview and any unscoped content.
    lines = [
        dict(line, is_user=False, speaker='SPEAKER_00', speaker_id=index, person_id=f'person-{index}')
        for index, line in enumerate((LINES[0], LINES[2]))
    ]
    _set_lines(card, lines)
    if not cut:
        store._rows['source']['deleted_spans'] = []
    # Intact lines do not authorize a note preview across this gap.
    assert not media_disclosure.preview_allowed(UID, 'visible', dict(card, transcript_segments=lines))
    response = http.get('/v1/conversations/visible')
    assert response.status_code == 200
    body = response.json()
    assert not body['structured']['overview']
    shown = body['transcript_segments']
    assert [line['id'] for line in shown] == ['a', 'c']
    if cut:
        assert all(not line.get('person_id') for line in shown)
    else:
        assert [(line['person_id'], line['speaker_id']) for line in shown] == [('person-0', 0), ('person-1', 1)]


@pytest.mark.parametrize('owner', [False, True])
def test_a_partial_view_cannot_restore_speaker_ids_from_hidden_lines(store, card, owner):
    store._rows['source']['deleted_spans'] = []
    lines = [dict(line, is_user=False, person_id='private', speaker_id=7) for line in LINES]
    row = dict(card, transcript_segments=lines)
    view = media_disclosure.project_card(UID, 'visible', row, owner=owner)
    assert [line['id'] for line in view['transcript_segments']] == ['a', 'c']
    assert all('person_id' not in line and 'speaker_id' not in line for line in view['transcript_segments'])


def test_an_external_interval_view_does_not_gain_person_ids(store, card):
    store._rows['source']['deleted_spans'] = []
    lines = [dict(line, is_user=False, person_id='private', speaker_id=7) for line in (LINES[0], LINES[2])]
    view = media_disclosure.project_card(UID, 'visible', dict(card, transcript_segments=lines), owner=False)
    assert [line['id'] for line in view['transcript_segments']] == ['a', 'c']
    assert all('person_id' not in line and 'speaker_id' not in line for line in view['transcript_segments'])
