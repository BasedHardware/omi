"""Support reads of a fair-use event leave out what the classifier wrote about deleted conversations."""

from datetime import timedelta
from types import SimpleNamespace

from google.api_core.exceptions import ServiceUnavailable
import pytest

import routers.fair_use_admin as fua
from tests.unit.test_recording_reader_visibility import AT, UID, _row, store  # noqa: F401
from utils import fair_use_disclosure


def _claim(conversation_id, start, end):
    return dict(conversation_id=conversation_id, start=AT + timedelta(seconds=start), end=AT + timedelta(seconds=end))


def _entry(conversation_id, title='SECRET title'):
    return dict(conversation_id=conversation_id, title=title, reason=f'{title} looks like a book')


@pytest.fixture(params=['user', 'case'])
def read(request, store, monkeypatch):
    """Store one event with these evidence entries, then read it through a real endpoint."""

    def run(evidence, **classifier):
        event = dict(
            case_ref='FU-1',
            created_at=AT,
            classifier=dict(
                misuse_score=0.8, usage_type='audiobook', evidence=evidence, reasoning='SECRET title', **classifier
            ),
        )
        if request.param == 'user':
            monkeypatch.setattr(fua.fair_use_db, 'get_fair_use_state', lambda uid: {})
            monkeypatch.setattr(fua.fair_use_db, 'get_fair_use_events', lambda uid, limit: [event])
            monkeypatch.setattr(fua, 'get_rolling_speech_ms', lambda uid: {})
            [result] = fua.get_user_fair_use_detail(UID, admin_id='admin:test')['events']
        else:
            doc = SimpleNamespace(
                id='e1', to_dict=lambda: event, reference=SimpleNamespace(path=f'users/{UID}/fair_use_events/e1')
            )
            monkeypatch.setattr(fua, 'find_fair_use_case_snapshots', lambda case_ref: [doc])
            result = fua.lookup_case('FU-1', admin_id='admin:test')
            assert (result['uid'], result['event_id']) == (UID, 'e1')
        assert 'reason' not in str(result)
        assert result['case_ref'] == 'FU-1'
        assert result['classifier']['misuse_score'] == 0.8
        assert result['classifier']['usage_type'] == 'audiobook'
        return result['classifier']['evidence']

    return run


def _cut(store, start, end):
    """The conversation 'visible' covers seconds 0 to 10 of a recording with one deleted part."""
    store._rows['visible']['v3_recording_ids'] = ['recording']
    store._rows['recording'] = _row(
        'recording', recording=True, claims=[_claim('visible', 0, 10)], deleted_spans=[_claim('gone', start, end)]
    )


@pytest.mark.parametrize('case', ['row', 'marker', 'gone', 'cut', 'erased', 'merged', 'neighbor', 'quarantined'])
def test_title_of_a_deleted_conversation_is_left_out(store, read, case):
    card = store._rows['visible']
    if case == 'row':
        card['deleted'] = True
    elif case == 'marker':
        store.tombstones.add('visible')
    elif case == 'gone':
        store._rows.pop('visible')
    elif case == 'cut':
        _cut(store, 8, 12)
    elif case == 'erased':
        _cut(store, 20, 21)
        store._rows['recording']['v3_audio_erased'] = True
    elif case == 'merged':
        card.update(deleted=True, sync_merged_into='target')
        store._rows['target'] = _row('target', deleted=True)
    elif case == 'neighbor':
        _cut(store, 20, 21)
        store._rows['recording']['claims'].append(_claim('gone', 8, 12))
        store.tombstones.add('gone')
    else:
        card['pre_pairing_quarantined'] = True
    assert read([_entry('visible')]) == []


@pytest.mark.parametrize('case', ['plain', 'cut_elsewhere', 'neighbor_elsewhere', 'merged', 'two_sources'])
def test_title_of_a_living_conversation_stays(store, read, case):
    card = store._rows['visible']
    if case == 'cut_elsewhere':
        _cut(store, 20, 21)
    elif case == 'neighbor_elsewhere':
        _cut(store, 20, 21)
        store._rows['recording']['claims'].append(_claim('gone', 10, 12))
        store.tombstones.add('gone')
    elif case == 'merged':
        card.update(deleted=True, sync_merged_into='target')
        store._rows['target'] = _row('target')
    elif case == 'two_sources':
        card['v3_recording_ids'] = ['first', 'second']
        store._rows['first'] = _row('first', recording=True, claims=[_claim('visible', 0, 4)])
        store._rows['second'] = _row('second', recording=True, claims=[_claim('visible', 4, 10)])
    assert read([_entry('visible', 'Chapter 1')]) == [dict(conversation_id='visible', title='Chapter 1')]


def test_living_title_stays_beside_a_deleted_one(store, read):
    kept = read([_entry('deleted-card'), _entry('visible', 'Chapter 1')], summary='SECRET title')
    assert kept == [dict(conversation_id='visible', title='Chapter 1')]


@pytest.mark.parametrize('evidence', [None, 'SECRET', [{'title': 'SECRET'}], [_entry(7)], [_entry('a/b')], ['SECRET']])
def test_malformed_evidence_is_left_out(store, read, evidence):
    assert read(evidence) == []


def test_unreadable_marks_leave_the_title_out(store, read, monkeypatch):
    def unavailable(*args, **kwargs):
        raise ServiceUnavailable('synthetic')

    monkeypatch.setattr(store, 'collection', unavailable)
    assert read([_entry('visible')]) == []


@pytest.mark.parametrize('limit', ['EVIDENCE_CHECK_LIMIT', 'EVIDENCE_CHECK_SECONDS'])
def test_titles_past_a_limit_are_left_out(store, read, monkeypatch, limit):
    monkeypatch.setattr(fair_use_disclosure, limit, 0)
    assert read([_entry('visible')]) == []


def test_event_without_classifier_is_unchanged():
    event = dict(case_ref='FU-1', classifier=None)
    assert fair_use_disclosure.disclosed_events(UID, [event]) == [event]
