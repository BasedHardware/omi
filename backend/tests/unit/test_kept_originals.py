"""``leave`` counts linked files and records custody before cleanup."""

from contextlib import nullcontext
import json
from unittest.mock import Mock

import pytest

from database import kept_originals
from utils.other import storage


def blob(name, **metadata):
    item = Mock(metadata=metadata or None)
    item.name = name
    return item


@pytest.fixture
def world(monkeypatch):
    items = [
        blob('raw-sync/u/own', conversation_id='a'),
        blob('raw-sync/u/none'),
        blob('raw-sync/u/other', conversation_id='x', conversation_ids='["x"]'),
        blob('raw-mobile-batch/u/linked', conversation_id='multiple', conversation_ids='["a","x"]'),
        blob('raw-mobile-batch/u/final', conversation_id='unknown', final_conversation_ids='["a"]'),
        blob('raw-mobile-batch/u/half', conversation_ids='{', final_conversation_ids=json.dumps(['a', 1])),
    ]
    bucket = Mock()
    bucket.list_blobs.side_effect = lambda prefix, **_: iter([i for i in items if i.name.startswith(prefix)])
    record = Mock()
    monkeypatch.setattr(kept_originals, '_record_source', record)
    before = counts()
    yield Mock(bucket=bucket, record=record, grown=lambda: {k: v - before[k] for k, v in counts().items()})
    assert not any(item.delete.called or item.patch.called for item in items)


def counts():
    return {label: kept_originals.KEPT.labels(label)._value.get() for label in ('written', 'failed', 'unlisted')}


def test_what_names_the_source_is_counted_and_recorded_once(world):
    kept_originals.leave(world.bucket, 'u', 'a', 'm')
    world.record.assert_called_once_with('u', 'a', 'm', True)
    assert world.grown() == {'written': 4, 'failed': 0, 'unlisted': 0}
    assert all(call.kwargs['versions'] is True for call in world.bucket.list_blobs.call_args_list)


def test_nothing_that_names_it(world):
    kept_originals.leave(world.bucket, 'u', 'b', 'm')
    world.record.assert_called_once_with('u', 'b', 'm', False)
    assert not any(world.grown().values())


def test_a_failed_record(world, caplog):
    world.record.side_effect = RuntimeError('unavailable')
    with pytest.raises(RuntimeError, match='unavailable'):
        kept_originals.leave(world.bucket, 'u', 'a', 'm')
    assert world.grown() == {'written': 0, 'failed': 4, 'unlisted': 0}
    assert 'record=failed uid=u conversation_id=a error_type=RuntimeError' in caplog.text


def test_a_failed_listing(world):
    world.bucket.list_blobs.side_effect = RuntimeError('unavailable')
    with pytest.raises(RuntimeError, match='unavailable'):
        kept_originals.leave(world.bucket, 'u', 'a', 'm')
    world.record.assert_not_called()
    assert world.grown() == {'written': 0, 'failed': 0, 'unlisted': 1}


@pytest.mark.parametrize('merged_into', [None, 'm'])
@pytest.mark.parametrize('paused', [True, False])
def test_only_the_cleanup_of_a_merge_records_the_destination(monkeypatch, merged_into, paused):
    monkeypatch.delenv('BUCKET_CANONICAL_AUDIO', raising=False)
    monkeypatch.delenv('BUCKET_AUDIO_DERIVED', raising=False)
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', 'private')
    bucket = Mock()
    monkeypatch.setattr(storage, '_get_storage_client', lambda: Mock(bucket=lambda name: bucket))
    for name in ('_delete_owner_bucket_prefix', 'delete_owner_bucket_prefix', 'invalidate_pack_index'):
        monkeypatch.setattr(storage, name, Mock())
    monkeypatch.setattr(storage, 'canonical_regional_bucket', lambda: None)
    leave, check, erase = Mock(), Mock(), Mock()
    monkeypatch.setattr(storage, 'audio_purge_gate', lambda *_: nullcontext())
    monkeypatch.setattr(storage.kept_originals, 'leave', leave)
    monkeypatch.setattr(storage.kept_originals, 'check_cleanup', check)
    monkeypatch.setattr(storage.audio_purge, 'delete_linked_originals', erase)

    storage.delete_conversation_audio_files('u', 'a', merged_into=merged_into, keep_shared_originals=paused)

    if merged_into:
        leave.assert_called_once_with(bucket, 'u', 'a', 'm')
        check.assert_called_once_with('u', 'a', 'm', None, None)
        erase.assert_not_called()
    else:
        leave.assert_not_called()
        check.assert_not_called()
        assert erase.call_args.kwargs['keep_shared'] is paused
