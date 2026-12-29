"""Cards the real planner builds keep their notes unless something in them was removed."""

import json
import zlib
from datetime import timedelta

import pytest
from fastapi import Response

from tests.unit.test_conversations_v3_engine import NOW, entry, recording
from tests.unit.test_recording_reader_visibility import UID, _row, routes, store  # noqa: F401
from utils.conversations.v3 import outline, planner


@pytest.mark.parametrize('pause', [0, 0.5, 20, 200])
def test_planner_card_over_two_recordings_keeps_its_notes(store, monkeypatch, pause):
    monkeypatch.setattr(routes, 'live_recap_enabled', lambda uid: False)
    a = recording('a', segments=[{'text': 'first recording speech', 'start': 0, 'end': 10, 'is_user': True}])
    b = recording(
        'b',
        at=NOW + timedelta(seconds=10 + pause),
        segments=[{'text': 'second recording speech', 'start': 0, 'end': 10, 'is_user': True}],
    )
    groups = outline.stretches([a, b], NOW + timedelta(hours=1))
    assert len(groups) == 1
    (window,) = planner.windows(groups, [[entry()]])
    row = planner.build(UID, window, {'a': a, 'b': b})
    cid = _store_card(store, row, {'a': a, 'b': b})
    served = routes.get_conversation_by_id(cid, None, None, UID)
    assert served['structured']['title'] == 'Real title'
    assert served['structured']['overview'] == 'Real notes'
    shared = routes.get_shared_conversation_by_id(cid, Response()).model_dump_json()
    assert 'Real notes' in shared and 'second recording speech' in shared


def _store_card(store, row, recordings, **extra):
    cid = 'visible'  # the id the shared-link fixture resolves to this owner
    stored = _row(cid, v3_derived=True)
    stored.update(
        started_at=row['started_at'],
        finished_at=row['finished_at'],
        v3_recording_ids=row['v3_recording_ids'],
        structured={'title': 'Real title', 'overview': 'Real notes'},
        transcript_segments=zlib.compress(json.dumps(row['transcript_segments']).encode()),
    )
    store._rows[cid] = stored
    for rid, rec in recordings.items():
        claims = [{'conversation_id': cid, **c} for c in row['_v3_claims'][rid]]
        store._rows[rid] = _row(rid, recording=True, claims=claims, **extra.get(rid, {}))
        store._rows[rid].update(started_at=rec['started_at'], finished_at=rec['started_at'] + timedelta(seconds=10))
    return cid


def test_recording_that_added_one_instant_word_does_not_hide_the_card(store, monkeypatch):
    """The second recording overlaps the first, so there is no gap: only its zero-length claim is special."""
    monkeypatch.setattr(routes, 'live_recap_enabled', lambda uid: False)
    a = recording('a', segments=[{'text': 'first recording speech', 'start': 0, 'end': 10, 'is_user': True}])
    b = recording('b', segments=[{'text': 'yes', 'start': 4, 'end': 4, 'is_user': True}])
    (group,) = outline.stretches([a, b], NOW + timedelta(hours=1))
    (window,) = planner.windows([group], [[entry()]])
    row = planner.build(UID, window, {'a': a, 'b': b})
    assert row['v3_recording_ids'] == ['a', 'b']
    cid = _store_card(store, row, {'a': a, 'b': b})
    served = routes.get_conversation_by_id(cid, None, None, UID)
    assert 'first recording speech' in str(served)


def test_unrelated_deletion_plus_one_unindexed_source_does_not_hide_the_card(store, monkeypatch):
    monkeypatch.setattr(routes, 'live_recap_enabled', lambda uid: False)
    a = recording('a', segments=[{'text': 'first recording speech', 'start': 0, 'end': 10, 'is_user': True}])
    (group,) = outline.stretches([a], NOW + timedelta(hours=1))
    (window,) = planner.windows([group], [[entry()]])
    row = planner.build(UID, window, {'a': a})
    far = dict(conversation_id='other', start=NOW + timedelta(hours=3), end=NOW + timedelta(hours=4))
    cid = _store_card(store, row, {'a': a}, a={'deleted_spans': [far]})
    store._rows[cid]['v3_recording_ids'] = ['a', 'missing']
    served = routes.get_conversation_by_id(cid, None, None, UID)
    assert 'first recording speech' in str(served)


