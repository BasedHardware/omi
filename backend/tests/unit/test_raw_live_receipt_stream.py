"""Exercise real Firestore stream decoding while the media reader advances a synthetic clock."""

from types import SimpleNamespace

import pytest
from google.api_core.exceptions import DeadlineExceeded, PermissionDenied
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.cloud.firestore_v1 import _helpers
from google.cloud.firestore_v1.types import Document, RunQueryResponse

from database import raw_live_routes
from utils.other.raw_live_source import regional_objects


@pytest.fixture
def inventory(monkeypatch):
    monkeypatch.setenv('BUCKET_AUDIO_CANONICAL_REGIONAL', 'regional')
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED', 'true')
    client = firestore.Client(project='synthetic-routes', credentials=AnonymousCredentials())
    state = SimpleNamespace(elapsed=0, delay=6, calls=0, reads=[], error=None, count=3)
    prefix = f'{client._database_string}/documents/users/owner/raw_live_routes/'

    def run_query(request, metadata, timeout, retry):
        state.calls += 1
        assert timeout == 10
        assert request['structured_query'].limit == 4
        for i in range(state.count):
            if state.elapsed >= timeout:
                raise DeadlineExceeded('stream expired during media reads')
            receipt = dict(path=f'raw-live/owner/capture/{i}', generation=i + 1, bucket='regional', sha256='digest')
            yield RunQueryResponse(
                document=Document(name=prefix + str(i), fields=_helpers.encode_dict({'receipt': receipt}))
            )
            if state.error:
                raise state.error

    def blob(path, generation):
        def reload(**kwargs):
            assert kwargs['if_generation_match'] == generation
            state.elapsed += state.delay
            state.reads.append(path)

        return SimpleNamespace(reload=reload, metadata={'sha256': 'digest'})

    client._firestore_api_internal = SimpleNamespace(run_query=run_query)
    monkeypatch.setattr(raw_live_routes, 'get_firestore_client', lambda: client)
    bucket = SimpleNamespace(name='regional', blob=blob)
    state.rows = regional_objects(bucket, 'owner', 'capture', limit=3)
    return state


@pytest.mark.parametrize('read_seconds', [5, 6, 7, 8, 9, 5.5])
def test_inventory_finishes_before_slow_media_reads(inventory, read_seconds):
    inventory.delay = read_seconds
    assert [r['generation'] for _, _, r, _ in inventory.rows] == [1, 2, 3]
    assert inventory.elapsed > 10
    assert inventory.calls == 1


@pytest.mark.parametrize('error', [DeadlineExceeded('timeout'), PermissionDenied('denied')])
def test_cut_stream_preserves_error_without_using_partial_inventory(inventory, error):
    inventory.error = error
    with pytest.raises(type(error)) as raised:
        list(inventory.rows)
    assert raised.value is error
    assert inventory.calls == 1
    assert not inventory.reads


def test_overflow_rejects_the_entire_inventory_before_media_reads(inventory):
    inventory.count = 4
    with pytest.raises(TimeoutError, match='regional raw-live index budget exhausted'):
        list(inventory.rows)
    assert not inventory.reads
