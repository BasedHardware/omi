from datetime import datetime, timezone
from unittest.mock import Mock, call

import pytest
from fastapi import BackgroundTasks, Response

from database import redis_db, review_overlay_merge
from routers import conversations as router
from utils import notification_dispatch
from utils.conversations import merge_conversations as merge


def test_only_repeated_segment_ids_are_replaced():
    sources = [
        {'id': 'a', 'transcript_segments': [{'id': 's1', 'text': 'first'}, {'id': 's2', 'text': 'second'}]},
        {'id': 'b', 'transcript_segments': [{'id': 's1', 'text': 'third'}]},
    ]
    segments, placements = merge._merge_transcript_segments_with_placements(sources)
    assert placements == [[0, 1], [2]]
    assert [s['text'] for s in segments] == ['first', 'second', 'third']
    assert [s['id'] for s in segments[:2]] == ['s1', 's2']
    assert len({s['id'] for s in segments}) == 3
    assert sources[1]['transcript_segments'][0]['id'] == 's1'


@pytest.fixture
def shares(monkeypatch):
    calls = Mock()
    for name in (
        'store_conversation_to_uid',
        'add_public_conversation',
        'remove_conversation_to_uid',
        'remove_public_conversation',
    ):
        monkeypatch.setattr(redis_db, name, getattr(calls, name))
    return calls


@pytest.mark.parametrize('visibility', ['shared', 'private', 'public'])
def test_merge_updates_share_keys_after_seal(monkeypatch, no_regional_merge_routes, shares, visibility):
    now = datetime.now(timezone.utc)
    rows = {
        cid: dict(id=cid, created_at=now, started_at=now, finished_at=now, visibility=visibility, status='completed')
        for cid in ('a', 'b')
    }
    monkeypatch.setattr(merge.conversations_db, 'get_conversation', lambda uid, cid: rows[cid])
    monkeypatch.setattr(merge, '_collect_all_photos', Mock(return_value=[]))
    monkeypatch.setattr(merge, '_copy_audio_chunks_for_merge', Mock(return_value=[]))
    monkeypatch.setattr(merge, 'lifecycle_service', Mock())
    monkeypatch.setattr(review_overlay_merge, 'transfer', shares.seal)
    monkeypatch.setattr(merge, 'canonical_intake_is_fenced', lambda: False)
    monkeypatch.setattr(merge, 'retraction_can_be_skipped', Mock(return_value=True))
    monkeypatch.setattr(merge, 'fence_record_audio_removal', Mock(return_value=False))
    for name in (
        '_keep_touched_tasks',
        '_delete_conversation_tasks',
        'delete_conversation_audio_files',
        'delete_vector',
        'delete_conversation_with_sync_sources',
        '_handle_merge_failure',
    ):
        monkeypatch.setattr(merge, name, Mock())
    monkeypatch.setattr(merge.conversations_db, 'delete_conversation_photos', Mock())
    monkeypatch.setattr(notification_dispatch, 'dispatch_merge_completed', Mock())
    if visibility == 'public':
        shares.add_public_conversation.side_effect = ConnectionError()

    merge.perform_merge_async('u', ['a', 'b'], reprocess=False, merge_target_id='target')

    merge._handle_merge_failure.assert_not_called()
    notification_dispatch.dispatch_merge_completed.assert_called_once()
    shares.seal.assert_called_once()
    if visibility == 'private':
        shares.store_conversation_to_uid.assert_not_called()
        shares.add_public_conversation.assert_not_called()
    else:
        assert shares.mock_calls[0][0] == 'seal'
        shares.store_conversation_to_uid.assert_called_once_with('target', 'u')
        shares.add_public_conversation.assert_called_once_with('target')
    assert shares.remove_conversation_to_uid.call_args_list == [call('a'), call('b')]
    assert shares.remove_public_conversation.call_args_list == [call('a'), call('b')]


@pytest.mark.parametrize('status', [202, 204])
def test_delete_clears_both_keys_even_if_redis_fails(monkeypatch, shares, status):
    monkeypatch.setattr(router.conversation_tombstones, 'is_deleted', Mock(return_value=False))
    monkeypatch.setattr(router.conversations_db, 'get_conversation_raw_snapshot', Mock(return_value={'id': 'a'}))
    monkeypatch.setattr(router, '_delete_observed_conversation', Mock(return_value=Response(status_code=status)))
    shares.remove_conversation_to_uid.side_effect = ConnectionError()
    response = router.delete_conversation('a', BackgroundTasks(), cascade=False, uid='u')
    assert response.status_code == status
    shares.remove_conversation_to_uid.assert_called_once_with('a')
    shares.remove_public_conversation.assert_called_once_with('a')
