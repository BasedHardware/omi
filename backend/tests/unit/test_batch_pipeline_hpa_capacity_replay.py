"""Keep the historical 4/16 retune witnesses separate from the live 12/12 bounds."""

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / 'scripts' / 'batch_pipeline_hpa_frontier.py'
SPEC = importlib.util.spec_from_file_location('hpa_frontier', SCRIPT)
FRONTIER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FRONTIER)
HISTORICAL_CFG = dict(FRONTIER.cfg, min_replicas=4, max_replicas=16)


def test_historical_volume_capacity_retains_the_retune_witness():
    result = FRONTIER.stats(FRONTIER.series, HISTORICAL_CFG)
    assert result['mean'] == pytest.approx(4.34, abs=0.01)
    assert result['max'] == 5
    assert result['hot'] == 0
    assert result['floor']


def test_current_volume_capacity_stays_cool_and_at_the_audited_floor():
    result = FRONTIER.stats(FRONTIER.series, FRONTIER.cfg)
    # #25842 raised the live floor to six; the weekday-peak floor of 2026-12-01 raised it to
    # twelve, the on-demand pool's maximum, and the ceiling of 2026-12-01 (David) matches that
    # pool maximum. At this fixture's volume the fleet never leaves it.
    assert FRONTIER.cfg['min_replicas'] == 12
    assert FRONTIER.cfg['max_replicas'] == 12
    assert result['mean'] == 12
    assert result['max'] == 12
    assert result['hot'] == 0
    assert result['floor']


def test_historical_full_volume_sensitivity_retains_the_leads_hot_minute_budget():
    # A synthetic 3.7x fleet-total model, not full-volume qualification. At cap16
    # even the prior 32/0.5 shape has hot minutes; never call this zero-hot safe.
    # This is the historical 4/16 retune witness. Full-volume capacity at
    # the live 12/12 bounds needs a separate assessment.
    result = FRONTIER.stats(FRONTIER.full, HISTORICAL_CFG)
    assert result['mean'] == pytest.approx(11.46, abs=0.01)
    assert result['max'] == 16
    assert result['hot'] <= 7
    assert result['floor']


def test_historical_full_volume_step_has_bounded_wait_and_catch_up():
    worst, caught = FRONTIER.r._step_load(HISTORICAL_CFG['ready_target'], 10, HISTORICAL_CFG, base=4.05, high=12)
    assert worst <= 10
    assert caught is not None and caught <= 25
