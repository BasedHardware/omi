from unittest.mock import Mock

from fastapi import BackgroundTasks

from database import redis_db
from routers import conversations as router


def test_replayed_accepted_delete_still_clears_share_keys(monkeypatch):
    clear = Mock()
    monkeypatch.setattr(redis_db, 'clear_conversation_share_keys', clear)
    monkeypatch.setattr(router.conversation_tombstones, 'is_deleted', Mock(return_value=True))
    monkeypatch.setattr(router.conversations_db, 'get_conversation_raw_snapshot', Mock(return_value={'id': 'a'}))
    monkeypatch.setattr(
        router,
        '_delete_observed_conversation',
        Mock(side_effect=router.conversation_tombstones.DeleteAlreadyAccepted),
    )
    response = router.delete_conversation('a', BackgroundTasks(), cascade=False, uid='u')
    assert response.status_code == 204
    clear.assert_called_once_with('a', uid='u')


def test_clear_conversation_share_keys_checks_owner_in_lua(monkeypatch):
    fake_redis = Mock()
    monkeypatch.setattr(redis_db, 'r', fake_redis)
    redis_db.clear_conversation_share_keys('cid-1', uid='u-owner')
    fake_redis.eval.assert_called_once_with(
        redis_db._CLEAR_OWNED_SHARE_KEYS_LUA,
        2,
        'memories-visibility:cid-1',
        'public-memories',
        'u-owner',
        'cid-1',
    )


def test_clear_conversation_share_keys_swallows_redis_errors(monkeypatch):
    fake_redis = Mock()
    fake_redis.eval.side_effect = ConnectionError('down')
    monkeypatch.setattr(redis_db, 'r', fake_redis)
    redis_db.clear_conversation_share_keys('cid-1', uid='u-owner')
