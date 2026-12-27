"""Archive delivery leadership and gauge ownership."""

import asyncio
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import yaml

from scripts.check_prometheus_gmp_keep import effective_rules
from utils.batch_pipeline import archive_followup as follow, serving


@pytest.mark.asyncio
async def test_residual_lease_sweeps_when_serving_off(monkeypatch):

    monkeypatch.setenv('BATCH_PIPELINE_SERVING_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_RESIDUAL_LOOPS_WHEN_SERVING_OFF', 'true')
    monkeypatch.setenv('SYNC_ARCHIVE_FOLLOWUP_ENABLED', 'true')
    monkeypatch.setattr(serving, 'serving_for_stage', lambda _: SimpleNamespace(store=Mock()))
    monkeypatch.setattr(
        serving, 'LeaderLease', lambda *a, **kw: SimpleNamespace(seconds_left=lambda: 0, acquire=lambda: True)
    )
    stop = asyncio.Event()

    async def tick(lease):
        stop.set()
        return True

    monkeypatch.setattr(follow, 'sweep', tick)
    monkeypatch.setattr(serving, 'current_stage', lambda: 'prod')
    await asyncio.wait_for(serving._supervise_archive_followup(stop), timeout=3)
    assert stop.is_set()


@pytest.mark.parametrize('enabled', [True, False])
@pytest.mark.asyncio
async def test_losing_lease_or_disabling_revokes_published_counts(monkeypatch, enabled):
    monkeypatch.setenv('SYNC_ARCHIVE_FOLLOWUP_ENABLED', str(enabled).lower())
    monkeypatch.setattr(serving, 'serving_for_stage', lambda _: SimpleNamespace(store=Mock()))
    monkeypatch.setattr(serving, 'current_stage', lambda: 'prod')
    leader = Mock()
    leader.seconds_left.return_value = 0
    leader.acquire.return_value = False
    monkeypatch.setattr(serving, 'LeaderLease', lambda *a, **kw: leader)
    follow.publish_report([('waiting', 3, 60, 1)])
    gauges = (follow.WAITING, follow.OLDEST, follow.OVERDUE)
    assert all(next(iter(g.collect())).samples for g in gauges)
    stop = asyncio.Event()

    async def check():
        assert all(not next(iter(g.collect())).samples for g in gauges)
        stop.set()

    monkeypatch.setattr(stop, 'wait', check)
    await serving._supervise_archive_followup(stop)
    assert leader.acquire.called is enabled


@pytest.mark.parametrize('profile', ['sync', 'backend_sync', 'backend_integration'])
def test_archive_metrics_survive_scrape_rules(profile):
    config = Path(__file__).resolve().parents[2] / 'deploy' / f'cloud_run_gmp_{profile}.yaml'
    rules = effective_rules(yaml.safe_load(config.read_text())['spec']['endpoints'][0]['metricRelabeling'])
    assert any(rule['action'] == 'keep' for rule in rules)
    for suffix in ('waiting_rows', 'oldest_seconds', 'overdue_rows', 'deleted_total'):
        name = f'omi_sync_archive_{suffix}'
        for rule in rules:
            if rule['action'] in ('keep', 'drop'):
                value = rule.get('separator', ';').join(
                    name if key == '__name__' else '' for key in rule['sourceLabels']
                )
                matched = re.fullmatch(rule['regex'], value) is not None
                assert matched == (rule['action'] == 'keep'), (profile, name, rule['action'])
