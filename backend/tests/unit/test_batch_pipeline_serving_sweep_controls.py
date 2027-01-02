"""Serving projection sweep gate and owner-drain capacity bounds."""

import importlib
from unittest.mock import Mock

import pytest

from config import batch_pipeline as config
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from utils.batch_pipeline import projection_drain, serving
from database.batch_pipeline_recovery_discovery import RecoveryCaller


@pytest.mark.parametrize('mode', ['shadow', 'serve'])
@pytest.mark.parametrize(
    'raw,enabled',
    [
        (None, True),
        ('off', False),
        (' OFF ', False),
        ('false', True),
        ('0', True),
        ('', True),
        ('bad', True),
        ('on', True),
    ],
)
def test_serving_sweep_only_off_disables(monkeypatch, mode, raw, enabled):
    monkeypatch.setenv('CAPTURE_COVERAGE_MODE', mode)
    name = 'BATCH_PIPELINE_SERVING_PROJECTION_SWEEP'
    if raw is None:
        monkeypatch.delenv(name, raising=False)
    else:
        monkeypatch.setenv(name, raw)
    assert config.serving_projection_sweep_enabled() is enabled


@pytest.mark.parametrize('raw,default', [(None, True), ('off', False)])
def test_serving_sweep_gate_preserves_other_reconcile_work(monkeypatch, raw, default):
    if raw is None:
        monkeypatch.delenv('BATCH_PIPELINE_SERVING_PROJECTION_SWEEP', raising=False)
    else:
        monkeypatch.setenv('BATCH_PIPELINE_SERVING_PROJECTION_SWEEP', raw)
    service = serving.Serving(MemoryStore(), projector=Mock(), metrics=Mock())
    service._maintain = Mock()
    service._reconcile_owner = Mock(return_value=['followup'])
    service.merge.held_owners.add('held')
    service.drain_owner = Mock()
    monkeypatch.setattr(serving, 'owner_chain_projection_enabled', lambda: True)
    assert service.reconcile(periodic=True, owner_id='wake', recovered='unit') == ['followup']
    assert service.projector.sweep.call_count == int(default)
    service._maintain.assert_called_once_with(
        recover_quarantine=False, recovery_caller=RecoveryCaller.SERVING, run_held_expiry=True
    )
    service._reconcile_owner.assert_called_once_with('wake', 'unit')
    service.drain_owner.assert_called_once_with('held')
    service.metrics.refresh.assert_called_once()


@pytest.mark.parametrize(
    'name,reader,default,minimum,maximum',
    [
        ('BATCH_PIPELINE_MAX_OWNER_DRAINS', config.max_owner_drains, 8, 1, 16),
    ],
)
@pytest.mark.parametrize('raw', [None, '', 'bad', '2.5', '-10', '0', '1', '3', '999'])
def test_owner_drain_numeric_env_bounds(monkeypatch, name, reader, default, minimum, maximum, raw):
    if raw is None:
        monkeypatch.delenv(name, raising=False)
    else:
        monkeypatch.setenv(name, raw)
    expected = default if raw in (None, '', 'bad', '2.5') else max(minimum, min(int(raw), maximum))
    assert reader() == expected


@pytest.mark.parametrize('raw,expected', [(None, 8), ('bad', 8), ('', 8), ('0', 1), ('999', 16), ('16', 16)])
def test_owner_drain_module_capacity_from_env(monkeypatch, raw, expected):
    try:
        with monkeypatch.context() as patch:
            if raw is None:
                patch.delenv('BATCH_PIPELINE_MAX_OWNER_DRAINS', raising=False)
            else:
                patch.setenv('BATCH_PIPELINE_MAX_OWNER_DRAINS', raw)
            importlib.reload(projection_drain)
            assert projection_drain.MAX_OWNER_DRAINS == expected
    finally:
        importlib.reload(projection_drain)
