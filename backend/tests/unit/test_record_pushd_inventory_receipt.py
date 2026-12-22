"""Rollback receipts come from an authoritative dual-label LIST and a successful count."""

from datetime import datetime, timezone
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
import time
from unittest.mock import Mock

import pytest

from utils.batch_pipeline import record_seal_sweeper as sweeper
from utils.batch_pipeline.record_producer_proof import (
    DUAL_COVERAGE,
    NAMESPACE,
    POD_ENGINE_LABEL,
    operator_inventory_receipt,
    parse_queried_pod_proof,
)


def _payload(engine_names=(), **metadata):
    return json.dumps(
        {
            'kind': 'PodList',
            'apiVersion': 'v1',
            'metadata': {'resourceVersion': '42', **metadata},
            'items': [
                {'metadata': {'name': f'pod-{i}', 'namespace': NAMESPACE, 'labels': {POD_ENGINE_LABEL: engine}}}
                for i, engine in enumerate(engine_names)
            ],
        }
    ).encode()


def _capture():
    return datetime.now(timezone.utc).isoformat()


def test_count_uses_labels_from_same_authoritative_list():
    captured = _capture()
    receipt = operator_inventory_receipt(
        {'captured_at': time.time(), 'count': 0}, _payload(('pushd', 'pusher')), captured
    )
    assert receipt == {
        'event': 'record_pushd_token_inventory',
        'captured_at': datetime.fromisoformat(captured).timestamp(),
        'count': 0,
        'pushd_pods': 1,
        'resource_version': '42',
        'contract': 2,
    }


def test_partial_or_hand_built_list_cannot_produce_receipt():
    with pytest.raises(ValueError, match='authoritative'):
        operator_inventory_receipt(
            {'captured_at': time.time(), 'count': 0}, _payload(**{'continue': 'next-page'}), _capture()
        )
    proof = parse_queried_pod_proof(_payload(), _capture(), DUAL_COVERAGE)
    proof['coverage'] = frozenset({'pushd', 'pusher'})
    with pytest.raises(ValueError, match='dual'):
        sweeper.inventory_receipt({'captured_at': time.time(), 'count': 0}, proof)


def test_count_failure_yields_no_receipt(monkeypatch):
    proof = parse_queried_pod_proof(_payload(), _capture(), DUAL_COVERAGE)
    count = Mock(side_effect=TimeoutError)
    monkeypatch.setattr(sweeper, 'count_receipt', count)
    assert sweeper.collect_pushd_inventory(None, proof, sweeper.SweepBudget(30), reconcile=True) is None
    count.assert_called_once()


@pytest.mark.parametrize('outcome', ['ok', 'read_error'])
def test_sweep_emits_inventory_receipt_only_on_success(monkeypatch, outcome):
    captured = _capture()
    proof = parse_queried_pod_proof(_payload(), captured, DUAL_COVERAGE)
    store = SimpleNamespace(client=object(), namespace='batch_pipeline_prod')
    receipt = {'event': 'record_pushd_token_inventory', 'count': 0}
    collect = Mock(return_value=receipt)
    monkeypatch.setattr(sweeper, 'collect_pushd_inventory', collect)
    monkeypatch.setattr(sweeper, 'create_storage_client', Mock())
    monkeypatch.setattr(sweeper, 'artifacts_for', Mock())
    monkeypatch.setattr(sweeper, 'load_cursor', Mock(return_value=None))
    monkeypatch.setattr(sweeper, 'discover_pending', Mock(return_value=[]))
    entries = [] if outcome == 'ok' else [{'disposition': outcome}]
    monkeypatch.setattr(sweeper.record_seal_repair, 'plan_seals', Mock(return_value={'entries': entries}))
    events = []
    report = sweeper.sweep(
        store, None, None, inventory=lambda: proof, mode='plan', runtime_reads=True, progress=events.append
    )
    assert report['outcome'] == outcome
    collect.assert_called_once()
    assert [event for event in events if event['event'] == receipt['event']] == ([receipt] if outcome == 'ok' else [])


def test_operator_cli_requires_only_read_only_identity():
    env = {key: value for key, value in os.environ.items() if key not in {'ENCRYPTION_SECRET', 'GCP_AGENT_TIER'}}
    cli = Path(__file__).resolve().parents[2] / 'scripts/record_pushd_token_inventory.py'
    result = subprocess.run(
        [sys.executable, str(cli), '--context', 'synthetic'],
        env=env,
        timeout=10,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 2
    assert 'select ro-prod' in result.stderr
