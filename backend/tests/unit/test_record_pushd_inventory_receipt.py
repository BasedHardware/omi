"""Rollback receipts come from an authoritative dual-label LIST and a successful count."""

from datetime import datetime, timezone
import json
import time
from unittest.mock import Mock

import pytest

from utils.batch_pipeline import record_seal_sweeper as sweeper
from utils.batch_pipeline.record_producer_proof import NAMESPACE, POD_ENGINE_LABEL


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
    proof = sweeper.parse_operator_inventory(_payload(('pushd', 'pusher')), _capture())
    receipt = sweeper.inventory_receipt({'captured_at': time.time(), 'count': 0}, proof)
    assert receipt == {
        'event': 'record_pushd_token_inventory',
        'captured_at': proof['captured_at'],
        'count': 0,
        'pushd_pods': 1,
        'resource_version': '42',
        'contract': 2,
    }


def test_partial_or_hand_built_list_cannot_produce_receipt():
    with pytest.raises(ValueError, match='authoritative'):
        sweeper.parse_operator_inventory(_payload(**{'continue': 'next-page'}), _capture())
    proof = sweeper.parse_operator_inventory(_payload(), _capture())
    proof['coverage'] = frozenset({'pushd', 'pusher'})
    with pytest.raises(ValueError, match='dual'):
        sweeper.inventory_receipt({'captured_at': time.time(), 'count': 0}, proof)


def test_count_failure_yields_no_receipt(monkeypatch):
    proof = sweeper.parse_operator_inventory(_payload(), _capture())
    count = Mock(side_effect=TimeoutError)
    monkeypatch.setattr(sweeper, 'count_receipt', count)
    assert sweeper.collect_pushd_inventory(None, proof, sweeper.SweepBudget(30), reconcile=True) is None
    count.assert_called_once()
