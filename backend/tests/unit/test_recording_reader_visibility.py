"""Stale index hits and cached public links must still pass the recording visibility gate."""

import asyncio
import json
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import fakeredis
import pytest
from fastapi import FastAPI, HTTPException, Response
from fastapi.testclient import TestClient
from firebase_admin.auth import UserNotFoundError
from firebase_admin.exceptions import UnavailableError as FirebaseUnavailable
from google.api_core.exceptions import ServiceUnavailable

from database import _client, conversation_tombstones, conversations_v3, redis_db, sync_capture_clock, vector_db
from database import transcript_multipart, transcript_pointer
from models.conversation import SearchRequest
from routers import conversations as routes, integration, screen_frames, sync
from tests.unit.test_mcp_conversation_cards_dream_duplicates import UID, _Client, _Snapshot
from utils.conversations import media_disclosure, pre_pairing_quarantine as policy, retry_unreadable, shared_chat
from utils.llm.gateway_error_contract import RETRYABLE_CONVERSATION_PROCESSING_ERROR_DETAIL
from utils.metrics import OMI_FALLBACK_TOTAL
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
        self.moved = {}  # the markers a merge wrote, with the conversation it moved the words to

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
                if cid in self._rows:
                    snapshot = _Snapshot({'id': cid, **self._rows[cid]}, field_paths)
                    if 'id' not in self._rows[cid]:
                        snapshot._data.pop('id', None)
                else:
                    snapshot = SimpleNamespace(exists=False, to_dict=lambda: None)
            else:
                exists = collection == 'deleted_conversations' and cid in self.tombstones
                marker = {'sync_merged_into': self.moved[cid]} if cid in self.moved else None
                snapshot = SimpleNamespace(id=cid, exists=exists, to_dict=lambda: marker)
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
    monkeypatch.setattr(redis_db, 'r', cache)
    redis_db.enable_app(UID, 'app', access={'action:read_conversations'})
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
    monkeypatch.setattr(mcp.media_disclosure, 'has_markers', lambda *a, **kw: False)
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
    monkeypatch.setattr(integration.apps_utils, 'get_app_by_id_db', lambda app_id: app)
    monkeypatch.setattr(integration.apps_utils, 'get_available_app_by_id', lambda app_id, uid, *, fresh: app)
    monkeypatch.setattr(integration, 'search_conversations', _index)
    monkeypatch.setattr(integration, 'check_rate_limit_inline', lambda *_args, **_kwargs: None)
    result = integration.search_conversations_via_integration(
        None, 'app', UID, SearchRequest(query='speech'), max_transcript_segments=1000, authorization='Bearer synthetic'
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


@pytest.fixture
def counted(monkeypatch):
    seen = Mock()
    monkeypatch.setattr(retry_unreadable, 'record_fallback', seen)
    return seen


@pytest.mark.parametrize('read', ['finalize', 'finalization'])
def test_a_failed_claim_check_asks_for_a_retry(store, counted, monkeypatch, read):
    store._rows['partial'].pop('deleted_spans')
    known = conversation_tombstones.is_deleted

    def deleted(uid, cid):
        if cid == 'visible':
            raise TimeoutError
        return known(uid, cid)

    monkeypatch.setattr(conversation_tombstones, 'is_deleted', deleted)
    with pytest.raises(HTTPException) as error:
        if read == 'finalize':
            routes.finalize_conversation('partial', uid=UID)
        else:
            routes.get_conversation_finalization_status('partial', uid=UID)
    assert error.value.status_code == 503 and error.value.headers['Retry-After'] == '2'
    assert counted.call_args.kwargs['from_mode'] == 'recording_claims'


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


@pytest.mark.parametrize('endpoint', ['precache', 'urls', 'download'])
@pytest.mark.parametrize(
    'reason', ['tombstone', 'record_audio_removal_pending', 'before_pairing', 'no_anchor', 'denied']
)
def test_no_audio_work_after_revocation(store, monkeypatch, reason, endpoint):
    row = store._rows['visible']
    row['audio_files'] = [{'id': 'sample'}]
    if reason == 'tombstone':
        store.tombstones.add('visible')
    elif reason == 'denied':
        row.update(record_lane_owner='batch_live_v1', private_cloud_sync_enabled=False)
    elif reason in {'before_pairing', 'no_anchor'}:
        row.update(capture_time_trust='untrusted', v3_derived=False)
        monkeypatch.setattr(
            policy, 'resolve_pairing_anchor', lambda *a, **kw: None if reason == 'no_anchor' else AT + timedelta(days=1)
        )
    else:
        row[reason] = True
    for name in ('precache_audio_files', 'get_audio_signed_urls', 'download_audio_file_response'):
        monkeypatch.setattr(sync.sync_playback, name, lambda *a, **kw: pytest.fail('blocked playback was dispatched'))
    with pytest.raises(HTTPException) as error:
        if endpoint == 'urls':
            sync.get_audio_signed_urls_endpoint('visible', uid=UID)
        elif endpoint == 'precache':
            sync.precache_conversation_audio_endpoint('visible', uid=UID)
        else:
            sync.download_audio_file_endpoint('visible', 'sample', request=None, uid=UID)
    assert error.value.status_code == 404


def test_unstamped_pre_pairing_row_is_hidden_on_shared_surfaces(store, monkeypatch):
    row = store._rows['visible']
    row.update(capture_time_trust='untrusted', v3_derived=False)
    monkeypatch.setattr(policy, 'resolve_pairing_anchor', lambda *a, **kw: AT + timedelta(days=1))
    with pytest.raises(HTTPException) as error:
        routes.get_shared_conversation_by_id('visible', Response())
    assert error.value.status_code == 404
    with pytest.raises(shared_chat.SharedConversationUnavailable):
        shared_chat.resolve_shared_public_conversation('visible')
    assert screen_frames.get_shared_conversation_screenshots('visible') is screen_frames.EMPTY_FRAME_SET

    monkeypatch.setattr(policy, 'resolve_pairing_anchor', lambda *a, **kw: AT - timedelta(days=1))
    assert routes.get_shared_conversation_by_id('visible', Response()).id == 'visible'
    assert shared_chat.resolve_shared_public_conversation('visible').conversation['transcript_segments']


def test_audio_lookup_uncertain_deletion_stops_before_playback(store, monkeypatch):
    def unavailable(uid, cid):
        raise TimeoutError

    monkeypatch.setattr(conversation_tombstones, 'is_deleted', unavailable)
    monkeypatch.setattr(sync.sync_playback, 'get_audio_signed_urls', lambda *a, **kw: pytest.fail('unexpected signing'))
    with pytest.raises(HTTPException) as error:
        sync.get_audio_signed_urls_endpoint('visible', uid=UID)
    assert error.value.status_code == 404


def test_visible_audio_round_trip_and_ambiguous_status(store, monkeypatch):
    monkeypatch.setenv("OMI_ENV_STAGE", "offline")
    row = store._rows['visible']
    row.update(capture_time_trust='untrusted', audio_files=[{'id': 'sample', 'chunk_timestamps': [1.0]}])
    data = bytes(range(128)) * 10
    reads = []

    def read(uid, cid, timestamps, **kwargs):
        reads.append((uid, cid, timestamps))
        return data

    app = FastAPI()
    app.include_router(sync.router)
    app.dependency_overrides[sync.auth.get_current_user_uid] = lambda: UID
    monkeypatch.setattr(sync.sync_playback, 'download_audio_chunks_and_merge', read)
    monkeypatch.setattr(policy, 'resolve_pairing_anchor', lambda *a, **kw: AT - timedelta(hours=1))
    path = '/v1/sync/audio/visible/sample?format=pcm'
    with TestClient(app) as client:
        result = client.get(path)
        assert result.status_code == 200
        assert result.content == data
        partial = client.get(path, headers={'Range': 'bytes=32-95'})
        assert partial.status_code == 206
        assert partial.content == data[32:96]
        monkeypatch.setattr(policy, 'resolve_pairing_anchor', lambda *a, **kw: None)
        assert client.get(path).status_code == 404
    assert reads == [(UID, 'visible', [1.0])] * 2


@pytest.mark.parametrize('redirect', [False, True])
@pytest.mark.parametrize('age_hours', [1, -1, None])
def test_detail_checks_capture_eligibility_after_redirect(store, monkeypatch, redirect, age_hours):
    row = store._rows['visible']
    row.update(capture_time_trust='untrusted', v3_derived=False)
    anchor = AT + timedelta(hours=age_hours) if age_hours is not None else None
    monkeypatch.setattr(policy, 'resolve_pairing_anchor', lambda *a, **kw: anchor)
    cid = 'visible'
    if redirect:
        cid = 'donor'
        store._rows[cid] = _row(cid, deleted=True, sync_merged_into='visible')
        monkeypatch.setattr(routes.conversations_db, 'get_sync_redirected_conversation', lambda *a, **kw: row)
    if age_hours == -1:
        assert routes._get_valid_conversation_by_id(UID, cid, follow_sync_bridge=True)['id'] == 'visible'
    else:
        with pytest.raises(HTTPException) as error:
            routes._get_valid_conversation_by_id(UID, cid, follow_sync_bridge=True)
        assert error.value.status_code == 404


@pytest.mark.parametrize('redirect', [False, True])
@pytest.mark.parametrize('marker', ['live', 'deleted', 'unknown'])
def test_detail_checks_resolved_deletion_intent_before_enrichment(store, monkeypatch, redirect, marker):
    cid = 'visible'
    if redirect:
        cid = 'donor'
        store._rows[cid] = _row(cid, deleted=True, sync_merged_into='visible')
        monkeypatch.setattr(
            routes.conversations_db, 'get_sync_redirected_conversation', lambda *a, **kw: store._rows['visible']
        )
    checked = []

    def deletion(uid, key):
        checked.append((uid, key))
        if marker == 'unknown':
            raise TimeoutError
        return marker == 'deleted'

    monkeypatch.setattr(conversation_tombstones, 'is_deleted', deletion)
    if marker == 'live':
        assert routes._get_valid_conversation_by_id(UID, cid, follow_sync_bridge=True)['id'] == 'visible'
    else:
        monkeypatch.setattr(
            routes, '_enrich_deferred_conversation', lambda *a, **kw: pytest.fail('unexpected enrichment')
        )
        with pytest.raises(HTTPException) as error:
            routes.get_conversation_by_id(cid, source=None, uid=UID)
        assert error.value.status_code == (503 if marker == 'unknown' else 404)
    assert checked == [(UID, 'visible')]


@pytest.fixture
def account_date(store, monkeypatch):
    """An old capture whose owner has no pairing date, so Firebase Auth decides."""
    store._rows['visible'].update(capture_time_trust='untrusted', v3_derived=False)
    ask = Mock(return_value=(AT - timedelta(days=1)).timestamp())
    monkeypatch.setattr(sync_capture_clock, 'account_created_at', ask)
    return ask


@pytest.mark.parametrize(
    'failure, part',
    [
        ('firebase_auth', 'account_date'),
        ('owner_document', 'conversation_visibility'),
        ('deletion_marker', 'conversation_visibility'),
        ('card_sources', 'card_sources'),
    ],
)
def test_a_failed_read_asks_the_app_to_retry_and_never_says_not_found(
    store, account_date, counted, monkeypatch, failure, part
):
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.auth.get_current_user_uid] = lambda: UID
    failed = Mock(side_effect=ServiceUnavailable('synthetic'))
    with TestClient(app) as http:
        assert http.get('/v1/conversations/visible').status_code == 200
        if failure == 'firebase_auth':
            account_date.side_effect = FirebaseUnavailable('synthetic')
        elif failure == 'owner_document':
            monkeypatch.setattr(store, 'get', failed)
        elif failure == 'deletion_marker':
            monkeypatch.setattr(conversation_tombstones, 'is_deleted', failed)
        else:
            store._rows['visible']['v3_recording_ids'] = ['partial']
            monkeypatch.setattr(store, 'get_all', failed)
        answer = http.get('/v1/conversations/visible')
    assert answer.status_code == 503 and answer.headers['Retry-After'] == '2'
    assert answer.json() == {'detail': RETRYABLE_CONVERSATION_PROCESSING_ERROR_DETAIL}
    counted.assert_called_once()
    assert counted.call_args.kwargs['from_mode'] == part
    assert UID not in str(counted.call_args) and 'visible' not in counted.call_args.kwargs.values()


