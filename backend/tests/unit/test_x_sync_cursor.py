import fakeredis

from utils import x_connector as x


async def test_capped_walk_resumes_both_kinds_and_clears_cursors(monkeypatch):
    state = {'connected': True, 'x_user_id': '123', 'access_token': 'token', 'expires_at': '2099-01-01T00:00:00Z'}
    saved = []
    calls = []

    async def api(token, path, params):
        kind = path.split('/')[-1]
        page = int(params.get('pagination_token', '1'))
        calls.append((kind, page, params.get('since_id')))
        last = 5 if kind == 'tweets' else 3
        return {
            'data': [{'id': str((last - page + 1) * 100 - i)} for i in range(100)],
            'meta': {'next_token': str(page + 1)} if page < last else {},
        }

    monkeypatch.setattr(x.redis_db, 'r', fakeredis.FakeRedis())
    monkeypatch.setattr(x, '_api_get', api)
    monkeypatch.setattr(x, 'account_deletion_blocks_user_work', lambda _: False)
    monkeypatch.setattr(x.users_db, 'get_integration', lambda *_: dict(state))
    monkeypatch.setattr(x, '_save_sync_state', lambda _, data: state.update(data))
    monkeypatch.setattr(x.x_posts_db, 'get_newest_tweet_id', lambda _: '500' if saved else None)
    monkeypatch.setattr(x.x_posts_db, 'save_x_posts', lambda _, rows: saved.extend(rows) or len(rows))
    monkeypatch.setattr(x.x_posts_db, 'get_pending_memory_extraction_posts', lambda *_: [])
    monkeypatch.setattr(x.x_posts_db, 'count_x_posts', lambda _: len(saved))
    assert (await x.sync_x_for_user('u'))['new_posts'] == 600
    assert state['tweet_next_token'] == '5' and state['bookmark_next_token'] == '3'
    assert (await x.sync_x_for_user('u'))['new_posts'] == 200
    assert calls[-2:] == [('tweets', 5, None), ('bookmarks', 3, None)]
    assert state['tweet_next_token'] is state['tweet_since_id'] is state['bookmark_next_token'] is None
    assert {p['id'] for p in saved if p['kind'] == 'tweet'} == {str(i) for i in range(1, 501)}
