"""Sync v2 dispatch receipt accounting and the Grafana consumer."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from prometheus_client import REGISTRY

from utils.batch_pipeline import go_session as session

METRIC = 'omi_sync_dispatch_attempts_total'
MONITORING = Path(__file__).resolve().parents[2] / 'charts/monitoring'


def counts():
    return {
        mode: REGISTRY.get_sample_value(METRIC, {'mode': mode, 'app_build': 'unknown'})
        for mode in ('acknowledged', 'refused', 'enqueue_uncertain')
    }


@pytest.mark.parametrize(
    'error,mode',
    [
        (session.GoAdmissionUnavailable(reason=session.AdmissionFailure.TIMEOUT), 'enqueue_uncertain'),
        (session.GoAdmissionUnavailable(reason=session.AdmissionFailure.CONNECT), 'refused'),
        (session.GoAdmissionRefused(), 'refused'),
        (session.AdmissionEpochSealed(), 'refused'),
    ],
)
def test_dispatch_preserves_error_and_counts_once(monkeypatch, error, mode):
    monkeypatch.setattr(session, '_call', Mock(side_effect=error))
    expected = counts()
    expected[mode] += 1
    with pytest.raises(type(error)) as caught:
        session._submit('synthetic', b'', 'expected')
    assert caught.value is error
    assert counts() == expected


def test_dispatch_requires_matching_receipt(monkeypatch):
    receipt = {'version': 1, 'disposition': 'accepted', 'upload_id': 'expected'}
    monkeypatch.setattr(session, '_call', Mock(return_value=receipt))
    expected = counts()
    assert session._submit('synthetic', b'', 'expected') is True
    expected['acknowledged'] += 1
    with pytest.raises(session.GoAdmissionUnavailable):
        session._submit('synthetic', b'', 'different')
    expected['enqueue_uncertain'] += 1
    assert counts() == expected


def test_dispatch_alert_and_panel_require_positive_traffic():
    rules = json.loads((MONITORING / 'alerts/backend-sync.json').read_text())
    rule = next(r for r in rules if r['uid'] == 'bfobs1syncenq01')
    dash = json.loads((MONITORING / 'dashboards/omi-services/resilience-fallbacks.json').read_text())
    panel = next(p for p in dash['panels'] if str(p['id']) == rule['annotations']['__panelId__'])
    query = rule['data'][0]
    target = panel['targets'][0]
    assert query['datasourceUid'] == target['datasource']['uid'] == 'gmp-cloud-run'
    assert rule['noDataState'] == 'NoData'
    expr = query['model']['expr']
    assert expr == target['expr']
    assert expr.count(METRIC) == 2 and 'mode="enqueue_uncertain"' in expr
    assert expr.endswith(' > 0)') and 'clamp_min' not in expr
