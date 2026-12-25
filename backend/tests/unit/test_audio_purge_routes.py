"""Verify synchronous DELETE routes delegate only their replayable GCS work."""

import json
from contextvars import Context
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import Forbidden

from database import legal_holds as holds
from routers import conversations, developer
from services import conversation_frame_evidence
from tests.unit.test_audio_purge_gate import Clock, GATE, KIND, UID, blob, db, excluded, write
from utils.other import storage
from utils.other.account_gate_app import register_account_gate_handlers
from utils.screen_frames import store as screen_frames


@pytest.fixture(params=['non-cascade', 'developer'])
def endpoint(request, db, monkeypatch):
    dev = request.param == 'developer'
    app = FastAPI()
    register_account_gate_handlers(app)
    app.include_router(developer.router if dev else conversations.router)
    if dev:
        app.dependency_overrides[developer.get_auth_for_conversation_delete] = lambda: developer.ApiKeyAuth(
            uid=UID, scopes=['conversations:write']
        )
    else:
        app.dependency_overrides[conversations.auth.get_current_user_uid] = lambda: UID
    path = '/v1/dev/user/conversations/c' if dev else '/v1/conversations/c?cascade=false'

    row = {'id': 'c', 'sync_merged_from': ['donor']}
    monkeypatch.setattr(conversations.conversations_db, 'get_conversation', Mock(return_value=row))
    monkeypatch.setattr(conversations.conversations_db, 'get_conversation_raw_snapshot', Mock(return_value=row))
    monkeypatch.setattr(conversations.conversation_tombstones, 'is_deleted', Mock(return_value=False))
    monkeypatch.setattr(conversations.conversation_tombstones, 'record_deletion', Mock())
    monkeypatch.setattr(conversations, 'record_product_event', Mock())
    for name in ('delete_vector', 'delete_transcript_chunk_vectors'):
        monkeypatch.setattr(developer.vector_db if dev else conversations, name, Mock())
    monkeypatch.setattr(
        conversation_frame_evidence if dev else conversations, 'delete_conversation_and_frame_evidence', Mock()
    )

    outer = []

    def untracked(*args):
        gate = db.rows[GATE]
        assert 'audio_recover_at' not in gate and holds.audio_purge_authority() is None
        Clock.advance(100)
        storage.reconcile_audio_purges()
        excluded(db)
        outer.append(gate['token'])

    monkeypatch.setattr(storage if dev else conversations, 'delete_owner_prompt_embedding_cache', untracked)
    monkeypatch.setattr(storage, 'get_canonical_audio_bucket', Mock())
    monkeypatch.setattr(storage.audio_packs, 'delete_conversation', untracked)
    frames = Mock(side_effect=untracked)
    monkeypatch.setattr(screen_frames if dev else conversations, 'delete_conversation_screen_frames', frames)
    bucket = Mock()
    bucket.name = 'private'
    monkeypatch.setattr(storage, 'uses_real_gcs_bucket', lambda _: True)
    monkeypatch.setattr(storage, '_get_storage_client', lambda: Mock(bucket=lambda _: bucket))
    monkeypatch.setattr(storage.conversation_merge_jobs, 'merge_target', lambda _uid, _cid: None)
    monkeypatch.setattr('database.batch_pipeline_purge.upload_users', lambda *_args: set())
    with TestClient(app) as client:
        yield lambda: client.delete(path), bucket, frames, outer


