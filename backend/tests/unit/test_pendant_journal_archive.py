import hashlib

import pytest
from google.api_core.exceptions import PreconditionFailed

from utils.batch_pipeline.pendant_journal_archive import (
    Intent,
    fence_late_creation,
    pack,
    read_pack,
    store_pack,
    unpack,
)
from utils.batch_pipeline.pendant_journal_wire import Source, encode
from utils.other.local_storage import LocalStorageClient

SOURCE = Source('12' * 32, 'be' * 16)
A, B = (encode(SOURCE, start, (b'\xf8\xff\xfe',)) for start in (0, 1))
INTENT = Intent(hashlib.sha256(b'owner').hexdigest(), hashlib.sha256(b'intent').hexdigest())


def test_pack_partition_commitment_and_full_consumption():
    body = pack(SOURCE, (A, B))
    assert unpack(SOURCE, (A[0], B[0]), body) == (A[1], B[1])
    for bad in (body[:-1], body + b'0', body[::-1]):
        with pytest.raises(ValueError):
            unpack(SOURCE, (A[0], B[0]), bad)
    with pytest.raises(ValueError):
        unpack(SOURCE, (B[0],), body)


@pytest.fixture
def bucket(tmp_path, monkeypatch):
    monkeypatch.setenv('ENCRYPTION_SECRET', 'synthetic-pendant-journal-test-key-xxx')
    return LocalStorageClient(tmp_path).bucket('synthetic-journal')


def test_replayed_write_needs_same_actual_plaintext(bucket):
    saved = store_pack(bucket, 'synthetic-owner', INTENT, SOURCE, (A, B))
    assert read_pack(bucket, 'synthetic-owner', saved, SOURCE, (A[0], B[0])) == (A[1], B[1])
    assert saved == store_pack(bucket, 'synthetic-owner', INTENT, SOURCE, (A, B))
    with pytest.raises(ValueError):
        store_pack(bucket, 'synthetic-owner', INTENT, SOURCE, (B,))


def test_erased_or_never_started_intent_cannot_late_create(bucket):
    gen = fence_late_creation(bucket, INTENT)
    assert fence_late_creation(bucket, INTENT) == gen
    with pytest.raises(ValueError):
        store_pack(bucket, 'synthetic-owner', INTENT, SOURCE, (A,))


def test_erasing_only_target_preserves_other_locator(bucket):
    sibling = Intent(INTENT.owner_key, hashlib.sha256(b'other').hexdigest())
    victim = store_pack(bucket, 'synthetic-owner', INTENT, SOURCE, (A,))
    kept = store_pack(bucket, 'synthetic-owner', sibling, SOURCE, (B,))
    fence_late_creation(bucket, INTENT)
    with pytest.raises((PreconditionFailed, ValueError)):
        read_pack(bucket, 'synthetic-owner', victim, SOURCE, (A[0],))
    assert read_pack(bucket, 'synthetic-owner', kept, SOURCE, (B[0],)) == (B[1],)
