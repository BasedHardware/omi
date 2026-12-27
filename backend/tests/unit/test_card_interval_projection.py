"""Owner and shared views use the same confirmed recording windows."""

import json
import zlib
from datetime import timedelta

import pytest
from fastapi import HTTPException, Response

from tests.unit.test_recording_reader_visibility import AT, UID, _row, routes, shared_chat, store


@pytest.mark.parametrize('case', ['partial', 'missing_id', 'erased_neighbor', 'tombstoned_neighbor', 'mixed_claim'])
def test_visible_card_keeps_only_unaffected_speech(store, case):
    card = store._rows['visible']
    source = store._rows['partial']
    card.update(v3_recording_ids=['partial'], structured=dict(title='unsafe', overview='unsafe'))
    if case == 'missing_id':
        source.pop('id')
    elif case == 'mixed_claim':
        source['claims'][0]['start'] = AT
    elif case.endswith('neighbor'):
        source['deleted_spans'] = []
        card['v3_recording_ids'].append('neighbor')
        store._rows['neighbor'] = _row('neighbor', recording=True, claims=[])
        store._rows['neighbor']['finished_at'] = AT + timedelta(seconds=1)
        if case == 'erased_neighbor':
            store._rows['neighbor']['v3_audio_erased'] = True
        else:
            store.tombstones.add('neighbor')
    segments = [
        dict(start=0, end=1, is_user=True, text='withdrawn'),
        dict(start=0.5, end=1.5, is_user=True, text='straddling'),
        dict(start=2, end=3, is_user=True, text='retained', translations=['unsafe']),
    ]
    card['transcript_segments'] = zlib.compress(json.dumps(segments).encode())
    shared = routes.get_shared_conversation_by_id('visible', Response()).model_dump_json()
    owner = routes.get_conversation_by_id('visible', None, None, UID)
    chat = shared_chat.resolve_shared_public_conversation('visible').conversation
    for projection in (shared, owner, chat):
        assert 'retained' in str(projection)
        for hidden in ('withdrawn', 'straddling', 'unsafe'):
            assert hidden not in str(projection)


@pytest.mark.parametrize(
    'case',
    [
        'valid',
        'chain',
        'unlinked',
        'cycle',
        'tombstone',
        'erased',
        'deleted',
        'wrong_owner',
        'wrong_id',
        'malformed',
        'missing_target',
    ],
)
def test_only_reciprocal_live_merge_sources_are_accepted(store, case):
    store._rows['visible']['v3_recording_ids'] = ['donor']
    store._rows['donor'] = _row('donor', recording=True, deleted=True, sync_merged_into='target')
    target = store._rows['target'] = _row(
        'target',
        recording=True,
        sync_merged_from=['donor'],
        claims=[dict(conversation_id='visible', start=AT, end=AT + timedelta(seconds=10))],
    )
    if case == 'chain':
        store._rows['donor']['sync_merged_into'] = 'middle'
        store._rows['middle'] = _row('middle', recording=True, deleted=True, sync_merged_into='target')
        target['sync_merged_from'].append('middle')
    elif case == 'unlinked':
        target.pop('sync_merged_from')
    elif case == 'cycle':
        target.update(deleted=True, sync_merged_into='donor')
    elif case == 'tombstone':
        store.tombstones.add('donor')
    elif case == 'erased':
        target['v3_audio_erased'] = True
    elif case == 'deleted':
        store.tombstones.add('target')
    elif case == 'wrong_owner':
        target['owner_uid'] = 'other'
    elif case == 'wrong_id':
        target['id'] = 'other'
    elif case == 'malformed':
        store._rows['donor']['sync_merged_into'] = 'other/path'
    elif case == 'missing_target':
        del store._rows['target']
    if case in ('valid', 'chain'):
        assert 'visible speech' in routes.get_shared_conversation_by_id('visible', Response()).model_dump_json()
        assert shared_chat.resolve_shared_public_conversation('visible').conversation['transcript_segments']
        assert routes._get_valid_conversation_by_id(UID, 'visible', follow_sync_bridge=True)['id'] == 'visible'
    else:
        with pytest.raises(HTTPException) as err:
            routes.get_shared_conversation_by_id('visible', Response())
        assert err.value.status_code == 404
        with pytest.raises(HTTPException) as err:
            routes._get_valid_conversation_by_id(UID, 'visible', follow_sync_bridge=True)
        assert err.value.status_code == 404
        with pytest.raises(shared_chat.SharedConversationUnavailable):
            shared_chat.resolve_shared_public_conversation('visible')