@pytest.mark.parametrize(
    'failure, part',
    [
        ('firebase_auth', 'account_date'),
        ('first_marker_read', 'conversation_visibility'),
        ('second_marker_read', 'conversation_visibility'),
        ('conversation', 'conversation'),
        ('card_sources', 'card_sources'),
    ],
)
def test_a_shared_link_asks_for_a_retry_when_a_read_fails(store, account_date, counted, monkeypatch, failure, part):
    assert routes.get_shared_conversation_by_id('visible', Response()).id == 'visible'
    failed = Mock(side_effect=ServiceUnavailable('synthetic'))
    if failure == 'firebase_auth':
        account_date.side_effect = FirebaseUnavailable('synthetic')
    elif failure == 'first_marker_read':
        monkeypatch.setattr(conversation_tombstones, 'is_deleted', failed)
    elif failure == 'second_marker_read':
        monkeypatch.setattr(routes, 'deleted_ids', Mock(side_effect=routes.ConversationMarkersUnavailable))
    elif failure == 'conversation':
        monkeypatch.setattr(routes.conversations_db, 'get_conversation', failed)
    else:
        store._rows['visible']['v3_recording_ids'] = ['partial']
        monkeypatch.setattr(media_disclosure, '_load', failed)
    with pytest.raises(HTTPException) as error:
        routes.get_shared_conversation_by_id('visible', Response())
    assert error.value.status_code == 503 and error.value.headers['Retry-After'] == '2'
    counted.assert_called_once()
    assert counted.call_args.kwargs['from_mode'] == part


