"""Repair read diagnostics must remain bounded across the private child pipe."""

from contextlib import nullcontext
import io
import json
from unittest.mock import Mock

import pytest

from config import record_seal_repair as config
from database import batch_pipeline_store
from tests.unit.test_record_seal_cluster_repair import FakeProcess, proof
from tests.unit.test_record_seal_nojob import source, SCOPE, SERVER
from utils.batch_pipeline import artifact_policy, record_seal_repair, record_seal_sweeper
from utils.batch_pipeline import record_seal_cluster_repair as cluster
from utils.other import local_storage


@pytest.mark.parametrize(
    'operation,error,expected',
    [
        ('authorize', OSError('private-path'), 'OSError'),
        ('list_audio_chunks', TimeoutError('speaker audio listing budget exhausted'), 'inventory_limit'),
        ('list_audio_chunks', TimeoutError('private-path'), 'TimeoutError'),
        ('key_for_owner', RuntimeError('private-path'), 'other'),
    ],
)
def test_inventory_failure_keeps_seal_closed(source, proof, monkeypatch, operation, error, expected):
    store, client, artifacts = source
    monkeypatch.setattr(config, 'enabled', lambda: True)
    monkeypatch.setattr(config, 'require_runtime', lambda: None)
    monkeypatch.setattr(config, 'server_flags', lambda: SERVER)
    monkeypatch.setattr(cluster, 'silent_dependencies', nullcontext)
    monkeypatch.setattr(batch_pipeline_store, 'FirestoreStore', lambda _: store)
    monkeypatch.setattr(record_seal_sweeper, 'read_producer_pod_proof', proof)
    monkeypatch.setattr(local_storage, 'create_storage_client', object)
    monkeypatch.setattr(artifact_policy, 'artifacts_for', lambda *a, **kw: artifacts)
    # Isolate the read from the optional partial-finish fallback.
    monkeypatch.setattr(cluster.partial_config, 'enabled', lambda: False)
    target = record_seal_repair if operation == 'list_audio_chunks' else artifacts
    monkeypatch.setattr(target, operation, Mock(side_effect=error))
    result = cluster.row_main({'path': SCOPE[0], 'mode': 'apply', 'seconds': 240})
    assert result['disposition'] == 'read_error'
    assert result['stage'] == 'list'
    assert result['read_operation'] == operation
    assert result['read_error_class'] == expected
    assert 'private-path' not in json.dumps(result)
    assert all(not tx.updates and not tx.sets for tx in client.transactions)


@pytest.mark.parametrize(
    'disposition,operation,kind,emit',
    [
        ('read_error', 'list_audio_chunks', 'NotFound', True),
        ('read_error', 'private-path', 'NotFound', False),
        ('read_error', 'authorize', 'private-path', False),
        ('sealed', 'authorize', 'DeadlineExceeded', False),
    ],
)
def test_repair_read_failure_allowlist(disposition, operation, kind, emit):
    process = FakeProcess([0], 0)
    fields = {'read_operation': operation, 'read_error_class': kind}
    process.stdout = io.BytesIO(json.dumps({'disposition': disposition, **fields}).encode())
    events = []
    cluster.coordinate(
        [('private-path', 100)],
        workers=1,
        row_seconds=1,
        run_seconds=1,
        mode='apply',
        launch=lambda *_: process,
        progress=events.append,
    )
    assert events[0]['disposition'] == disposition
    assert {k: events[0][k] for k in fields if k in events[0]} == (fields if emit else {})
    assert 'private-path' not in json.dumps(events)