def test_merged_card_resolves_each_piece_on_live_recording(store):
    from utils.conversations.v3 import audio

    card = store._rows['visible']
    timestamps = [AT.timestamp()]
    link = dict(
        id='alias',
        recording_id='target',
        recording_file_id='f',
        uid=UID,
        conversation_id='visible',
        chunk_timestamps=timestamps,
        duration=3,
    )
    claims = [dict(conversation_id='visible', start=AT, end=AT + timedelta(seconds=10))]
    store._rows['donor'] = _row('donor', recording=True, deleted=True, sync_merged_into='target', claims=claims)
    store._rows['target'] = _row(
        'target',
        recording=True,
        sync_merged_from=['donor'],
        claims=claims,
        audio_files=[dict(id='f', chunk_timestamps=timestamps)],
    )
    card.update(
        v3_recording_ids=['donor', 'target'],
        audio_files=[link],
        recording_pieces=[dict(recording_id='target', audio_file_id='f', start=i, end=i + 1) for i in range(3)],
    )
    assert audio.resolve(UID, card, link)[0] == 'target'
    assert routes.get_shared_conversation_by_id('visible', Response()).transcript_segments
    parts = audio.playback_snapshot(UID, card)['_v3_playback_parts']
    assert len(parts) == 3 and all(p['intervals'] for p in parts)


def test_unconfirmed_source_without_marker_keeps_only_existing_owner_text(store):
    card = store._rows['visible']
    card.update(v3_recording_ids=['lost'], audio_files=[dict(id='unconfirmed')])
    owner = routes.get_conversation_by_id('visible', None, None, UID)
    assert 'visible speech' in str(owner)
    assert 'unconfirmed' not in str(owner)
    with pytest.raises(HTTPException) as err:
        routes.get_shared_conversation_by_id('visible', Response())
    assert err.value.status_code == 404
    store.tombstones.add('lost')
    with pytest.raises(HTTPException) as err:
        routes.get_conversation_by_id('visible', None, None, UID)
    assert err.value.status_code == 404


@pytest.mark.parametrize('case', ['gap', 'short', 'full', 'partial_marker', 'unknown_marker_bounds', 'full_marker'])
def test_claims_cover_words_and_entire_card_separately(store, case, monkeypatch):
    monkeypatch.setattr(routes, 'live_recap_enabled', lambda uid: False)
    card = store._rows['visible']
    card.update(v3_recording_ids=['source'], structured=dict(title='full title', overview='full overview'))
    samples = [
        dict(start=0, end=1, text='first word', is_user=True),
        dict(start=4, end=5, text='second word', is_user=True),
    ]
    card['transcript_segments'] = zlib.compress(json.dumps(samples).encode())

    def claim(cid, start, end):
        return dict(conversation_id=cid, start=AT + timedelta(seconds=start), end=AT + timedelta(seconds=end))

    claims = [claim('visible', 0, 10)]
    if case in ('gap', 'full'):
        claims = [claim('visible', 0, 1), claim('visible', 1 if case == 'full' else 3, 10)]
    elif case == 'short':
        claims = [claim('visible', 0, 6)]
    else:
        store.tombstones.add('removed')
        claims.append(claim('removed', 0, 1 if case == 'partial_marker' else 10))
        if case == 'unknown_marker_bounds':
            claims[-1].pop('end')
    store._rows['source'] = _row('source', recording=True, claims=claims)
    if case in ('unknown_marker_bounds', 'full_marker'):
        with pytest.raises(HTTPException) as err:
            routes.get_shared_conversation_by_id('visible', Response())
        assert err.value.status_code == 404
        return
    owner = routes.get_conversation_by_id('visible', None, None, UID)
    shared = routes.get_shared_conversation_by_id('visible', Response()).model_dump_json()
    for projected in (str(owner), shared):
        assert ('first word' in projected) is (case != 'partial_marker')
        assert 'second word' in projected
        assert ('full title' in projected) is (case == 'full')
        assert ('full overview' in projected) is (case == 'full')


@pytest.mark.parametrize('right_start', [3, 5, 5.01])
def test_segment_crossing_authorized_claim_boundary(store, monkeypatch, right_start):
    monkeypatch.setattr(routes, 'live_recap_enabled', lambda uid: False)
    card = store._rows['visible']
    card.update(v3_recording_ids=['source'], structured=dict(title='intact title', overview='intact overview'))
    samples = [dict(start=0, end=1, text='before', is_user=True), dict(start=4, end=6, text='crossing', is_user=True)]
    card['transcript_segments'] = zlib.compress(json.dumps(samples).encode())
    store._rows['source'] = _row(
        'source',
        recording=True,
        claims=[
            dict(conversation_id='visible', start=AT + timedelta(seconds=right_start), end=AT + timedelta(seconds=10)),
            dict(conversation_id='visible', start=AT, end=AT + timedelta(seconds=5)),
        ],
    )
    owner = routes.get_conversation_by_id('visible', None, None, UID)
    shared = routes.get_shared_conversation_by_id('visible', Response()).model_dump_json()
    chat = shared_chat.resolve_shared_public_conversation('visible').conversation
    for projection in (str(owner), shared, str(chat)):
        assert 'before' in projection
        assert ('crossing' in projection) is (right_start <= 5)
    for projection in (str(owner), shared):
        assert ('intact title' in projection) is (right_start <= 5)
        assert ('intact overview' in projection) is (right_start <= 5)


