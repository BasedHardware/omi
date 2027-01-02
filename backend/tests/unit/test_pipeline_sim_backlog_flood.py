"""A flood of settled backlog must not consume the capacity fresh projection needs.

The arm runs at the shipped release and scheduler defaults and is judged against a
same-seed no-flood baseline.
"""

import json
import os
from pathlib import Path

import pytest

from testing.pipeline_sim.backlog_flood import BacklogFloodSimulation, fresh_baseline, run_backlog_flood
from testing.pipeline_sim.scenarios import backlog_flood_fresh_latency


@pytest.fixture(scope='module')
def held():
    baseline = fresh_baseline(BacklogFloodSimulation(backlog_flood_fresh_latency(1, flood=False)).run())
    return run_backlog_flood(backlog_flood_fresh_latency(1), baseline_summary=baseline)


def _flood(sample):
    return sample['sim']['backlog_flood']


def test_flood_shape_exercises_steady_fresh_load_and_both_stored_routes(held):
    flood = _flood(held)
    assert held['sim']['path'] == 'batch'
    assert flood['fresh_owners'] >= 60
    assert flood['fresh_flooded_owners'] * 3 == flood['flooded_owners']
    assert flood['flooded_owners'] >= 30
    assert flood['flooded_to_steady_hourly_ratio'] >= 20
    assert flood['backlog_routes'] == {'parakeet': 396, 'provider': 7524}
    assert held['sim']['paid_fallback_calls'] == 360


def test_held_fresh_latency_is_baseline_plus_noise_and_depth_is_bounded(held):
    flood = _flood(held)
    assert held['verdict_code'] == 0
    assert flood['fresh_pending'] == 0
    assert flood['fresh_p50_ratio'] <= 1.1
    assert flood['fresh_p90_ratio'] <= 1.1
    assert flood['max_own_backlog_rows_ahead_of_fresh'] <= 16
    assert flood['held_result_ready'] == flood['backlog_routes']['provider']
    assert flood['owner_chain_valid'] is True


def test_seed_one_metrics_match_the_deterministic_golden(held):
    golden_path = Path(__file__).parent / 'fixtures' / 'pipeline_sim_goldens' / 'backlog_flood' / 'fresh_latency.json'
    observed = {'held_15': _flood(held)}
    if os.getenv('PIPELINE_GOLDEN_UPDATE') == '1':
        golden_path.write_text(json.dumps(observed, indent=2, sort_keys=True) + '\n')
    golden = json.loads(golden_path.read_text())
    assert observed == golden


def test_gated_is_the_explicit_step_four_seam_without_faking_a_meter():
    with pytest.raises(ValueError, match='reserved for the step-4 commit gate'):
        run_backlog_flood(backlog_flood_fresh_latency(1, release='gated'))
