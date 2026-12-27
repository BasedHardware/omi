"""Builder pass stage timing (utils/conversations/v3/pass_timing.py): measurement only."""

import asyncio
import logging
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from prometheus_client import REGISTRY

from scripts.check_prometheus_gmp_keep import effective_rules
from utils.conversations.v3 import handoff, pass_timing

BACKEND = Path(__file__).parents[2]
METRIC = 'omi_conversations_v3_pass_stage_seconds'


def _count(caller, stage):
    return REGISTRY.get_sample_value(f'{METRIC}_count', {'caller': caller, 'stage': stage}) or 0


def _sum(caller, stage):
    return REGISTRY.get_sample_value(f'{METRIC}_sum', {'caller': caller, 'stage': stage}) or 0


@pytest.fixture
def clock(monkeypatch):
    now = [100.0]
    # Only the module's own reference: the event loop keeps the real clock.
    monkeypatch.setattr(pass_timing, 'time', SimpleNamespace(monotonic=lambda: now[0]))
    return now


def test_a_chain_observes_each_stage_it_reached_once_and_sums_follow_up_passes(clock):
    @pass_timing.measured
    async def run(uid, *, lane=handoff.BACKGROUND, _pass=0):
        clock[0] += 1
        pass_timing.mark('lease')
        clock[0] += 2
        pass_timing.mark('outline')
        if _pass == 0:
            clock[0] += 3  # the first pass's own tail: not the follow-up pass's lease
            pass_timing.mark('tail')
            return await run(uid, lane=lane, _pass=1)
        clock[0] += 4
        return 'committed'

    before = {stage: (_count('builder', stage), _sum('builder', stage)) for stage in (*pass_timing.STAGES, 'total')}
    assert asyncio.run(run('u')) == 'committed'
    after = {stage: (_count('builder', stage), _sum('builder', stage)) for stage in (*pass_timing.STAGES, 'total')}
    moved = {stage: (after[stage][0] - before[stage][0], after[stage][1] - before[stage][1]) for stage in after}
    assert moved['lease'] == (1, 2.0)
    assert moved['outline'] == (1, 4.0)
    assert moved['tail'] == (1, 7.0)
    assert moved['total'] == (1, 13.0)
    assert moved['commit'] == (0, 0.0)  # never reached: not observed as zero
    assert pass_timing._clock.get() is None


def test_the_caller_label_tells_a_user_end_from_a_background_pass():
    assert pass_timing.caller_of({'lane': handoff.USER}) == 'user'
    assert pass_timing.caller_of({'background': True}) == 'builder'
    assert pass_timing.caller_of({'on_open': True, 'lane': handoff.USER}) == 'on_open'
    assert pass_timing.caller_of({'derive': True}) == 'backfill'


def test_a_slow_chain_logs_its_stages_without_the_account_id(clock, caplog):
    @pass_timing.measured
    async def run(uid, **kwargs):
        clock[0] += pass_timing.SLOW_SECONDS
        pass_timing.mark('outline')
        return 'committed'

    with caplog.at_level(logging.INFO, logger=pass_timing.logger.name):
        asyncio.run(run('account-uid', lane=handoff.USER))
        (line,) = [record.getMessage() for record in caplog.records]
        caplog.clear()

        @pass_timing.measured
        async def fast(uid):
            pass_timing.mark('lease')
            return 'busy'

        asyncio.run(fast('account-uid'))
        assert not caplog.records
    assert 'caller=user outcome=committed' in line and 'outline_ms=10000' in line and 'total_ms=10000' in line
    assert 'account-uid' not in line


def test_a_raising_pass_is_still_observed_and_a_broken_meter_never_fails_the_pass(clock, monkeypatch):
    @pass_timing.measured
    async def run(uid):
        clock[0] += 1
        raise RuntimeError('boom')

    before = _count('builder', 'total')
    with pytest.raises(RuntimeError):
        asyncio.run(run('u'))
    assert _count('builder', 'total') == before + 1

    monkeypatch.setattr(pass_timing, '_finish', lambda *a: (_ for _ in ()).throw(ValueError('meter')))

    @pass_timing.measured
    async def fine(uid):
        return 'committed'

    assert asyncio.run(fine('u')) == 'committed'
    pass_timing.mark('lease')  # outside a pass: nothing happens


def test_the_builder_pass_marks_every_stage_in_order():
    source = (BACKEND / 'utils/conversations/v3/service.py').read_text()
    assert '@pass_timing.measured\nasync def reconcile(' in source
    marks = tuple(re.findall(r"pass_timing\.mark\('(\w+)'\)", source))
    # Each stage once, in order, plus ``tail`` before each of the two follow-up passes.
    assert tuple(mark for mark in marks if mark != 'tail') == pass_timing.STAGES[:-1]
    assert marks.count('tail') == 2 and marks[-1] == 'tail'


@pytest.mark.parametrize('profile', ['cloud_run_gmp_sync.yaml', 'cloud_run_gmp_backend_sync.yaml'])
def test_the_histogram_survives_the_sync_scrape_allow_list(profile):
    config = yaml.safe_load((BACKEND / 'deploy' / profile).read_text())
    rules = [
        rule['regex']
        for rule in effective_rules(config['spec']['endpoints'][0]['metricRelabeling'])
        if rule['action'] == 'keep'
    ]
    for suffix in ('bucket', 'count', 'sum'):
        assert any(re.fullmatch(rule, f'{METRIC}_{suffix}') for rule in rules)
