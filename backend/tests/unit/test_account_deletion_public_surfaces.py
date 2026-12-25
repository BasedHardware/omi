"""Public links disappear as soon as their owner enters account deletion."""

from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from routers import action_items, chat, screen_frames, users


def test_pending_owner_cannot_read_an_existing_shared_chat_link(monkeypatch):
    monkeypatch.setattr(
        chat,
        'get_chat_share',
        lambda _token: {'uid': 'owner', 'message_ids': ['message-1'], 'display_name': 'Owner'},
    )
    monkeypatch.setattr(chat, 'account_deletion_blocks_user_work', lambda _uid: True)
    monkeypatch.setattr(chat.chat_db, 'get_message', Mock())

    with pytest.raises(HTTPException) as error:
        chat.get_shared_chat_messages('share-token')

    assert error.value.status_code == 404
    chat.chat_db.get_message.assert_not_called()


def test_pending_owner_cannot_read_an_existing_shared_daily_summary(monkeypatch):
    monkeypatch.setattr(users, 'get_daily_summary_uid', lambda _summary_id: 'owner')
    monkeypatch.setattr(users, 'account_deletion_blocks_user_work', lambda _uid: True)
    monkeypatch.setattr(users.daily_summaries_db, 'get_daily_summary', Mock())

    with pytest.raises(HTTPException) as error:
        users.get_shared_daily_summary('summary-id')

    assert error.value.status_code == 404
    users.daily_summaries_db.get_daily_summary.assert_not_called()


def test_pending_owner_cannot_preview_or_accept_shared_tasks(monkeypatch):
    share = {'uid': 'owner', 'task_ids': ['task-1'], 'display_name': 'Owner'}
    monkeypatch.setattr(action_items.redis_db, 'get_task_share', lambda _token: share)
    monkeypatch.setattr(action_items, 'account_deletion_blocks_user_work', lambda _uid: True)
    get_item = Mock()
    try_accept = Mock()
    monkeypatch.setattr(action_items.action_items_db, 'get_action_item', get_item)
    monkeypatch.setattr(action_items.redis_db, 'try_accept_task_share', try_accept)

    with pytest.raises(HTTPException) as preview_err:
        action_items.get_shared_action_items('share-token')
    assert preview_err.value.status_code == 404

    with pytest.raises(HTTPException) as accept_err:
        action_items.accept_shared_action_items(
            action_items.AcceptSharedTasksRequest(token='share-token'), uid='recipient'
        )
    assert accept_err.value.status_code == 404
    get_item.assert_not_called()
    try_accept.assert_not_called()

    monkeypatch.setattr(
        action_items, 'account_deletion_blocks_user_work', Mock(side_effect=RuntimeError('firestore unavailable'))
    )
    with pytest.raises(HTTPException) as preview_503:
        action_items.get_shared_action_items('share-token')
    assert preview_503.value.status_code == 503

    with pytest.raises(HTTPException) as accept_503:
        action_items.accept_shared_action_items(
            action_items.AcceptSharedTasksRequest(token='share-token'), uid='recipient'
        )
    assert accept_503.value.status_code == 503
    get_item.assert_not_called()
    try_accept.assert_not_called()


def test_pending_owner_hides_shared_conversation_screenshots(monkeypatch):
    monkeypatch.setattr(screen_frames.redis_db, 'get_conversation_uid', lambda _cid: 'owner')
    monkeypatch.setattr(screen_frames, 'account_deletion_blocks_user_work', lambda _uid: True)
    get_conv = Mock()
    build_frames = Mock()
    monkeypatch.setattr(screen_frames.conversations_db, 'get_conversation', get_conv)
    monkeypatch.setattr(screen_frames.enforcement, 'build_frame_set_response', build_frames)

    result = screen_frames.get_shared_conversation_screenshots('conv-1')
    assert result == screen_frames.EMPTY_FRAME_SET
    get_conv.assert_not_called()
    build_frames.assert_not_called()

    monkeypatch.setattr(
        screen_frames, 'account_deletion_blocks_user_work', Mock(side_effect=RuntimeError('firestore unavailable'))
    )
    with pytest.raises(HTTPException) as err_503:
        screen_frames.get_shared_conversation_screenshots('conv-1')
    assert err_503.value.status_code == 503
    get_conv.assert_not_called()
    build_frames.assert_not_called()
