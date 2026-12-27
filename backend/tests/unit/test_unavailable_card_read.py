"""An incomplete recording only discloses the fixed notice while its sealed source agrees."""

import json
import zlib
from datetime import timedelta
from unittest.mock import Mock

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

from tests.unit.test_conversation_delete_wire_contract import _delete_client
from tests.unit.test_recording_reader_visibility import AT, UID, _row, routes, store
from utils.conversations import media_disclosure

NOTICE = {'title': 'Transcript unavailable', 'overview': 'We couldn’t transcribe this recording.'}


@pytest.fixture
def pair(store, monkeypatch):
    monkeypatch.setattr(routes, 'live_recap_enabled', lambda uid: False)
    card = store._rows['visible']
    receipt = dict(v3_transcript_unavailable=True, v3_transcript_unavailable_revision=3)
    card.update(
        **receipt,
        v3_recording_ids=['source'],
        manual_end=True,
        terminal_no_derived_effects=True,
        tile_state='done',
        structured=NOTICE.copy(),
        transcript_segments=zlib.compress(b'[]'),
    )
    source = store._rows['source'] = _row(
        'source',
        **receipt,
        recording=True,
        record_audio_closed=True,
        record_upload_revision=3,
        record_lane_owner='batch_live_v1',
        record_sealed_at=123.0,
        has_content=False,
        claims=[dict(conversation_id='visible', start=AT, end=card['finished_at'])],
    )
    source['transcript_segments'] = zlib.compress(b'[]')
    return card, source


def test_fixed_explanation_and_late_replacement(pair, store, monkeypatch):
    card, source = pair
    original = store.get_all

    def metadata_only(references, field_paths, **kw):
        assert not {'transcript_segments', 'audio_files', 'structured'}.intersection(field_paths)
        return original(references, field_paths, **kw)

    monkeypatch.setattr(store, 'get_all', metadata_only)
    served = routes.get_conversation_by_id('visible', None, None, UID)
    assert served['structured']['title'] == NOTICE['title']
    assert served['structured']['overview'] == NOTICE['overview']
    assert served['transcript_segments'] == []
    assert served['home_step'] == 'ready'
    assert 'home_step' not in card
    assert routes.get_conversation_transcripts_by_models('visible', UID) == {}
    assert media_disclosure.visible_cards(UID, [served], owner=True) == [served]
    assert routes.conversations_db.prepare_listed_conversation(card, UID)['structured'] == NOTICE
    assert routes.conversations_db.prepare_listed_conversation(source, UID)['recording']
    source['has_content'] = True
    assert routes.conversations_db.prepare_listed_conversation(card, UID) is None
    with pytest.raises(HTTPException) as stale:
        routes.get_conversation_by_id('visible', None, None, UID)
    assert stale.value.status_code == 404
    for row in pair:
        del row['v3_transcript_unavailable'], row['v3_transcript_unavailable_revision']
    card.update(
        structured={'title': 'New words'},
        transcript_segments=zlib.compress(json.dumps([dict(start=1, end=2, text='New words', is_user=True)]).encode()),
    )
    late = routes.get_conversation_by_id('visible', None, None, UID)
    assert late['id'] == served['id']
    assert late['structured']['title'] != NOTICE['title']
    assert late['structured'].get('overview') != NOTICE['overview']
    assert late['transcript_segments'][0]['text'] == 'New words'


@pytest.mark.parametrize(
    'field,value',
    [
        ('recording', False),
        ('status', 'processing'),
        ('record_audio_closed', False),
        ('record_upload_revision', 4),
        ('record_upload_revision', 3.0),
        ('record_sealed_at', 0),
        ('record_sealed_at', float('inf')),
        ('record_lane_owner', 'batch_sync_v1'),
        ('record_audio_partial', True),
        ('record_upload_failed', True),
        ('record_upload_sessions', {'active': 1}),
        ('v3_manual_end', True),
        ('v3_native_manual_ready_revision', None),
        ('has_content', True),
        ('v3_transcript_unavailable', False),
        ('v3_transcript_unavailable_revision', 4),
        ('deleted', True),
        ('discarded', True),
        ('pre_pairing_quarantined', True),
        ('pre_pairing_quarantine_hold', True),
        ('is_locked', True),
        ('v3_audio_purge_pending', True),
        ('v3_audio_erased', True),
        ('sync_merged_from', ['other']),
        ('claims', []),
        ('claims', [dict(conversation_id='visible', start=AT, end=AT + timedelta(seconds=1))]),
        ('deleted_spans', [dict(start=AT, end=AT + timedelta(seconds=1))]),
    ],
)
def test_current_source_required(pair, field, value):
    card, source = pair
    source[field] = value
    for owner in (True, False):
        assert media_disclosure.visible_cards(UID, [{**card, 'transcript_segments': []}], owner=owner) == []
    with pytest.raises(HTTPException) as refused:
        routes.get_conversation_by_id('visible', None, None, UID)
    assert refused.value.status_code == 404