@pytest.mark.parametrize('case', ['no_user', 'no_date', 'account_is_newer', 'raw_recording'])
def test_an_answer_that_hides_the_conversation_is_still_not_found(store, account_date, counted, case):
    if case == 'no_user':
        account_date.side_effect = UserNotFoundError('synthetic')
    elif case == 'no_date':
        account_date.side_effect = ValueError
    elif case == 'account_is_newer':
        account_date.return_value = (AT + timedelta(days=1)).timestamp()
    else:
        store._rows['visible']['recording'] = True
        account_date.side_effect = FirebaseUnavailable('synthetic')
    with pytest.raises(HTTPException) as error:
        routes._get_valid_conversation_by_id(UID, 'visible', follow_sync_bridge=True)
    assert error.value.status_code == 404
    counted.assert_not_called()


def test_only_a_strict_reader_sees_that_the_account_date_is_unreadable(store, account_date):
    account_date.side_effect = FirebaseUnavailable('synthetic')
    row = store._rows['visible']
    assert policy.resolve_pairing_anchor(UID, recordings=[row]) is None
    assert media_disclosure.is_visible(UID, 'visible', row) is False
    with pytest.raises(policy.AccountDateUnavailable):
        media_disclosure.is_visible(UID, 'visible', row, strict=True)


