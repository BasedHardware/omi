"""Receipt-scoped archive erasure must never sweep a path sharing only a prefix."""

from collections import Counter
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from utils.other import storage


class Bucket:
    def __init__(self):
        self.blobs = []
        self.prefixes = []

    def add(self, name, generation, **metadata):
        blob = SimpleNamespace(name=name, generation=generation, metageneration=3, metadata=metadata, delete=Mock())
        self.blobs.append(blob)
        return blob

    def list_blobs(self, *, prefix, versions):
        assert versions is True
        self.prefixes.append(prefix)
        return [blob for blob in self.blobs if blob.name.startswith(prefix) and not blob.delete.called]


@pytest.fixture
def bucket(monkeypatch):
    bucket = Bucket()
    monkeypatch.setattr(storage, '_get_storage_client', lambda: SimpleNamespace(bucket=lambda name: bucket))
    return bucket


def test_receipt_lists_only_exact_paths_and_preserves_linked_generations(bucket):
    paths = ('raw-sync/u/a', 'raw-mobile-batch/u/b')
    original = bucket.add(paths[0], 1, sync_job_id='prior')
    linked = bucket.add(paths[0], 2, sync_job_id='job', conversation_id='live')
    sibling = bucket.add(paths[0] + '.other', 3, sync_job_id='job')
    batch = bucket.add(paths[1], 4, sync_job_id='job')

    assert storage.delete_unlinked_upload_archives('u', 'job', paths) == 2
    assert Counter(bucket.prefixes) == Counter(paths * 2)
    for blob in (original, batch):
        blob.delete.assert_called_once_with(if_generation_match=blob.generation, if_metageneration_match=3, timeout=10)
    linked.delete.assert_not_called()
    sibling.delete.assert_not_called()


def test_empty_receipt_leaves_another_jobs_archive_pending(bucket):
    other = bucket.add('raw-sync/u/a', 1, sync_job_id='other')
    with pytest.raises(storage.ArchiveReceiptIncomplete, match='ownership'):
        storage.delete_unlinked_upload_archives('u', 'job', archive_paths=())
    assert bucket.prefixes == ['raw-sync/u/', 'raw-mobile-batch/u/'] * 2
    other.delete.assert_not_called()


def test_receipt_checks_all_owners_before_listing(bucket):
    with pytest.raises(ValueError, match='archive path crosses owner boundary'):
        storage.delete_unlinked_upload_archives('u', 'job', ('raw-sync/u/a', 'raw-sync/other/b'))
    assert bucket.prefixes == []


def test_empty_receipt_still_finds_this_jobs_tagged_object(bucket):
    own = bucket.add('raw-mobile-batch/u/a', 9, sync_job_id='job')
    assert storage.delete_unlinked_upload_archives('u', 'job') == 1
    own.delete.assert_called_once_with(if_generation_match=9, if_metageneration_match=3, timeout=10)