@pytest.mark.parametrize('canonical', [False, True])
def test_route_loss_during_delete_recovers_before_late_return(endpoint, db, monkeypatch, canonical):
    if canonical:
        monkeypatch.setenv('BUCKET_CANONICAL_AUDIO', 'canonical')
    delete, bucket, frames, outer = endpoint
    first, second = blob(), blob('raw-live/owner/c/next')
    bucket.list_blobs.side_effect = lambda prefix, **kw: [first, second] if first.name.startswith(prefix) else []
    replay = bucket.blob.return_value

    def lost(**kwargs):
        # No cleanup by the request until an independent reconciler has taken over.
        gate = db.rows[GATE]
        assert gate['token'] not in outer and gate['remote_inflight']
        assert json.loads(gate['remote_target']) == ['private', first.name, 17, 3]
        assert kwargs == dict(if_generation_match=17, if_metageneration_match=3, timeout=10, retry=None)
        Clock.advance(89)
        Context().run(storage.reconcile_audio_purges)
        replay.delete.assert_not_called()
        excluded(db)
        Clock.advance(1)
        Context().run(storage.reconcile_audio_purges)
        bucket.blob.assert_called_once_with(first.name, generation=17)
        replay.delete.assert_called_once_with(**kwargs)
        assert Context().run(write, db) == 'admitted'
        holds.acquire_destructive_operation(UID, kind=KIND, token='successor')

    first.delete.side_effect = lost
    assert delete().status_code == 409
    first.delete.assert_called_once()
    second.delete.assert_not_called()
    frames.assert_not_called()
    assert db.rows[GATE]['token'] == 'successor' and db.rows[GATE]['state'] == 'running'


def test_route_hands_back_to_frame_owner_only_after_live_sweep(endpoint, db, monkeypatch):
    monkeypatch.setenv('BUCKET_CANONICAL_AUDIO', 'canonical')
    delete, bucket, frames, outer = endpoint
    pending = [blob('chunks/owner/c/pack'), blob('record-wal/owner/c/wal'), blob('raw-sync/owner/shared')]
    tokens = set()

    def remove(item, **kwargs):
        gate = db.rows[GATE]
        tokens.add(gate['token'])
        assert gate['remote_inflight'] and json.loads(gate['remote_target']) == ['private', item.name, 17, 3]
        Clock.advance(60)
        storage.reconcile_audio_purges()
        excluded(db)
        pending.remove(item)

    for item in pending:
        item.delete.side_effect = lambda item=item, **kw: remove(item, **kw)
    bucket.list_blobs.side_effect = lambda prefix, **kw: [item for item in pending if item.name.startswith(prefix)]
    assert delete().status_code in (200, 204)
    frames.assert_called_once()
    assert not pending and len(tokens) == 1 and tokens.isdisjoint(outer)
    assert len(outer) == 4 and len(set(outer)) == 1  # prompt, both canonical packs and frames
    assert db.rows[GATE]['state'] == 'completed' and write(db) == 'admitted'


def test_the_originals_of_a_joined_conversation_go_in_the_same_request_or_fail_it(endpoint, db, caplog):
    delete, bucket, frames, _ = endpoint
    original = blob('raw-sync/owner/upload')
    original.metadata = {'conversation_ids': '["donor"]'}
    stored = [original]
    bucket.list_blobs.side_effect = lambda prefix, **kw: [b for b in stored if b.name.startswith(prefix)]
    original.delete.side_effect = Forbidden(f'https://storage.googleapis.com/b/{original.name}', response=Mock())
    assert delete().status_code == 503
    frames.assert_not_called()
    assert 'original uploads: Forbidden' in caplog.text and 'raw-sync' not in caplog.text

    original.delete.side_effect = lambda **kw: stored.remove(original)
    assert delete().status_code in (200, 204) and stored == []


def test_route_cannot_resume_frames_after_recovery_during_empty_listing(endpoint, db):
    delete, bucket, frames, _ = endpoint

    def listing(prefix, **kwargs):
        if prefix == 'raw-mobile-batch/owner/':
            Clock.advance(90)
            Context().run(storage.reconcile_audio_purges)
            assert Context().run(write, db) == 'admitted'
            holds.acquire_destructive_operation(UID, kind=KIND, token='successor')
        return []

    bucket.list_blobs.side_effect = listing
    assert delete().status_code == 409
    frames.assert_not_called()
    assert db.rows[GATE]['token'] == 'successor' and db.rows[GATE]['state'] == 'running'