@pytest.mark.parametrize(
    'reason',
    [
        'ordinary',
        'separate',
        'overlap',
        'unclaimed',
        'deleted',
        'erased',
        'missing',
        'unknown',
        'source_marker',
        'claim_marker',
        'quarantined',
    ],
)
def test_shared_and_owner_views_require_live_reciprocal_sources(store, monkeypatch, reason):
    row = store._rows['visible']
    row['v3_recording_ids'] = ['source']
    claims = [{'conversation_id': 'visible', 'start': AT, 'end': AT + timedelta(seconds=10)}]
    source = _row('source', recording=True, claims=claims)
    store._rows['source'] = source
    if reason in ('separate', 'overlap'):
        source['deleted_spans'] = [
            {
                'conversation_id': 'past',
                'start': AT - timedelta(seconds=2),
                'end': AT + timedelta(seconds=int(reason == 'overlap')),
            }
        ]
    elif reason == 'unclaimed':
        claims.clear()
    elif reason == 'deleted':
        source['deleted'] = True
        claims.clear()
    elif reason == 'erased':
        source['v3_audio_erased'] = True
    elif reason == 'source_marker':
        store.tombstones.add('source')
    elif reason == 'claim_marker':
        claims.append({'conversation_id': 'second', 'start': AT - timedelta(seconds=4), 'end': AT})
        store.tombstones.add('second')
    elif reason == 'quarantined':
        source['pre_pairing_quarantined'] = True

    calls = []
    read = store.get_all

    def masked(refs, field_paths, **kwargs):
        if any(ref.path.endswith('/source') for ref in refs):
            assert not set(field_paths).intersection({'transcript_segments', 'audio_files', 'structured'})
            calls.append(len(refs))
            if reason == 'unknown':
                raise TimeoutError
            if reason == 'missing':
                return []
        return read(refs, field_paths, **kwargs)

    monkeypatch.setattr(store, 'get_all', masked)
    refused = 503 if reason in ('missing', 'unknown') else 404  # the read failed or came back incomplete
    if reason in ('ordinary', 'separate', 'claim_marker'):
        assert routes._get_valid_conversation_by_id(UID, 'visible', follow_sync_bridge=True)['id'] == 'visible'
        assert routes.get_shared_conversation_by_id('visible', Response()).id == 'visible'
        assert shared_chat.resolve_shared_public_conversation('visible').conversation['transcript_segments']
    else:
        if reason == 'unclaimed':
            owner = routes._get_valid_conversation_by_id(UID, 'visible', follow_sync_bridge=True)
            assert owner['transcript_segments'][0]['text'] == 'visible speech'
            assert not owner.get('audio_files')
        else:
            with pytest.raises(HTTPException) as err:
                routes._get_valid_conversation_by_id(UID, 'visible', follow_sync_bridge=True)
            assert err.value.status_code == refused
        with pytest.raises(HTTPException) as err:
            routes.get_shared_conversation_by_id('visible', Response())
        assert err.value.status_code == refused
        # An incomplete batch or a timeout is retryable in public chat too.
        error = media_disclosure.CardUnreadable if refused == 503 else shared_chat.SharedConversationUnavailable
        with pytest.raises(error):
            shared_chat.resolve_shared_public_conversation('visible')
    assert calls == [2, 2, 2]