@pytest.mark.parametrize('case', ['deleted_in_pause', 'claimed_elsewhere', 'unknown_claim', 'word_in_pause'])
def test_pause_with_anything_in_it_still_withholds_the_notes(store, monkeypatch, case):
    monkeypatch.setattr(routes, 'live_recap_enabled', lambda uid: False)
    a = recording('a', segments=[{'text': 'first recording speech', 'start': 0, 'end': 10, 'is_user': True}])
    b = recording(
        'b',
        at=NOW + timedelta(seconds=30),
        segments=[{'text': 'second recording speech', 'start': 0, 'end': 10, 'is_user': True}],
    )
    (window,) = planner.windows(outline.stretches([a, b], NOW + timedelta(hours=1)), [[entry()]])
    row = planner.build(UID, window, {'a': a, 'b': b})
    if case == 'word_in_pause':
        row['transcript_segments'].append({'text': 'unclaimed', 'start': 15, 'end': 16, 'is_user': True})
    cid = _store_card(store, row, {'a': a, 'b': b})
    pause = dict(conversation_id='other', start=row['started_at'] + timedelta(seconds=15))
    pause['end'] = pause['start'] + timedelta(seconds=5)
    if case == 'deleted_in_pause':
        store._rows['a']['deleted_spans'] = [pause]
    elif case == 'claimed_elsewhere':
        store._rows['a']['claims'].append(pause)
    elif case == 'unknown_claim':
        store._rows['a']['claims'].append(dict(conversation_id='other'))
    owner = str(routes.get_conversation_by_id(cid, None, None, UID))
    # Another live conversation of the same person hides nothing from that person.
    assert ('Real notes' in owner) is (case == 'claimed_elsewhere')
    assert 'first recording speech' in owner and 'unclaimed' not in owner
    shared = routes.get_shared_conversation_by_id(cid, Response()).model_dump_json()
    assert 'first recording speech' in shared and 'Real notes' not in shared and 'unclaimed' not in shared


@pytest.mark.parametrize('neighbor', ['live', 'deleted'])
def test_line_straddling_two_conversations_stays_whole_for_its_owner_only(store, monkeypatch, neighbor):
    monkeypatch.setattr(routes, 'live_recap_enabled', lambda uid: False)
    a = recording(
        'a',
        segments=[
            {'text': 'first recording speech', 'start': 0, 'end': 10, 'is_user': True},
            {'text': 'straddling', 'start': 9, 'end': 14, 'is_user': True},
        ],
    )
    (window,) = planner.windows(outline.stretches([a], NOW + timedelta(hours=1)), [[entry()]])
    row = planner.build(UID, window, {'a': a})
    cid = _store_card(store, row, {'a': a})
    claims = store._rows['a']['claims']
    assert [c['end'] for c in claims] == [row['finished_at']]
    edge = row['finished_at'] - timedelta(seconds=2)
    claims[0]['end'] = edge
    claims.append(dict(conversation_id='neighbor', start=edge, end=edge + timedelta(minutes=1)))
    if neighbor == 'deleted':
        store.tombstones.add('neighbor')
    owner = str(routes.get_conversation_by_id(cid, None, None, UID))
    shared = routes.get_shared_conversation_by_id(cid, Response()).model_dump_json()
    assert ('Real notes' in owner) is ('straddling' in owner) is (neighbor == 'live')
    for served in (owner, shared):
        assert 'first recording speech' in served
    assert 'Real notes' not in shared and 'straddling' not in shared


def test_pause_does_not_restore_shared_notes_when_a_neighbor_claims_a_bridged_line(store, monkeypatch):
    """A second recording bridges the neighbor's claim, so the claims merge over it and only the pause is left."""
    monkeypatch.setattr(routes, 'live_recap_enabled', lambda uid: False)
    recordings = {
        rid: recording(
            rid,
            at=NOW + timedelta(seconds=at),
            segments=[{'text': f'{rid} speech', 'start': 0, 'end': length, 'is_user': True}],
        )
        for rid, at, length in (('a', 0, 10), ('b', 9, 2), ('c', 30, 10))
    }
    (window,) = planner.windows(outline.stretches(list(recordings.values()), NOW + timedelta(hours=1)), [[entry()]])
    row = planner.build(UID, window, recordings)
    cid = _store_card(store, row, recordings)
    assert 'Real notes' in routes.get_shared_conversation_by_id(cid, Response()).model_dump_json()
    edge = row['started_at'] + timedelta(seconds=10)
    store._rows['a']['claims'].append(dict(conversation_id='neighbor', start=edge, end=edge + timedelta(seconds=1)))
    shared = routes.get_shared_conversation_by_id(cid, Response()).model_dump_json()
    assert 'a speech' in shared and 'Real notes' not in shared
    assert 'Real notes' in str(routes.get_conversation_by_id(cid, None, None, UID))
