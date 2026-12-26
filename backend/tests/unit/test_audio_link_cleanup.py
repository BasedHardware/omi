"""Owner cleanup selection across archive prefixes."""

import json
import random
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from database import audio_purge as purge


@pytest.mark.parametrize('enabled', [False, True])
def test_inline_selection(monkeypatch, enabled):
    monkeypatch.setenv('AUDIO_LINK_CLEANUP_ENABLED', str(enabled).lower())
    lookup = Mock(return_value=set())
    monkeypatch.setattr(purge, '_open_paths', lookup)
    monkeypatch.setattr(purge.jobs, 'owe_originals', Mock())
    rng = random.Random(17)
    for _ in range(100):
        items = []
        expected = set()
        keep = enabled or rng.choice([False, True])
        for index in range(rng.randrange(16)):
            prefix = rng.choice(['raw-sync', 'raw-mobile-batch'])
            owner = rng.choice(['c', 'n', None])
            ids = rng.sample(['c', 'n'], rng.randrange(3))
            metadata = {'conversation_id': owner, 'conversation_ids': json.dumps(ids)}
            item = SimpleNamespace(name=f'{prefix}/owner/{index}', metadata=metadata, delete=Mock())
            items.append(item)
            if (owner == 'c' or 'c' in ids) and not (keep and ('n' in ids or owner == 'n')):
                expected.add(item.name)
        bucket = Mock()
        bucket.list_blobs.side_effect = lambda prefix, **kw: [i for i in items if i.name.startswith(prefix)]
        lookup.reset_mock()
        purge.delete_linked_originals(bucket, 'owner', 'c', real_gcs=False, owner_delete=True, keep_shared=keep)
        assert {i.name for i in items if i.delete.called} == expected
        matches = any(
            i.metadata['conversation_id'] == 'c' or 'c' in json.loads(i.metadata['conversation_ids']) for i in items
        )
        assert lookup.call_count == int(enabled and matches)
    if not enabled:
        purge.jobs.owe_originals.assert_not_called()


def test_open_rows_are_checked_by_owner_and_path(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    db = Mock()
    work = db.collection.return_value
    query = work.where.return_value.limit.return_value
    for fields in [{'owner': 'different'}, {'paths': []}, {'generation': 'bad'}, {'state': 'other'}]:
        row = dict(owner='u', paths=['raw-sync/u/file'], state='waiting')
        query.stream.return_value = [Mock(to_dict=lambda: {**row, **fields})]
        assert purge.archive_links.open_paths('u', firestore_client=db) is None
    query.stream.assert_called_with(timeout=2, retry=None)
