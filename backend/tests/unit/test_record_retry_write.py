"""Exercise the real deletion and batch fences against synthetic documents."""

import time

import pytest
from typing import Any

from database import legal_holds, record_retry_partial
from database.batch_pipeline_privacy import BatchPrivacyBlocked, PRIVACY_COLLECTION, privacy_owner_key
from tests.unit import test_record_retry_partial as first
from tests.unit.test_record_retry_audio import Bucket
from tests.unit.test_record_retry_partial import store  # noqa: F401
from utils.batch_pipeline import record_retry_write as writer

REQUEST: dict[str, Any] = dict(first.REQ)
TOMBSTONE = (*first.USER, 'deleted_conversations', first.CID)
PRIVACY = (PRIVACY_COLLECTION, privacy_owner_key(first.UID))


def put(store, c, bucket):
    return writer.create_retry_chunk(
        store,
        c,
        b'\x01\x00' * 160,
        first.UID,
        first.CID,
        first.PROOF['audio_start'],
        'enhanced',
        {'content_id': first.WAL},
        bucket=bucket,
        deadline=time.monotonic() + 30,
    )


def test_exact_collision_never_overwrites(store):
    c = first.retry.prepare(store, **REQUEST)
    bucket = Bucket()
    assert put(store, c, bucket)
    prior = dict(bucket.objects)
    assert put(store, c, bucket) is None
    assert bucket.objects == prior


@pytest.mark.parametrize(
    'key,change',
    [
        (TOMBSTONE, {}),
        (('account_deletions', first.UID), {'wipe_status': 'running'}),
        (PRIVACY, {'purging': True}),
        (PRIVACY, {'generation': 1}),
        (first.ROW, {'deleted': True}),
        (first.USER, {'private_cloud_sync_enabled': False}),
        (first.SESSION, {'listen_producer_token': 'other'}),
    ],
)
def test_delete_after_authorization_before_provider_write(store, monkeypatch, key, change):
    c = first.retry.prepare(store, **REQUEST)
    assert first.retry.check_authority(store, c)
    bucket = Bucket()
    original = bucket.blob

    def race(name):
        store.client.rows.setdefault(key, {}).update(change)
        return original(name)

    monkeypatch.setattr(bucket, 'blob', race)
    with pytest.raises((ValueError, BatchPrivacyBlocked, legal_holds.DestructiveOperationInProgress)):
        put(store, c, bucket)
    assert not bucket.objects


def test_no_resend_after_lost_storage_response(store, monkeypatch):
    c = first.retry.prepare(store, **REQUEST)
    bucket = Bucket()
    real_blob = bucket.blob
    attempts = []

    def blob(path):
        result = real_blob(path)
        upload = result.upload_from_string

        def interrupted(*args, **kwargs):
            attempts.append(kwargs)
            upload(*args, **kwargs)
            raise TimeoutError('response lost')

        result.upload_from_string = interrupted
        return result

    monkeypatch.setattr(bucket, 'blob', blob)
    with pytest.raises(TimeoutError, match='response lost'):
        put(store, c, bucket)
    assert len(attempts) == len(bucket.objects) == 1
    assert attempts[0]['retry'] is None and 0 < attempts[0]['timeout'] <= 2
    assert attempts[0]['if_generation_match'] == 0
    assert first.JOB not in store.client.rows


def test_write_budget_exhausted_during_authority_read(store, monkeypatch):
    c = first.retry.prepare(store, **REQUEST)
    bucket = Bucket()
    original = record_retry_partial.read_authority

    def delayed(*args, **kwargs):
        allowed = original(*args, **kwargs)
        monkeypatch.setattr(writer, '_PUT_SECONDS', 5)
        return allowed

    monkeypatch.setattr(record_retry_partial, 'read_authority', delayed)
    with pytest.raises(TimeoutError):
        put(store, c, bucket)
    assert not bucket.objects


def test_no_resumable_storage_cleanup(store, monkeypatch):
    candidate = first.retry.prepare(store, **REQUEST)
    bucket = Bucket()
    monkeypatch.setattr(writer.encryption, "encrypt_audio_chunk", lambda *_: b'z' * (8 * 1024 * 1024 + 1))
    with pytest.raises(ValueError, match='resumable'):
        put(store, candidate, bucket)
    assert not bucket.objects