@pytest.mark.parametrize(
    'read',
    [routes.get_conversation_photos, routes.get_conversation_transcripts_by_models, routes.get_conversation_analytics],
)
def test_detail_readers_require_visible_source_before_enrichment(store, monkeypatch, read):
    store.tombstones.add('visible')

    def unexpected(*args, **kwargs):
        pytest.fail('supplemental data loaded before visibility check')

    monkeypatch.setattr(routes.conversations_db, 'get_conversation_photos', unexpected)
    monkeypatch.setattr(routes.conversations_db, 'get_conversation_transcripts_by_model', unexpected)
    monkeypatch.setattr(routes, 'deserialize_conversation', unexpected)
    with pytest.raises(HTTPException) as error:
        read('visible', uid=UID)
    assert error.value.status_code == 404


@pytest.mark.parametrize(
    'case, status',
    [
        ('unreadable', 503),
        ('no-summary', 503),
        ('temporary', 500),
        ('deleted', 404),
        ('marked', 404),
        ('not-owned', 404),
        ('locked', 402),
        ('quarantined', 404),
        ('discarded', 404),
        ('hidden', 404),
        ('source', 404),
    ],
)
def test_detail_transcript_read_failure(store, monkeypatch, case, status):
    row = store._rows['visible']
    row['structured'] = {
        'title': 'Original',
        'overview': 'Window garden',
        'action_items': [{'description': 'Buy basil'}],
    }
    query = ''
    reader = UID
    if case in ('unreadable', 'no-summary'):
        row['user_title'] = 'Herb beds'
        if case == 'no-summary':
            row['structured'] = {'title': '', 'overview': ''}
    elif case == 'not-owned':
        reader = 'other-owner'
        other = _ReaderStore([])
        monkeypatch.setattr(store, 'document', lambda uid: other if uid == reader else store)
    elif case == 'quarantined':
        row['pre_pairing_quarantined'] = True
    elif case == 'discarded':
        row['discarded'] = True
        query = '?include_discarded=false'
    elif case == 'hidden':
        row['sync_bridge_pending'] = {'expires_at': 4102444800}
    elif case == 'source':
        row['source'] = 'phone'
        query = '?source=omi'
    row['transcript_segments'] = {'format': transcript_multipart.FORMAT, 'parts': []}
    if case == 'temporary':
        monkeypatch.setattr(
            transcript_pointer, 'resolve_pointer', Mock(side_effect=transcript_pointer.MultipartPointerReadExpired())
        )
    elif case == 'deleted':
        row['deleted'] = True
    elif case == 'marked':
        store.tombstones.add('visible')
    elif case == 'locked':
        row['is_locked'] = True
        monkeypatch.setattr(routes.paid_lock_recovery, 'heal_conversations', lambda *args: None)

    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.auth.get_current_user_uid] = lambda: reader
    with TestClient(app, raise_server_exceptions=False) as http:
        url = '/v1/conversations/visible' + query
        answer = http.get(url, headers={'X-Omi-Transcript-Preview': '1'})
        if status == 503:
            legacy = http.get(url)
            assert legacy.status_code == 503
            assert legacy.json() == {'detail': 'transcript_unavailable'}
            row['transcript_segments'] = _row('visible')['transcript_segments']
            normal = http.get(url)
    assert answer.status_code == status
    if status == 503:
        assert normal.status_code == 200
        assert answer.headers.get('cache-control') == 'no-store'
        fields = (
            'id',
            'created_at',
            'started_at',
            'finished_at',
            'source',
            'status',
            'discarded',
            'structured',
            'apps_results',
        )
        expected = {key: normal.json()[key] for key in fields}
        assert answer.json() == {
            'detail': 'transcript_unavailable',
            'conversation': {**expected, 'transcript_unavailable': True},
        }
        assert expected['structured']['title'] == 'Herb beds'
        if case == 'unreadable':
            assert expected['structured']['action_items'][0]['description'] == 'Buy basil'
        else:
            assert not expected['structured']['overview']
    elif status == 404:
        assert answer.json() == {'detail': 'Conversation not found'}
    elif status == 402:
        assert answer.json() == {'detail': 'A paid plan is required to access this conversation.'}
    else:
        assert 'transcript_unavailable' not in answer.text