@pytest.mark.parametrize(
    'case,start,end',
    [
        ('interior', 4.125, 4.125),
        ('cut', 4, 4),
        ('gap', 4, 4),
        ('before', -1, -1),
        ('after', 11, 11),
        ('right_edge', 10, 10),
        ('reversed', 5, 4),
        ('left_edge', 0, 0),
    ],
)
def test_point_timestamps_preserve_notes_only_inside_a_fully_authorized_card(store, monkeypatch, case, start, end):
    monkeypatch.setattr(routes, 'live_recap_enabled', lambda uid: False)
    card = store._rows['visible']
    card.update(v3_recording_ids=['source'], structured=dict(title='stored title', overview='stored notes'))
    samples = [
        dict(start=0, end=1, text='ordinary speech', is_user=True),
        dict(start=start, end=end, text='point speech', is_user=True),
    ]
    card['transcript_segments'] = zlib.compress(json.dumps(samples).encode())
    claims = [
        dict(conversation_id='visible', start=AT, end=AT + timedelta(seconds=3)),
        dict(
            conversation_id='visible', start=AT + timedelta(seconds=5 if case == 'gap' else 3), end=card['finished_at']
        ),
    ]
    source = store._rows['source'] = _row('source', recording=True, claims=claims)
    if case == 'cut':
        source['deleted_spans'] = [dict(start=AT + timedelta(seconds=4), end=AT + timedelta(seconds=5))]

    owner = routes.get_conversation_by_id('visible', None, None, UID)
    shared = routes.get_shared_conversation_by_id('visible', Response()).model_dump_json()
    chat = shared_chat.resolve_shared_public_conversation('visible').conversation
    for projected in (str(owner), shared, str(chat)):
        assert 'ordinary speech' in projected
        assert ('point speech' in projected) is (case == 'interior')
    for projected in (str(owner), shared):
        assert ('stored title' in projected) is (case == 'interior')
        assert ('stored notes' in projected) is (case == 'interior')


@pytest.mark.parametrize('case', ['silent', 'cut', 'uncovered', 'withheld', 'notes', 'title', 'app'])
def test_only_the_untouched_row_of_a_silent_finish_opens_without_lines(store, monkeypatch, case):
    """A card that lost its lines may still retell them in its notes, so an empty transcript is not enough."""
    monkeypatch.setattr(routes, 'live_recap_enabled', lambda uid: False)
    card = store._rows['visible']
    card.update(v3_recording_ids=['source'], structured=dict(title='No speech detected', overview=''))
    card['transcript_segments'] = zlib.compress(b'[]')
    end = AT + timedelta(seconds=5) if case == 'uncovered' else card['finished_at']
    source = store._rows['source'] = _row(
        'source', recording=True, claims=[dict(conversation_id='visible', start=AT, end=end)]
    )
    if case == 'cut':
        source['deleted_spans'] = [dict(start=AT + timedelta(seconds=4), end=AT + timedelta(seconds=5))]
    elif case == 'withheld':
        source['v3_audio_purge_pending'] = True

    elif case == 'notes':
        card['structured']['overview'] = 'notes of lost speech'
    elif case == 'title':
        card['structured']['title'] = 'title of lost speech'
    elif case == 'app':
        card['apps_results'] = [dict(app_id='app', content='notes of lost speech')]

    if case == 'silent':
        served = routes.get_conversation_by_id('visible', None, None, UID)
        assert served['structured']['title'] == 'No speech detected'
        assert served['transcript_segments'] == []
        return
    for read in (
        lambda: routes.get_conversation_by_id('visible', None, None, UID),
        lambda: routes.get_shared_conversation_by_id('visible', Response()),
    ):
        with pytest.raises(HTTPException) as refused:
            read()
        assert refused.value.status_code == 404


@pytest.mark.parametrize('claims', ['late', 'none'])
def test_reduced_card_still_says_where_it_is(store, claims):
    """The app keeps refreshing a live card by its state, so a reduced one must carry it."""
    card = store._rows['visible']
    card.update(v3_recording_ids=['source'], v3_derived=True, status='in_progress', tile_state='live')
    late = [dict(conversation_id='visible', start=AT + timedelta(seconds=0.5), end=card['finished_at'])]
    store._rows['source'] = _row('source', recording=True, claims=late if claims == 'late' else [])
    card['transcript_segments'] = zlib.compress(json.dumps([dict(start=2, end=3, is_user=True, text='kept')]).encode())
    served = routes.get_conversation_by_id('visible', None, None, UID)
    assert (served['status'], served['tile_state'], served['v3_derived']) == ('in_progress', 'live', True)
    assert 'kept' in str(served['transcript_segments']) and 'v3_recording_ids' not in served
