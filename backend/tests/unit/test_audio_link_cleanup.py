"""Owner cleanup selection across archive prefixes."""

import json
import random
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from database import audio_purge as purge, privacy_check_metrics as metrics


@pytest.mark.parametrize('enabled', [False, True])
def test_inline_selection(monkeypatch, enabled):
    monkeypatch.setenv('AUDIO_LINK_CLEANUP_ENABLED', str(enabled).lower())
    lookup = Mock(return_value=set())
    monkeypatch.setattr(purge, '_open_paths', lookup)
    monkeypatch.setattr(purge.jobs, 'owe_originals', Mock())
    monkeypatch.setattr(purge.jobs, 'shared_originals', lambda uid: {})
    monkeypatch.setattr(purge, '_is_needed_by', lambda uid, deleting, name, **kwargs: name != deleting)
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


@pytest.mark.parametrize(
    'metadata, names',
    [
        ({}, set()),
        ({'conversation_id': 'a'}, {'a'}),
        ({'conversation_id': 'unknown', 'final_conversation_ids': '["b"]'}, {'b'}),
        ({'conversation_id': 'multiple', 'conversation_ids': '["a", "b"]'}, {'a', 'b'}),
        ({'conversation_id': 'multiple', 'final_conversation_ids': '["b"]'}, {'multiple', 'b'}),
        ({'conversation_id': 'multiple', 'conversation_ids': '["a"]'}, {'multiple', 'a'}),
        ({'conversation_id': 'a', 'conversation_ids': '["b"]', 'final_conversation_ids': '["c"]'}, {'a', 'b', 'c'}),
        ({'conversation_id': 'a', 'conversation_ids': '"a"'}, None),
        ({'conversation_id': 'a', 'conversation_ids': '["a", 1]'}, None),
        ({'conversation_id': 'a', 'conversation_ids': '["a", ""]'}, None),
        ({'conversation_id': 'a', 'conversation_ids': ''}, None),
        ({'conversation_id': 'a', 'final_conversation_ids': '{"a": 1}'}, None),
    ],
)
def test_what_an_original_names(metadata, names):
    assert purge._names(metadata) == names


def test_each_conversation_is_looked_up_once_and_none_after_a_failure():
    look = Mock(side_effect=lambda name, **kwargs: name == 'living')
    needs = purge._Needs(look)
    assert not needs.any([]) and not needs.any(['gone']) and needs.any(['gone', 'living'])
    assert needs.any(['living', 'new']) and look.call_count == 3
    assert needs.any(['new', 'living']) and look.call_count == 3, 'one that lives is enough'
    look.side_effect = RuntimeError('down')
    for name in ('new', 'new', 'newer'):
        with pytest.raises(RuntimeError):
            needs.any(['gone', name])
    assert look.call_count == 4 and needs.any(['newer', 'living']) and not needs.any(['gone'])


@pytest.mark.parametrize('paused', [True, False])
def test_an_open_row_erases_nothing_while_the_purge_is_paused(monkeypatch, paused):
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', str(paused).lower())
    monkeypatch.setattr(purge.jobs, 'shared_originals', lambda uid: {})
    bucket = Mock()
    bucket.list_blobs.return_value = []
    outcome = purge.delete_linked_originals(bucket, 'u', 'c', real_gcs=False, replay=True)
    assert outcome == ('paused' if paused else 'erased') and bucket.list_blobs.called != paused


def test_open_rows_are_checked_by_owner_and_path(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    db = Mock()
    work = db.collection.return_value
    query = work.where.return_value.where.return_value.limit.return_value
    for fields in [{'owner': 'different'}, {'paths': []}, {'generation': 'bad'}]:
        row = dict(owner='u', paths=['raw-sync/u/file'], state='waiting')
        query.stream.return_value = [Mock(to_dict=lambda: {**row, **fields})]
        assert purge.archive_links.open_paths('u', firestore_client=db) is None
    query.stream.assert_called_with(timeout=2, retry=None)


@pytest.mark.parametrize('broken', ['first', 'open', 'count'])
def test_a_failed_check_is_never_a_clear_pass(broken):
    rows = Mock()
    rows.where.return_value.limit.return_value.stream.return_value = []
    rows.order_by.return_value.limit.return_value.stream.return_value = []
    target = {
        'first': rows.where.return_value.limit.return_value.stream,
        'open': rows.order_by.return_value.limit.return_value.stream,
        'count': rows.order_by.return_value.count.return_value.get,
    }[broken]
    target.side_effect = RuntimeError('unavailable')
    seen = {name: metrics.SESSION_AUDIO_PURGE_PASSES.labels(name)._value.get() for name in ('clear', 'error')}
    metrics.observe_session_audio_overdue(rows, None)
    assert metrics.SESSION_AUDIO_PURGE_PASSES.labels('clear')._value.get() == seen['clear']
    assert metrics.SESSION_AUDIO_PURGE_PASSES.labels('error')._value.get() == seen['error'] + 1


def test_every_decision_is_exported_before_the_first_one():
    """In a process of its own: in this one another test may have counted already."""
    code = 'import database.privacy_check_metrics, prometheus_client as p; print(p.generate_latest().decode())'
    backend = Path(__file__).resolve().parents[2]
    out = subprocess.run([sys.executable, '-c', code], cwd=backend, capture_output=True, text=True, check=True).stdout
    for outcome in ('opened', 'shared', 'erased', 'lookup_limit'):
        assert f'omi_sync_original_cleanup_total{{outcome="{outcome}"}} 0.0' in out.splitlines()
