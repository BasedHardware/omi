"""Stale index hits and cached public links must still pass the recording visibility gate."""

import asyncio
import json
import zlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import fakeredis
import pytest
from fastapi import HTTPException, Response

from database import _client, conversations_v3, redis_db, vector_db
from models.conversation import SearchRequest
from routers import conversations as routes, integration, screen_frames, sync
from tests.unit.test_mcp_conversation_cards_dream_duplicates import UID, _Client, _Snapshot
from utils.conversations import shared_chat
from utils.mcp_server.handlers import conversations as mcp
from utils.retrieval.tool_services import conversations as ask

AT = datetime(2026, 1, 1, tzinfo=timezone.utc)
HIDDEN = ('partial', 'pending', 'erased', 'deleted-card')
IDS = [*HIDDEN, 'visible']


def _row(cid, **fields):
    text = 'visible speech' if cid in ('visible', 'intact') else 'withdrawn speech'
    segments = [dict(start=0, end=1, is_user=True, text=text)]
    if cid == 'partial':
        segments.append(dict(start=1, end=2, is_user=True, text='surviving interval'))
    return dict(
        id=cid,
        created_at=AT,
        started_at=AT,
        finished_at=AT + timedelta(seconds=10),
        status='completed',
        source='omi',
        visibility='public',
        discarded=False,
        has_photos=False,
        structured={'title': cid, 'overview': cid},
        transcript_segments_compressed=True,
        transcript_segments=zlib.compress(json.dumps(segments).encode()),
        **fields,
    )


class _ReaderStore(_Client):
    def __init__(self, rows):
        super().__init__(rows)
        self._conversations.document = self._document
        self.tombstones = set()

    def get(self, **kwargs):
        return _Snapshot({'id': UID, 'time_zone': 'UTC'}, kwargs.get('field_paths'))

    def collection(self, name):
        if name == 'account_deletions':
            return SimpleNamespace(document=lambda uid: self._document(uid, name))
        if name == 'deleted_conversations':
            return SimpleNamespace(document=lambda cid: self._document(cid, name))
        return super().collection(name)

    def _document(self, cid, collection='conversations'):
        path = f'{collection}/{cid}'
        if collection != 'account_deletions':
            path = f'users/{UID}/{path}'
        ref = SimpleNamespace(id=cid, path=path)

        def get(field_paths=None, **kwargs):
            if collection == 'conversations':
                snapshot = _Snapshot(self._rows[cid], field_paths)
            else:
                exists = collection == 'deleted_conversations' and cid in self.tombstones
                snapshot = SimpleNamespace(exists=exists, to_dict=lambda: None)
            snapshot.reference = ref
            return snapshot

        ref.get = get
        return ref

    def get_all(self, references, field_paths=None, **kwargs):
        return [ref.get(field_paths) for ref in references]


@pytest.fixture
def store(monkeypatch):
    cut = dict(conversation_id='deleted-card', start=AT, end=AT + timedelta(seconds=1))
    rows = [
        _row(
            'partial',
            recording=True,
            deleted_spans=[cut],
            claims=[dict(conversation_id='visible', start=cut['end'], end=AT + timedelta(seconds=10))],
        ),
        _row('pending', recording=True, deleted_spans=[cut], v3_pending=True),
        _row('erased', recording=True, deleted=True, v3_audio_erased=True),
        _row('deleted-card', deleted=True, v3_derived=True),
        _row('visible', v3_derived=True),
    ]
    client = _ReaderStore(rows)
    monkeypatch.setattr(_client, '_firestore_client', client)
    monkeypatch.setattr(_client, '_data_plane_firestore_client', client)
    cache = fakeredis.FakeRedis()
    for cid in IDS:
        cache.set(f'memories-visibility:{cid}', UID)
    cache.sadd(f'users:{UID}:enabled_plugins', 'app')
    monkeypatch.setattr(redis_db, 'r', cache)
    monkeypatch.setattr(vector_db, 'index', None)
    return client


def _index(**kwargs):
    return dict(items=[{'id': cid} for cid in IDS], current_page=1, total_pages=1, per_page=10)


def test_search_rechecks_stale_hits(store, monkeypatch):
    monkeypatch.setattr(routes, 'search_conversations', _index)
    monkeypatch.setattr(routes, 'pinecone_enabled', lambda: True)
    monkeypatch.setattr(vector_db, 'index', object())
    monkeypatch.setattr(routes, 'search_transcript_conversation_ids', AsyncMock(return_value=IDS))
    result = asyncio.run(routes.search_conversations_endpoint(SearchRequest(query='speech'), uid=UID))
    assert [row['id'] for row in result['items']] == ['visible']
    assert 'withdrawn speech' not in str(result)


def test_ask_omi_excludes_hidden_words_and_citations(store, monkeypatch):
    monkeypatch.setattr(ask, 'keyword_search_conversation_ids', lambda **kwargs: IDS)
    monkeypatch.setattr(ask, 'get_user_name', lambda *a, **kw: 'User')
    sources = []
    response = ask.search_conversations_text(UID, 'speech', max_transcript_segments=-1, source_sink=sources)
    assert 'visible speech' in response
    assert [item['source_id'] for item in sources] == ['visible']
    assert 'withdrawn speech' not in response


def test_mcp_projects_visibility_on_search_and_detail(store, monkeypatch):
    page = mcp.get_conversations(UID, {'limit': 10})
    assert [item['id'] for item in page['conversations']] == ['visible']
    monkeypatch.setattr(mcp, 'resolve_mcp_conversation_search_ids', lambda *a, **kw: IDS)
    hits = mcp.search_conversations_core(UID, 'speech', limit=10, start_dt=None, end_dt=None)
    assert [item['id'] for item in hits] == ['visible']
    for cid in HIDDEN:
        assert mcp.fetch_conversation_for_detail(UID, cid) is None
    assert mcp.fetch_conversation_for_detail(UID, 'visible')['transcript_segments'][0]['text'] == 'visible speech'


