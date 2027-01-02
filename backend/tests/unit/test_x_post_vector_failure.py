from unittest.mock import Mock

import pytest

from tests.unit.test_x_memory_extraction_retry import pending_sync  # noqa: F401
from utils import x_connector


@pytest.mark.anyio
@pytest.mark.parametrize('fail_first', [False, True])
async def test_failed_vectors_remain_pending(monkeypatch, pending_sync, fail_first):
    first, updates = pending_sync
    posts = [first, dict(first, id='post-2')]
    error = RuntimeError('index unavailable')
    upsert = Mock(side_effect=[error if fail_first else None, error])
    extract = Mock(return_value=1)
    monkeypatch.setattr(x_connector, 'X_VECTOR_BATCH_SIZE', 1)
    monkeypatch.setattr(x_connector.x_posts_db, 'get_pending_memory_extraction_posts', lambda *_: posts)
    monkeypatch.setattr(x_connector, 'upsert_x_post_vectors_batch', upsert)
    monkeypatch.setattr(x_connector, '_extract_and_index', extract)

    with pytest.raises(RuntimeError, match=f'vector upsert failed for {2 if fail_first else 1} post') as exc:
        await x_connector.sync_x_for_user('uid-1')

    assert exc.value.__cause__ is error
    assert upsert.call_count == 2
    if fail_first:
        extract.assert_not_called()
    else:
        extract.assert_called_once_with('uid-1', [first])
    assert all('last_synced_at' not in update for update in updates)
    assert updates[-1] == {'syncing': False}
