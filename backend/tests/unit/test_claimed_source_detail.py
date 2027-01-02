"""Owner detail and the public link read the card's content through its own claim."""

import json
import zlib
from datetime import timedelta

import pytest
from fastapi import HTTPException, Response

from database import conversation_tombstones
from models.conversation import SearchRequest
from routers import conversations as routes, integration
from services.users import data_export
from services.users.export_audio import ExportAudio
from tests.unit.test_pre_pairing_quarantine_export import _doc, export_env
from tests.unit.test_recording_reader_visibility import AT, UID, _row, store
from utils.conversations import media_disclosure
from utils.support import dsar_export


def detail():
    return routes.get_conversation_by_id('visible', None, None, UID)


def shared():
    return routes.get_shared_conversation_by_id('visible', Response()).model_dump()


@pytest.fixture
def source(store):
    store._rows['visible']['v3_recording_ids'] = ['source']
    claim = dict(conversation_id='visible', start=AT, end=AT + timedelta(seconds=10))
    row = _row('source', recording=False, claims=[claim], audio_files=[{'id': 'source-only-file'}])
    row['structured'] = {'title': 'source-only-title', 'overview': 'source-only-summary'}
    store._rows['source'] = row
    return row


def test_only_card_readers_accept_visible_source(store, source):
    for read in detail, shared:
        shown = str(read())
        assert 'visible speech' in shown
        assert 'withdrawn speech' not in shown and 'source-only' not in shown
    card = routes.conversations_db.get_conversation(UID, 'visible')
    assert media_disclosure.project_card(UID, 'visible', card) is None
    assert media_disclosure.read_card(UID, 'visible', card, owner=True).view is None
    original = routes.get_conversation_by_id('source', None, None, UID)
    assert original['id'] == 'source' and 'visible speech' not in str(original)
    store._rows['visible']['visibility'] = 'private'
    with pytest.raises(HTTPException) as denied:
        shared()
    assert denied.value.status_code == 404


def test_claim_is_checked_per_card_even_with_the_same_source_cache(store, source):
    card = routes.conversations_db.get_conversation(UID, 'visible')
    page = ({'source': ({**source, 'updated_at': AT}, False)}, {}, {})
    for cid in ('visible', 'other', 'visible'):
        result = media_disclosure.read_card(
            UID, cid, {**card, 'id': cid}, page=page, owner=True, allow_claimed_sources=True
        )
        assert (result.view is not None) == (cid == 'visible')


@pytest.mark.parametrize('hidden', [False, True])
def test_only_retained_card_lines_are_shown(store, source, hidden):
    lines = [
        dict(start=0, end=1, is_user=True, text='first line'),
        dict(start=3, end=4, is_user=True, text='last line'),
    ]
    store._rows['visible']['transcript_segments'] = zlib.compress(json.dumps(lines).encode())
    source.update(recording=hidden, deleted_spans=[dict(start=AT, end=AT + timedelta(seconds=2))])
    for read in detail, shared:
        shown = str(read())
        assert 'last line' in shown and 'first line' not in shown
        assert 'withdrawn speech' not in shown and 'source-only' not in shown


@pytest.mark.parametrize(
    'case',
    [
        'unclaimed',
        'malformed',
        'other_card',
        'other_owner',
        'card_marker',
        'source_marker',
        'erased',
        'locked',
        'purge',
        'transferred',
        'covered',
        'merged_without_claim',
    ],
)
def test_both_card_reads_require_a_live_claim(store, source, case):
    if case == 'card_marker':
        store.tombstones.add('visible')
    elif case == 'source_marker':
        store.tombstones.add('source')
    elif case == 'merged_without_claim':
        store._rows['visible']['v3_recording_ids'] = ['donor']
        store._rows['donor'] = _row(
            'donor', recording=True, deleted=True, sync_merged_into='source', claims=source['claims']
        )
        source['sync_merged_from'] = ['donor']
        assert 'visible speech' in str(detail()) and 'visible speech' in str(shared())
        source['claims'] = []
    else:
        source.update(
            {
                'unclaimed': dict(claims=[]),
                'malformed': dict(claims=[{'conversation_id': 'visible'}]),
                'other_card': dict(claims=[{**source['claims'][0], 'conversation_id': 'other'}]),
                'other_owner': dict(owner_uid='other'),
                'erased': dict(v3_audio_erased=True),
                'locked': dict(is_locked=True),
                'purge': dict(v3_audio_purge_pending=True),
                'transferred': dict(v3_claims_transferred_to='other'),
                'covered': dict(deleted_spans=source['claims']),
            }[case]
        )
    for read in detail, shared:
        with pytest.raises(HTTPException) as denied:
            read()
        assert denied.value.status_code == 404


def test_connected_app_keeps_strict_projection(source, monkeypatch):
    app = {'id': 'app', 'external_integration': {'actions': [{'action': 'read_conversations'}]}}
    monkeypatch.setattr(integration.apps_utils, 'get_api_key_by_hash_db', lambda app_id, key: {'id': app_id})
    monkeypatch.setattr(integration.apps_utils, 'get_app_by_id_db', lambda app_id: app)
    monkeypatch.setattr(integration.apps_utils, 'get_available_app_by_id', lambda app_id, uid, *, fresh: app)
    hits = dict(items=[{'id': 'visible'}], current_page=1, total_pages=1, per_page=10)
    monkeypatch.setattr(integration, 'search_conversations', lambda **kwargs: hits)
    monkeypatch.setattr(integration, 'check_rate_limit_inline', lambda *_args, **_kwargs: None)
    for hidden in (False, True):
        source['recording'] = hidden
        result = integration.search_conversations_via_integration(
            None,
            'app',
            UID,
            SearchRequest(query='speech'),
            max_transcript_segments=-1,
            authorization='Bearer synthetic',
        )
        assert [item['id'] for item in result['conversations']] == (['visible'] if hidden else [])


def test_export_keeps_strict_projection(export_env, monkeypatch):
    monkeypatch.setattr(conversation_tombstones, 'is_deleted', lambda uid, cid: False)
    card = _doc('card', started_at=AT, quarantined=False)
    card['v3_recording_ids'] = ['source']
    claim = dict(conversation_id='card', start=AT, end=card['finished_at'])
    row = dict(card, id='source', v3_derived=False, v3_recording_ids=[], claims=[claim])
    export_env(AT - timedelta(days=1), {'card': card, 'source': row}, [card, row])
    app = json.loads(''.join(data_export.iter_user_data_export('owner-synth')))
    audio = ExportAudio()
    support = json.loads(''.join(dsar_export._export_chunks('owner-synth', audio=audio)))
    assert app['conversations'] == support['conversations']
    assert [item['id'] for item in app['conversations']] == ['source']
    assert not audio.allowed()
