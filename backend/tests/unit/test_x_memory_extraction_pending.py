from unittest.mock import Mock

from database import x_posts
from models.memory_contracts import MemoryExtractionError
from tests.support.account_deletion_store import store  # noqa: F401
from utils import x_connector as x


def test_fifth_failure_frees_the_pending_batch(store, monkeypatch):
    monkeypatch.setattr(x_posts, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(x, 'extract_memories_from_text', Mock(side_effect=MemoryExtractionError('provider')))
    prefix = ('users', 'u', 'x_posts')
    for i in range(201):
        pid = f'{i:03}'
        store.rows[(*prefix, pid)] = {'id': pid, 'text': 'x', 'memory_extraction_status': 'pending'}

    # StrictFirestore models transaction ordering but not this collection's query.
    coll = store.collection('users').document('u').collection('x_posts')
    query = Mock()

    def where(*, filter):
        assert (filter.field_path, filter.op_string, filter.value) == ('memory_extraction_status', '==', 'pending')
        return query

    def limit(n):
        assert n == 200
        pending = [snap for snap in coll.stream() if snap.to_dict()['memory_extraction_status'] == 'pending']
        return Mock(stream=lambda: pending[:n])

    query.where.side_effect = where
    query.limit.side_effect = limit
    monkeypatch.setattr(x_posts, '_posts_ref', lambda _: query)

    for attempt in range(1, 6):
        batch = x_posts.get_pending_memory_extraction_posts('u')
        assert len(batch) == 200 and batch[-1]['id'] == '199'
        x._extract_and_index('u', batch)
        first = store.rows[(*prefix, '000')]
        assert first['memory_extraction_attempts'] == attempt
        assert first['memory_extraction_status'] == ('failed' if attempt == 5 else 'pending')
    assert [p['id'] for p in x_posts.get_pending_memory_extraction_posts('u')] == ['200']


def test_refetch_recovers_legacy_rows_and_preserves_oauth_source(store):
    key = ('users', 'u', 'x_posts', '100')
    store.rows[key] = {'id': '100', 'kind': 'tweet'}
    assert x_posts.save_x_posts('u', [{'id': '100', 'kind': 'tweet', 'sync_source': 'rapidapi'}]) == 0
    assert store.rows[key]['memory_extraction_status'] == 'pending'
    assert store.rows[key].get('sync_source') != 'rapidapi'
    store.rows[key]['sync_source'] = 'rapidapi'
    assert x_posts.save_x_posts('u', [{'id': '100', 'kind': 'tweet'}]) == 0
    assert store.rows[key]['sync_source'] == 'oauth'
