"""What a delete leaves of the upload originals while the audio purge is paused: the real route, gate, merge cleanup and
link check. The bucket, the memories and the delete of the row are fakes."""

import json
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from database import archive_links, audio_purge, conversation_batch_purge_jobs as purge_jobs
from routers import conversations
from tests.unit.test_conversation_delete_accept import (  # noqa: F401 -- cascade, gate_client and plane are fixtures
    GATE_PATH,
    UID,
    _advance,
    _conversation_path,
    _drain_erasures,
    _erasure,
    _gate_doc,
    cascade,
    gate_client,
    plane,
)
from utils.conversations import merge_conversations
from utils.other import storage

ORIGINAL = f'raw-mobile-batch/{UID}/original'


@pytest.fixture
def stored(plane, cascade, monkeypatch):  # noqa: F811
    """The originals in the bucket. ``c1`` took in ``merged``, as an automatic merge does it."""
    items = {}
    bucket, client = MagicMock(), MagicMock()
    bucket.list_blobs.side_effect = lambda *, prefix, **_: [item for name, item in items.items() if prefix in name]
    client.bucket.return_value = bucket
    for name in ('BUCKET_CANONICAL_AUDIO', 'BUCKET_AUDIO_DERIVED', 'CONVERSATIONS_V3_AUDIO_PURGE_PAUSED'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', 'private')
    monkeypatch.setattr(storage, '_get_storage_client', lambda: client)
    monkeypatch.setattr(storage, 'canonical_regional_bucket', lambda: '')
    monkeypatch.setattr(storage, 'invalidate_pack_index', lambda *_: None)
    monkeypatch.setattr(audio_purge, 'get_firestore_client', lambda: plane)
    monkeypatch.setattr(archive_links, 'manual_target', lambda *_: None)
    monkeypatch.setattr(conversations, 'delete_privacy_conversation_audio', storage.delete_privacy_conversation_audio)
    for name in (
        'MemoryService',
        '_delete_conversation_tasks',
        '_purge_rederive_priors',
        'delete_vector',
        'delete_voice_samples_taught_from',
        'record_survivor_deleted',
        'retraction_can_be_skipped',
    ):
        monkeypatch.setattr(merge_conversations, name, MagicMock())
    rows = merge_conversations.conversations_db
    monkeypatch.setattr(rows, 'delete_conversation_photos', MagicMock())
    monkeypatch.setattr(
        rows, 'delete_conversation', lambda uid, cid, **_: plane.docs.pop(_conversation_path(cid), None)
    )
    monkeypatch.setattr(
        rows, 'get_conversation_raw_snapshot', lambda uid, cid, **_: plane.docs.get(_conversation_path(cid))
    )
    monkeypatch.setattr(
        conversations,
        'delete_conversation_and_frame_evidence',
        lambda uid, cid: merge_conversations.delete_conversation_with_sync_sources(
            uid, cid, conversation_row=dict(plane.docs.get(_conversation_path(cid)) or {})
        ),
    )
    done = {'created_at': 'x', 'status': 'completed'}
    plane.docs[_conversation_path('c1')] = {**done, 'sync_merged_from': ['merged']}
    plane.docs[_conversation_path('merged')] = {**done, 'deleted': True, 'sync_merged_into': 'c1'}
    plane.docs[_conversation_path('other')] = done

    def put(sent_to, final):
        item = MagicMock(metadata={'conversation_id': sent_to, 'final_conversation_ids': json.dumps(final)})
        item.name, item.delete = ORIGINAL, lambda **_: items.pop(ORIGINAL)
        items[ORIGINAL] = item
        return items

    return put


@pytest.mark.parametrize('road', ['with cascade', 'without cascade', 'behind another delete'])
@pytest.mark.parametrize(
    'sent_to, final, kept',
    [
        ('c1', ['c1', 'merged'], False),
        ('merged', ['c1', 'merged'], False),
        ('merged', ['c1'], False),
        ('merged', ['merged'], False),
        ('c1', ['c1', 'other'], True),
        ('merged', ['c1', 'other'], True),
    ],
)
def test_the_original_goes_with_the_last_conversation_that_got_words_of_it(
    stored, plane, cascade, road, sent_to, final, kept  # noqa: F811
):
    """A merged conversation is gone, and so is the row that said where it went, when the purge asks."""
    items = stored(sent_to, final)
    if road == 'behind another delete':
        plane.docs[GATE_PATH] = _gate_doc()
    query = '' if road == 'without cascade' else '?cascade=true'
    with TestClient(cascade.app) as client:
        assert client.delete(f'/v1/conversations/c1{query}').status_code == 204
    plane.docs.pop(GATE_PATH, None)
    _advance(plane, purge_jobs.INTERRUPTED_DELETE_SECONDS)
    _drain_erasures(plane, cascade, passes=2)

    assert not {_conversation_path('c1'), _conversation_path('merged')} & set(plane.docs)
    assert _erasure(plane, 'c1') is None, 'nothing is owed any more'
    assert (ORIGINAL in items) is kept