_PREVIEW_CASES = (
    Path(__file__).resolve().parents[3]
    / 'backend-go/internal/adapters/conversationviews/testdata/transcript_preview.json'
)


@pytest.mark.parametrize('case', json.loads(_PREVIEW_CASES.read_text()), ids=lambda case: case['name'])
def test_detail_preview_disclosure(store, case):
    row = store._rows['visible']
    row.update(case['card'])
    row['structured'] = {
        'title': 'Herb beds',
        'overview': 'Window garden',
        'action_items': [{'description': 'Buy basil'}],
    }
    row['transcript_segments'] = {'format': transcript_multipart.FORMAT, 'parts': []}
    store._rows.update({cid: dict(id=cid, **doc) for cid, doc in case['docs'].items()})
    store.tombstones.update(case['markers'])
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.auth.get_current_user_uid] = lambda: UID
    shown = OMI_FALLBACK_TOTAL.labels(
        component='conversations_v3',
        from_mode='detail_transcript',
        to_mode='detail_summary_only',
        reason='transcript_unreadable',
        outcome='degraded',
    )
    before = shown._value.get()
    with TestClient(app) as http:
        url = '/v1/conversations/visible'
        answer = http.get(url, headers={'X-Omi-Transcript-Preview': '1'})
        legacy = http.get(url)
    # Only an answer that shows the summary without its transcript counts.
    assert shown._value.get() - before == (1 if case['preview'] else 0)
    assert answer.status_code == 503
    assert answer.json()['detail'] == 'transcript_unavailable'
    if case['preview']:
        assert answer.headers['cache-control'] == 'no-store'
        note = answer.json()['conversation']['structured']
        assert note['title'] == 'Herb beds'
        assert note['overview'] == 'Window garden'
        assert note['action_items'][0]['description'] == 'Buy basil'
    else:
        assert answer.json() == {'detail': 'transcript_unavailable'}
    assert legacy.status_code == 503
    assert legacy.json() == {'detail': 'transcript_unavailable'}
