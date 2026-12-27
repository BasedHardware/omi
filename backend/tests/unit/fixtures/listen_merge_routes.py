"""Two synthetic buckets and a route query over the same rows used by writer transactions."""

import io
from types import SimpleNamespace

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.cloud.firestore_v1 import _helpers
from google.cloud.firestore_v1.types import Document, RunQueryResponse

from database import raw_live_route_writes, raw_live_routes
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_audio_durable_outbox import Blob, Bucket
from utils.other import raw_audio_read, storage

UID, CID = 'owner', 'conversation'


def route(world):
    (row,) = [row for path, row in world.db.rows.items() if path[-2] == 'raw_live_routes']
    return {key: value for key, value in row.items() if value is not firestore.DELETE_FIELD}


def _open(blob, mode, *, if_generation_match=None, **kwargs):
    assert mode == 'wb'

    class Writer(io.BytesIO):
        def close(self):
            if not self.closed:
                blob.upload_from_string(self.getvalue(), if_generation_match=if_generation_match or 0)
            super().close()

    return Writer()


@pytest.fixture
def world(remote, monkeypatch):
    regional = Bucket()
    regional.name = 'canonical-regional'
    buckets = {bucket.name: bucket for bucket in (remote, regional)}
    client = SimpleNamespace(bucket=buckets.__getitem__)
    remote.client = regional.client = client
    monkeypatch.setattr(storage, '_get_storage_client', lambda: client)
    monkeypatch.setattr(Blob, 'exists', lambda blob, **kw: blob.data is not None, raising=False)
    monkeypatch.setattr(Blob, 'open', _open, raising=False)
    monkeypatch.setenv('BUCKET_AUDIO_CANONICAL_REGIONAL', regional.name)
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT', '100')
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED', 'true')
    db = StrictFirestore()
    monkeypatch.setattr(raw_live_route_writes, 'get_firestore_client', lambda: db)
    reader = firestore.Client(project='test', credentials=AnonymousCredentials())

    def routes(uid):
        return [(key[-1], row) for key, row in db.rows.items() if key[:-1] == ('users', uid, 'raw_live_routes')]

    def run_query(request, metadata, timeout, retry):
        query = request['structured_query']
        assert request['parent'].endswith(f'/users/{UID}')
        assert query.from_[0].collection_id == 'raw_live_routes'
        group = query.where.composite_filter
        if group.filters:
            assert group.op.name == 'OR'
            filters = [f.field_filter for f in group.filters]
            assert {f.field.field_path for f in filters} == {'published_for', 'pending_for'}
        else:
            filters = [query.where.field_filter]
        for key, row in routes(UID):
            if any(row.get(f.field.field_path) == f.value.string_value for f in filters):
                fields = {f.field_path: row[f.field_path] for f in query.select.fields if f.field_path in row}
                name = f"{request['parent']}/raw_live_routes/{key}"
                yield RunQueryResponse(document=Document(name=name, fields=_helpers.encode_dict(fields)))

    reader._firestore_api_internal = SimpleNamespace(run_query=run_query)
    monkeypatch.setattr(raw_live_routes, 'get_firestore_client', lambda: reader)

    def receipt_for_path(uid, path, *, timeout):
        return next((row.get('receipt') for _, row in routes(uid) if row['path'] == path), None)

    monkeypatch.setattr(raw_audio_read, 'receipt_for_path', receipt_for_path)
    monkeypatch.setattr(raw_live_routes, 'receipt_for_path', receipt_for_path)
    return SimpleNamespace(private=remote, regional=regional, db=db)