def test_authorized_integration_only_receives_surviving_card(store, monkeypatch):
    app = {'id': 'app', 'external_integration': {'actions': [{'action': 'read_conversations'}]}}
    monkeypatch.setattr(integration.apps_utils, 'get_api_key_by_hash_db', lambda app_id, key: {'id': app_id})
    monkeypatch.setattr(integration.apps_db, 'get_app_by_id_db', lambda app_id: app)
    monkeypatch.setattr(integration, 'search_conversations', _index)
    result = integration.search_conversations_via_integration(
        None, 'app', UID, SearchRequest(query='speech'), max_transcript_segments=-1, authorization='Bearer synthetic'
    )
    assert [item['id'] for item in result['conversations']] == ['visible']
    assert result['conversations'][0]['transcript_segments'][0]['text'] == 'visible speech'
    assert 'withdrawn speech' not in str(result)


def test_cached_public_owner_cannot_reopen_recordings_or_deleted_cards(store):
    assert routes.get_shared_conversation_by_id('visible', Response()).id == 'visible'
    resolved = shared_chat.resolve_shared_public_conversation('visible')
    assert resolved.conversation['transcript_segments'][0]['text'] == 'visible speech'
    for cid in HIDDEN:
        with pytest.raises(HTTPException) as error:
            routes.get_shared_conversation_by_id(cid, Response())
        assert error.value.status_code == 404
        with pytest.raises(shared_chat.SharedConversationUnavailable):
            shared_chat.resolve_shared_public_conversation(cid)


def test_public_tombstone_revokes_a_still_present_card(store):
    store.tombstones.add('visible')
    with pytest.raises(HTTPException) as error:
        routes.get_shared_conversation_by_id('visible', Response())
    assert error.value.status_code == 404
    with pytest.raises(shared_chat.SharedConversationUnavailable):
        shared_chat.resolve_shared_public_conversation('visible')


def test_ask_literal_search_rechecks_exact_reference(store):
    for cid in IDS:
        sources = []
        result = ask.search_conversations_text(
            UID, f'conversation:{cid}', transcript_query='speech', source_sink=sources
        )
        assert not result.startswith('Error:')
        assert 'withdrawn speech' not in result
        if cid == 'visible':
            assert 'visible speech' in result
            assert [item['source_id'] for item in sources] == ['visible']
        else:
            assert not sources


@pytest.mark.parametrize('surface', ['link', 'screenshots', 'chat'])
def test_public_reader_rechecks_recording_after_owner_discovery(store, monkeypatch, surface):
    # A shared legacy conversation can become a hidden backfill source between the reads.
    donor = _row('donor')
    assert conversations_v3.backfill_legacy_source(donor)
    store._rows['donor'] = donor
    redis_db.store_conversation_to_uid('donor', UID)
    discover = redis_db.get_conversation_uid

    def convert_after_discovery(cid):
        uid = discover(cid)
        assert uid == UID
        donor.update(conversations_v3.backfill_conversion({'_v3_backfill_run': 'synthetic'}))
        return uid

    monkeypatch.setattr(redis_db, 'get_conversation_uid', convert_after_discovery)
    if surface == 'link':
        with pytest.raises(HTTPException) as error:
            routes.get_shared_conversation_by_id('donor', Response())
        assert error.value.status_code == 404
    elif surface == 'screenshots':
        assert screen_frames.get_shared_conversation_screenshots('donor') is screen_frames.EMPTY_FRAME_SET
    else:
        with pytest.raises(shared_chat.SharedConversationUnavailable):
            shared_chat.resolve_shared_public_conversation('donor')
    assert donor['recording']


def test_finalize_retry_does_not_return_or_reprocess_a_reduced_source(store):
    store._rows['intact'] = _row('intact', recording=True)
    assert routes.finalize_conversation('intact', uid=UID).conversation.id == 'intact'
    for cid in HIDDEN:
        with pytest.raises(HTTPException) as error:
            routes.finalize_conversation(cid, uid=UID)
        assert error.value.status_code == 404


def test_finalize_retry_respects_claim_deletion_before_span_is_written(store):
    store._rows['partial'].pop('deleted_spans')
    store.tombstones.add('visible')
    with pytest.raises(HTTPException) as error:
        routes.finalize_conversation('partial', uid=UID)
    assert error.value.status_code == 404


@pytest.mark.parametrize('status', ['in_progress', 'completed'])
def test_healthy_pending(store, status):
    store._rows['intact'] = _row('intact', recording=True, v3_pending=True)
    store._rows['intact']['status'] = status
    if status == 'in_progress':
        assert routes._get_valid_conversation_by_id(UID, 'intact', allow_recording=True)['status'] == 'in_progress'
    else:
        assert routes.finalize_conversation('intact', uid=UID).conversation.id == 'intact'


@pytest.mark.parametrize('endpoint', ['urls', 'download', 'precache'])
def test_block_raw_source(store, endpoint):
    store._rows['partial']['audio_files'] = [dict(id='raw', chunk_timestamps=[12])]
    with pytest.raises(HTTPException) as e:
        if endpoint == 'urls':
            sync.get_audio_signed_urls_endpoint('partial', uid=UID)
        if endpoint == 'download':
            sync.download_audio_file_endpoint('partial', 'raw', request=None, uid=UID)
        if endpoint == 'precache':
            sync.precache_conversation_audio_endpoint('partial', uid=UID)
    assert e.value.status_code == 404
