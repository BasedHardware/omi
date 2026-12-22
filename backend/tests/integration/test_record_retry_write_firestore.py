"""A concurrent purge cannot pass a retry upload in a loopback Firestore transaction."""

from concurrent.futures import ThreadPoolExecutor, wait
import os
from contextlib import closing
from threading import Event
from uuid import uuid4

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest
from typing import Any

from tests.unit import test_record_retry_partial as first
from tests.unit import test_record_retry_write as writes
from tests.unit.test_record_retry_partial import store  # noqa: F401

REQUEST: dict[str, Any] = dict(first.REQ)
pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    'key, patch',
    [
        (writes.TOMBSTONE, {'deleted': True}),
        (('account_deletions', first.UID), {'wipe_status': 'running'}),
        (writes.PRIVACY, {'generation': 1, 'purging': True}),
        (first.USER, {'private_cloud_sync_enabled': False}),
    ],
)
def test_concurrent_deletion_waits_for_create(store, monkeypatch, key, patch):
    if not os.environ.get('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('requires loopback Firestore emulator')
    with closing(
        firestore.Client(project='demo-retry-' + uuid4().hex[:16], credentials=AnonymousCredentials())
    ) as client:
        live = first.FirestoreStore('batch_pipeline_test_' + uuid4().hex, firestore_client=client)
        for path, row in store.client.rows.items():
            client.document(*path).set(row)
        candidate = first.retry.prepare(live, **REQUEST)
        assert candidate and first.retry.check_authority(live, candidate)
        intent = client.document(*key)
        started = Event()
        order = []
        bucket = writes.Bucket()
        original = bucket.blob

        def purge():
            started.set()
            intent.set(patch, merge=True, retry=None, timeout=8)
            order.append('published intent')

        def guarded_blob(name):
            blob = original(name)
            store_bytes = blob.upload_from_string

            def write(*args, **kwargs):
                pending = pool.submit(purge)
                assert started.wait(timeout=2)
                wait([pending], timeout=0.25)
                store_bytes(*args, **kwargs)
                order.append('stored chunk')

            blob.upload_from_string = write
            return blob

        monkeypatch.setattr(bucket, 'blob', guarded_blob)
        with ThreadPoolExecutor(max_workers=1) as pool:
            assert writes.put(live, candidate, bucket)
        assert order == ['stored chunk', 'published intent']
        assert not first.retry.check_authority(live, candidate)
