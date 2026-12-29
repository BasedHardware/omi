"""Replay production HPA bounds and pinned historical and sensitivity scenarios."""

import importlib.util
from pathlib import Path

import pytest

from utils.batch_pipeline.metrics import _Census, Priority

SCRIPT = Path(__file__).resolve().parents[2] / 'scripts' / 'batch_pipeline_hpa_frontier.py'
SPEC = importlib.util.spec_from_file_location('hpa_frontier', SCRIPT)
FRONTIER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FRONTIER)
HISTORICAL_CFG = dict(FRONTIER.cfg, min_replicas=4, max_replicas=16)


def test_claimable_queue_sheds_only_parked_demand_and_holds_on_missing_signal():
    config = dict(FRONTIER.cfg, min_replicas=6, max_replicas=24)
    census = _Census(object(), 0, 0, 'lease', {Priority.RECENT: {None: 200, 'behind_privacy': 11_150}})
    ready = census.ready(Priority.RECENT, 11_350)
    assert ready == 200

    def replay(queue, busy=2, start=24):
        series = {'epoch': list(range(0, 220 * 60, 60)), 'ready_units': [queue] * 220, 'busy': [busy] * 220}
        return FRONTIER.r._replay(series, FRONTIER.r._metrics(config, 'busy'), config, start=start)

    assert set(replay(11_350)) == {24}
    trace = replay(ready)
    assert trace[0] == 23 and trace[169] == 7 and trace[170] == trace[-1] == 6
    assert set(replay(None)) == {24}  # stale/missing queue prevents scale-down
    assert replay(None, busy=13.4, start=6)[:3] == [8, 10, 12]
    assert set(replay(ready, busy=13.4)) == {24}
    # Even the corrected signal saturates if reachable inventory exceeds 24 x 41.
    assert set(replay(1_686)) == {24}


@pytest.mark.parametrize('priority', ['FRESH', 'RECENT'])
def test_real_burst_between_censuses_matches_unblocked_scale_up_and_queue_wait(priority):
    config = dict(FRONTIER.cfg, min_replicas=6, max_replicas=24)
    p = Priority[priority]
    census = _Census(object(), 0, 0, 'lease', {p: {'behind_privacy': 11_150}})
    replay = FRONTIER.r
    # One synthetic burst, FIFO within its class. Use the existing retune
    # model's service rate and five-minute provisioning delay. These are
    # simulated waits to claim, not measured end-to-end transcript latency.
    burst = 4_200
    saturation = config['max_replicas'] * config['ready_target']

    def run(signal):
        waits, trace = [], []
        for minute in range(30):
            remaining = burst - len(waits)
            trace.append(signal(remaining))
            series = {'epoch': list(range(0, len(trace) * 60, 60)), 'ready_units': trace, 'busy': [2] * len(trace)}
            replicas = replay._replay(series, replay._metrics(config, 'busy'), config)
            live = replicas[minute - replay.PROVISION_MINUTES] if minute >= replay.PROVISION_MINUTES else 6
            served = int(live * replay.POD_CHAIN_CEILING * replay.UNITS_PER_CHAIN_SECOND * 60)
            waits.extend([minute] * min(served, remaining))
            if len(waits) == burst:
                return replicas, (waits[burst // 2], waits[9 * burst // 10])
        pytest.fail('burst did not drain')

    baseline, percentiles = run(lambda remaining: min(saturation, remaining))
    actual, observed = run(lambda remaining: census.ready(p, 11_150 + min(saturation, remaining)))
    assert actual[:3] == [8, 10, 12] and actual == baseline
    assert observed == percentiles
    assert all(fast < slow for fast, slow in zip(observed, run(lambda _: 0)[1]))


def test_historical_volume_capacity_retains_the_retune_witness():
    result = FRONTIER.stats(FRONTIER.series, HISTORICAL_CFG)
    assert result['mean'] == pytest.approx(4.34, abs=0.01)
    assert result['max'] == 5
    assert result['hot'] == 0
    assert result['floor']


def test_current_volume_capacity_stays_cool_and_at_the_audited_floor():
    result = FRONTIER.stats(FRONTIER.series, FRONTIER.cfg)
    # The production floor is three (SCA-5987, 2026-12-19; six before). This quiet
    # fixture rests on the floor and never needs more than two workers above it.
    assert FRONTIER.cfg['min_replicas'] == 3
    assert FRONTIER.cfg['max_replicas'] == 12
    assert result['mean'] == pytest.approx(3.89, abs=0.01)
    assert result['max'] <= FRONTIER.cfg['min_replicas'] + 2
    assert result['hot'] == 0
    assert result['floor']


def test_historical_full_volume_sensitivity_retains_the_leads_hot_minute_budget():
    # A synthetic 3.7x fleet-total model, not full-volume qualification. At cap16
    # even the prior 32/0.5 shape has hot minutes; never call this zero-hot safe.
    # This is the historical 4/16 retune witness. The 6/12 and 6/24 scenarios
    # have their own model readings below; neither is full-volume qualification.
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
    # The same synthetic 3.7x model at the production floor of 3 with the ceiling of 24 (pinned
    # here, so a ceiling rollback in the values leaves this reading in place). A fleet capped
    # at 12 has fifteen hot minutes (twelve from a floor of 6); with room to 24 the model peaks
    # at 18 workers and has five (two from 6). What the floor costs in this model (read at the
    # floor of 6): starting from 12 instead of 6 gave ten hot minutes capped and none with room
    # to 24 (mean 14.64), and the step below was caught in 12 minutes with a worst wait under
    # one minute.
    # The model adds two workers a minute and they serve at once. Production L4 nodes arrived
    # at about one an hour while the fleet was short (16-30 Nov 2026), so this shows what the
    # ceiling permits, not what a real peak gets, and it is not full-volume qualification.
    capped_cfg = dict(FRONTIER.cfg, max_replicas=12)
    ceiling_cfg = dict(FRONTIER.cfg, max_replicas=24)
    capped = FRONTIER.stats(FRONTIER.full, capped_cfg)
    assert capped['max'] == 12
    assert capped['hot'] == 15
    result = FRONTIER.stats(FRONTIER.full, ceiling_cfg)
    assert result['mean'] == pytest.approx(11.85, abs=0.01)
    assert result['max'] == 18
    assert result['hot'] == 5
    assert result['floor']
    # Room to 24 still beats the 12 cap from the lower floor.
    assert result['hot'] < capped['hot']
    # The 4.05 -> 12 chain s/s step that a fleet held at 12 never catches up with (12 workers
    # serve 11.16) is caught in 15 minutes here (13 from a floor of 6), under the model's
    # five-minute provisioning.
    assert FRONTIER.r._step_load(capped_cfg['ready_target'], 10, capped_cfg, base=4.05, high=12)[1] is None
    worst, caught = FRONTIER.r._step_load(ceiling_cfg['ready_target'], 10, ceiling_cfg, base=4.05, high=12)
    assert worst <= 6
    assert caught == 15
