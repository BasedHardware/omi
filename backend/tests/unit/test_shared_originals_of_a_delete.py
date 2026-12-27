"""What a delete leaves of the upload originals while the audio purge is paused: the real route, gate, merge cleanup and
link check. The bucket, the memories and the delete of the row are fakes."""

import json
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from google.api_core.exceptions import ServiceUnavailable

from database import archive_links, audio_purge, conversation_batch_purge_jobs as purge_jobs
from database import session_audio_purge_jobs as jobs
from database.account_deletion_operational_holds import StoragePrefixPurgeError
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


@pytest.fixture(params=[True, False], ids=['link cleanup on', 'link cleanup off'])
def stored(request, plane, cascade, monkeypatch):  # noqa: F811
    """The originals in the bucket. ``c1`` took in ``merged``, as an automatic merge does it."""
    monkeypatch.setenv('AUDIO_LINK_CLEANUP_ENABLED', str(request.param).lower())
    items, regional, by_hand, owed = {}, [], {}, []
    buckets = {name: MagicMock() for name in ('private', 'regional')}
    buckets['private'].list_blobs.side_effect = lambda *, prefix, **_: [
        item for name, item in items.items() if prefix in name
    ]
    buckets['regional'].list_blobs.side_effect = lambda *, prefix, **_: regional.append(prefix) or []
    for name in ('BUCKET_CANONICAL_AUDIO', 'BUCKET_AUDIO_DERIVED', 'CONVERSATIONS_V3_AUDIO_PURGE_PAUSED'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', 'private')
    monkeypatch.setattr(storage, '_get_storage_client', lambda: MagicMock(bucket=buckets.get))
    monkeypatch.setattr(storage, 'canonical_regional_bucket', lambda: 'regional')
    monkeypatch.setattr('database.raw_live_route_writes.delete_conversation_routes', MagicMock())
    monkeypatch.setattr(audio_purge, 'get_firestore_client', lambda: plane)
    monkeypatch.setattr(archive_links, 'open_paths', lambda uid: set())
    monkeypatch.setattr(jobs, 'owe_originals', lambda uid, cid, outcome: owed.append((cid, outcome)))
    monkeypatch.setattr(archive_links, 'manual_target', lambda client, uid, cid, tx: by_hand.get(cid))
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
    for name, fake in {
        'delete_conversation_photos': MagicMock(),
        'delete_pipeline_ledger_row': MagicMock(),
        'delete_conversation': lambda uid, cid, **_: plane.docs.pop(_conversation_path(cid), None),
        'get_conversation_raw_snapshot': lambda uid, cid, **_: plane.docs.get(_conversation_path(cid)),
    }.items():
        monkeypatch.setattr(merge_conversations.conversations_db, name, fake)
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

    put.regional, put.by_hand, put.owed, put.link_cleanup = regional, by_hand, owed, request.param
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
def test_a_delete_takes_the_original_unless_another_conversation_has_words_of_it(
    stored, plane, cascade, road, sent_to, final, kept  # noqa: F811
):
    """A merged conversation is gone, and so is the row that said where it went, when the purge asks.

    With the link cleanup on, the owner's own delete keeps whatever another final link names, and says so in its row.
    """
    items = stored(sent_to, final)
    owners_own = stored.link_cleanup and sent_to == 'c1'
    if road == 'behind another delete':
        plane.docs[GATE_PATH] = _gate_doc()
    query = '' if road == 'without cascade' else '?cascade=true'
    with TestClient(cascade.app) as client:
        assert client.delete(f'/v1/conversations/c1{query}').status_code == 204
    plane.docs.pop(GATE_PATH, None)
    _advance(plane, purge_jobs.INTERRUPTED_DELETE_SECONDS)
    _drain_erasures(plane, cascade, passes=2)

    assert not {_conversation_path('c1'), _conversation_path('merged')} & set(plane.docs)
    assert _erasure(plane, 'c1') is None, 'nothing else is owed any more'
    assert (ORIGINAL in items) is (kept or owners_own)
    assert set(stored.owed) == ({('c1', 'shared')} if owners_own else set())


@pytest.fixture
def merge_by_hand(stored, plane, monkeypatch):  # noqa: F811
    """What the job of such a merge does at its end: it cleans up its sources one by one."""
    monkeypatch.setattr(merge_conversations, 'fence_record_audio_removal', lambda *_, **__: False)
    for cid in 'abc':
        plane.docs[_conversation_path(cid)] = {'created_at': 'x', 'status': 'completed'}

    def merge(sources, target):
        stored.by_hand.update(dict.fromkeys(sources, target))
        plane.docs[_conversation_path(target)] = {'created_at': 'x', 'status': 'completed'}
        for cid in sources:
            plane.docs[_conversation_path(cid)].update(status='merging', transcript_corrections_moved_to=target)
        for cid in sources:
            merge_conversations.delete_merged_source(UID, cid, target)

    return merge


@pytest.mark.parametrize('more, kept', [([], False), (['other'], True)], ids=['only these', 'another one too'])
@pytest.mark.parametrize('merges', [['ab>m'], ['ba>m'], ['bc>m', 'ma>n'], ['bc>m', 'am>n']])
def test_conversations_merged_by_hand_are_one(stored, plane, cascade, merge_by_hand, merges, more, kept):  # noqa: F811
    """Nothing is left of the original when the owner has deleted what they were merged into."""
    items = stored('a', ['a', 'b', *more])
    for sources, last in (merge.split('>') for merge in merges):
        merge_by_hand(list(sources), last)
    with TestClient(cascade.app) as client:
        assert client.delete(f'/v1/conversations/{last}?cascade=true').status_code == 204
    _drain_erasures(plane, cascade, passes=2)

    assert not {_conversation_path(cid) for cid in ('a', 'b', last)} & set(plane.docs)
    assert (ORIGINAL in items) is kept


def test_a_failed_lookup_leaves_nothing_else_behind(stored, plane, cascade, monkeypatch):  # noqa: F811
    """The row of the merged conversation goes even so, and nobody would ask for its other files again."""
    stored('merged', ['c1', 'other'])
    monkeypatch.setattr(archive_links, 'resolve', MagicMock(side_effect=ServiceUnavailable('down')))
    with TestClient(cascade.app) as client:
        assert client.delete('/v1/conversations/c1?cascade=true').status_code == 204

    others = {f'{prefix}/{UID}/merged/' for prefix in ('record-wal', 'raw-live', 'audio-outbox')}
    assert others <= set(stored.regional)
    stored.regional.clear()
    with pytest.raises(StoragePrefixPurgeError) as failed:  # Whoever can ask again hears of it.
        storage.delete_conversation_audio_files(UID, 'merged', keep_shared_originals=True)
    assert others <= set(stored.regional)
    assert isinstance(failed.value.__cause__, ServiceUnavailable)


def test_a_plain_delete_that_cannot_look_up_a_link_asks_to_be_sent_again(stored, cascade, monkeypatch):  # noqa: F811
    """Like any other failure of the storage. The owner's delete with the link cleanup on looks nothing up."""
    items = stored('c1', ['c1', 'other'])
    monkeypatch.setattr(archive_links, 'resolve', MagicMock(side_effect=ServiceUnavailable('down')))
    with TestClient(cascade.app) as client:
        assert client.delete('/v1/conversations/c1').status_code == (204 if stored.link_cleanup else 503)
    assert ORIGINAL in items
