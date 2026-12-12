"""Keep the historical 4/16 retune witnesses separate from the production 6/24 bounds.

The ceiling of 24 is a target until applied: it follows the node pool maximum.
"""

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
    # #25842 raised the live floor to six. The weekday-peak floor of twelve (2026-12-01) never
    # reached prod and the floor is six again (2026-12-09, owner decision on cost). The ceiling
    # is 24 (a target of 2026-12-01 that follows the pool maximum, superseding David's 12 of the
    # same day). This fixture's volume never asks for a seventh worker.
    assert FRONTIER.cfg['min_replicas'] == 6
    assert FRONTIER.cfg['max_replicas'] == 24
    assert result['mean'] == 6
    assert result['max'] == 6
    assert result['hot'] == 0
    assert result['floor']


def test_historical_full_volume_sensitivity_retains_the_leads_hot_minute_budget():
    # A synthetic 3.7x fleet-total model, not full-volume qualification. At cap16
    # even the prior 32/0.5 shape has hot minutes; never call this zero-hot safe.
    # This is the historical 4/16 retune witness. The production 6/24 bounds
    # have their own model reading below; neither is full-volume qualification.
    result = FRONTIER.stats(FRONTIER.full, HISTORICAL_CFG)
    assert result['mean'] == pytest.approx(11.46, abs=0.01)
    assert result['max'] == 16
    assert result['hot'] <= 7
    assert result['floor']


def test_historical_full_volume_step_has_bounded_wait_and_catch_up():
    worst, caught = FRONTIER.r._step_load(HISTORICAL_CFG['ready_target'], 10, HISTORICAL_CFG, base=4.05, high=12)
    assert worst <= 10
    assert caught is not None and caught <= 25


def test_full_volume_model_with_a_ceiling_of_24_uses_the_room_above_twelve():
    # The same synthetic 3.7x model at the production floor of 6 with the ceiling of 24 (pinned
    # here, so a ceiling rollback in the values leaves this reading in place). A fleet capped
    # at 12 has twelve hot minutes; with room to 24 the model peaks at 18 workers and has two.
    # What the floor costs in this model: starting from 12 instead of 6 gives ten hot minutes
    # capped and none with room to 24 (mean 14.64), and the step below is caught in 12 minutes
    # with a worst wait under one minute.
    # The model adds two workers a minute and they serve at once. Production L4 nodes arrived
    # at about one an hour while the fleet was short (16-30 Nov 2026), so this shows what the
    # ceiling permits, not what a real peak gets, and it is not full-volume qualification.
    capped_cfg = dict(FRONTIER.cfg, max_replicas=12)
    ceiling_cfg = dict(FRONTIER.cfg, max_replicas=24)
    capped = FRONTIER.stats(FRONTIER.full, capped_cfg)
    assert capped['max'] == 12
    assert capped['hot'] == 12
    result = FRONTIER.stats(FRONTIER.full, ceiling_cfg)
    assert result['mean'] == pytest.approx(12.30, abs=0.01)
    assert result['max'] == 18
    assert result['hot'] == 2
    assert result['floor']
    # The 4.05 -> 12 chain s/s step that a fleet held at 12 never catches up with (12 workers
    # serve 11.16) is caught in 13 minutes here, under the model's five-minute provisioning.
    assert FRONTIER.r._step_load(capped_cfg['ready_target'], 10, capped_cfg, base=4.05, high=12)[1] is None
    worst, caught = FRONTIER.r._step_load(ceiling_cfg['ready_target'], 10, ceiling_cfg, base=4.05, high=12)
    assert worst <= 4
    assert caught == 13