@pytest.mark.parametrize(
    'field,value',
    [
        ('manual_end', False),
        ('v3_native_manual_binding', None),
        ('user_title', 'custom'),
        ('user_overview', 'custom'),
        ('live_summary', {'title': 'custom'}),
        ('v3_live_summary', {'title': 'custom'}),
        ('v3_audio_erased', True),
        ('v3_audio_purge_pending', True),
        ('terminal_no_derived_effects', False),
        ('v3_derived', False),
        ('v3_transcript_unavailable', False),
        ('v3_transcript_unavailable_revision', True),
        ('v3_recording_ids', []),
        ('v3_recording_ids', ['source', 'source']),
        ('v3_recording_ids', ['missing']),
        ('apps_results', [dict(content='not allowed')]),
        ('structured', {**NOTICE, 'notes': 'not allowed'}),
        ('structured', {**NOTICE, 'title': 'custom'}),
        ('structured', {**NOTICE, 'overview': 'custom'}),
        ('deferred', True),
        ('v3_unopened', True),
        ('summary_completed_at', AT),
        ('v3_notes_written', True),
        ('pre_pairing_quarantined', True),
        ('processing_deferred', True),
    ],
)
def test_modified_card_cannot_disclose_notes(pair, field, value):
    card, _ = pair
    card[field] = value
    assert not media_disclosure.visible_cards(UID, [{**card, 'transcript_segments': []}], owner=True)
    with pytest.raises(HTTPException) as refused:
        routes.get_conversation_by_id('visible', None, None, UID)
    assert refused.value.status_code == 404


@pytest.mark.parametrize('removed', ['visible', 'source'])
def test_deletion_marker_hides_notice(store, pair, removed):
    store.tombstones.add(removed)
    with pytest.raises(HTTPException) as refused:
        routes.get_conversation_by_id('visible', None, None, UID)
    assert refused.value.status_code == 404


@pytest.mark.parametrize('app_id', [None, 'app'])
def test_no_reprocess_while_waiting_for_text(pair, monkeypatch, app_id):
    process = Mock(side_effect=AssertionError('paid work'))
    monkeypatch.setattr(routes, 'process_conversation', process)
    monkeypatch.setattr(routes, '_validate_reprocess_app_selection', process)
    with pytest.raises(HTTPException) as refused:
        routes.reprocess_conversation('visible', uid=UID, app_id=app_id)
    assert refused.value.status_code == 409
    assert 'transcript' in refused.value.detail
    process.assert_not_called()


@pytest.mark.parametrize('query', ['', '?cascade=true'])
def test_delete_notice_uses_ordinary_route(pair, monkeypatch, query):
    card, _ = pair
    with _delete_client(monkeypatch) as client:
        monkeypatch.setattr(routes.conversations_db, 'get_conversation', lambda *args, **kwargs: card)
        monkeypatch.setattr(routes.conversations_db, 'get_conversation_raw_snapshot', lambda *args, **kwargs: card)
        response = client.delete('/v1/conversations/visible' + query)
    assert response.status_code == 204
    assert response.content == b''
    assert response.headers['X-Omi-Delete-Outcome'] == 'tombstoned'


def test_summary_open_only_returns_the_verified_notice(pair, monkeypatch):
    card, source = pair
    paid = Mock(side_effect=AssertionError('paid work'))
    monkeypatch.setattr(routes, 'require_generated_compute', paid)
    monkeypatch.setattr(routes.v3_summary, 'prepare', paid)
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.auth.get_current_user_uid] = lambda: UID
    app.dependency_overrides[routes._reserve_reprocess_slot] = lambda: None
    monkeypatch.setattr(routes.v3_first_open, 'note', paid)
    path = '/v1/conversations/visible/summary/stream'
    with TestClient(app) as client:
        for query in ('', '?status_poll=1'):
            detail = client.get('/v1/conversations/visible' + query, headers={'X-Omi-Recording-Detail': '1'})
            assert detail.status_code == 200
            assert detail.json()['home_step'] == 'ready'
        assert client.post('/v1/conversations/visible/reprocess/stream').status_code == 409
        result = client.get(path, headers={'X-Omi-Recording-Detail': '1'})
        assert result.status_code == 200
        assert result.text == routes.v3_summary.done(card)
        source['has_content'] = True
        assert client.get(path).status_code == 404
        assert client.get('/v1/conversations/visible/transcripts').status_code == 404
    paid.assert_not_called()


def test_historical_summary_never_takes_a_marked_card(pair, monkeypatch):
    from utils.conversations import historical_summary

    card, _ = pair
    card.update(processing_tier='historical', structured={})
    admit = Mock(side_effect=AssertionError('paid work'))
    monkeypatch.setattr(historical_summary, 'admit', admit)
    with pytest.raises(HTTPException) as denied:
        historical_summary.open_summary(UID, 'visible')
    assert denied.value.status_code == 409
    admit.assert_not_called()


def test_notice_playback_requires_current_claim(pair):
    from utils.conversations.v3 import audio, planner

    card, source = pair
    start, end = card['started_at'], card['finished_at']
    source['private_cloud_sync_enabled'] = True
    source['audio_files'] = [
        {'id': 'saved', 'started_at': start, 'duration': 3, 'chunk_timestamps': [start.timestamp()]}
    ]
    card['recording_pieces'], card['audio_files'] = planner.recording_audio(
        'source', source, start, end, [(start, end)], {}
    )
    view = audio.playback_snapshot(UID, card)
    (part,) = view['_v3_playback_parts']
    assert part['recording_id'] == 'source' and part['source']['id'] == 'saved'
    assert part['intervals'] == [(0.0, min(3.0, (end - start).total_seconds()))]
    source['private_cloud_sync_enabled'] = False
    assert 'source' not in audio.playback_snapshot(UID, card)['_v3_playback_parts'][0]
    source['private_cloud_sync_enabled'] = True
    source['claims'] = []
    assert 'source' not in audio.playback_snapshot(UID, card)['_v3_playback_parts'][0]
