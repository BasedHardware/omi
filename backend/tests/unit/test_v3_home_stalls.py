"""Synthetic lease, recording, recovery and fleet scrape evidence."""

import json
import shutil
import subprocess
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from utils.sync import v3_home_stalls as census

NOW = census.INCIDENT + timedelta(days=2)
CUTOFF = NOW - census.WINDOW


def lease(uid, reason):
    ref = SimpleNamespace(path=f'users/{uid}/conversation_v3_leases/builder')
    return SimpleNamespace(reference=ref, to_dict=lambda: {'v3_blocked_reason': reason})


def pending(at):
    return SimpleNamespace(read_time=NOW, create_time=at, to_dict=lambda: {'v3_pending_since': at})


@pytest.fixture
def evidence(monkeypatch):
    monkeypatch.setenv('V3_HOME_STALL_CENSUS_ENABLED', 'true')
    census.PEOPLE.clear()
    census.OBSERVED.clear()
    rows = SimpleNamespace(
        builders=[lease('first', 'document_too_large')],
        oldest=CUTOFF,
        latest=NOW - timedelta(minutes=1),
        cards=[],
    )
    monkeypatch.setattr(census.store, 'blocked_builders', lambda client: rows.builders)
    monkeypatch.setattr(
        census.store,
        'pending_edge',
        lambda client, uid, newest: [pending(rows.latest if newest else rows.oldest)],
    )
    monkeypatch.setattr(census.store, 'recent_cards', lambda client, uid, cutoff: rows.cards)
    return rows


async def sample(now=NOW):
    return await census.measure(firestore_client=object(), now=now)


async def test_distinct_people_at_threshold_and_recovery(evidence):
    evidence.builders.extend(
        [
            lease('first', 'target_deleted'),
            lease('first', 'document_too_large'),
            lease('second', 'v3_derived_budget'),
            lease('second', 'v3_source_closure_budget'),
            lease('third', 'target_deleted'),
            lease('fourth', 'unexpected-private-value'),
        ]
    )
    assert await sample() == {'held': 0, 'new': 4}
    samples = census.PEOPLE.collect()[0].samples
    assert len(samples) == 8
    assert {s.labels['reason'] for s in samples if s.value == 1} == set(census.REASONS)
    evidence.cards = [SimpleNamespace(to_dict=lambda: {'status': 'completed'})]
    assert await sample() == {'held': 0, 'new': 0}
    assert not any(s.value for s in census.PEOPLE.collect()[0].samples)
    evidence.cards.clear()
    evidence.builders.clear()
    assert await sample() == {'held': 0, 'new': 0}


async def test_held_is_separate_and_requires_continuing_intake(evidence):
    evidence.oldest = census.INCIDENT - census.WINDOW
    evidence.cards = [SimpleNamespace(to_dict=lambda: {'deleted': True})]
    assert await sample() == {'held': 1, 'new': 0}
    evidence.latest = CUTOFF
    assert await sample() == {'held': 0, 'new': 0}
    evidence.latest = NOW
    evidence.oldest = CUTOFF + timedelta(microseconds=1)
    assert await sample() == {'held': 0, 'new': 0}


async def test_repending_an_old_source_cannot_mimic_an_arrival(evidence, monkeypatch):
    retry = pending(NOW)
    retry.create_time = CUTOFF
    latest = [retry]
    monkeypatch.setattr(
        census.store, 'pending_edge', lambda client, uid, newest: latest if newest else [pending(CUTOFF)]
    )
    assert await sample() == {'held': 0, 'new': 0}
    latest.append(pending(NOW - timedelta(minutes=1)))
    assert await sample() == {'held': 0, 'new': 1}
    latest[:] = [retry] * (census.store.MAX_ARRIVALS + 1)
    assert await sample() == {}


async def test_incomplete_pass_never_refreshes_or_zeroes(evidence, monkeypatch):
    assert await sample() == {'held': 0, 'new': 1}
    later = NOW + timedelta(hours=1)
    evidence.builders.append(lease('second', 'target_deleted'))
    evidence.latest = None
    assert await sample(later) == {}
    evidence.latest = NOW
    evidence.cards = [SimpleNamespace(to_dict=lambda: {'deleted': True})] * (census.store.MAX_CARDS + 1)
    assert await sample(later) == {}
    evidence.cards.clear()
    evidence.builders *= census.store.MAX_BUILDERS
    assert await sample(later) == {}
    monkeypatch.setenv('V3_HOME_STALL_CENSUS_ENABLED', 'false')
    evidence.builders.clear()
    assert await sample(later) == {}
    assert census.OBSERVED.collect()[0].samples[0].value == NOW.timestamp()
    assert sum(s.value for s in census.PEOPLE.collect()[0].samples) == 1


def test_alert_fires_clears_and_detects_blindness(tmp_path):
    promtool = shutil.which('promtool')
    if not promtool:
        pytest.skip('promtool required')
    rule = json.loads((Path(__file__).parents[2] / 'charts/monitoring/alerts/v3-home-stalls.json').read_text())[0]
    query, _, threshold = rule['data']
    assert threshold['model']['conditions'][0]['evaluator'] == {'params': [0], 'type': 'gt'}
    inputs = []
    for replica, stamp in [('old', '0 0 0'), ('next', '_ 60 120')]:
        inputs.append(
            {'series': f'omi_v3_home_stalls_observed_at_seconds{{scope="all",instance="{replica}"}}', 'values': stamp}
        )
        for i, reason in enumerate(census.REASONS):
            values = '2 2 2' if replica == 'old' and i == 0 else '0 0 0'
            if replica == 'next' and i == 3:
                values = '_ _ 0'
            inputs.append(
                {
                    'series': f'omi_v3_home_stalled_people{{state="new",reason="{reason}",instance="{replica}"}}',
                    'values': values,
                }
            )
    inputs.append(
        {'series': 'omi_v3_home_stalled_people{state="held",reason="other",instance="next"}', 'values': '7 7 7'}
    )
    checks = [
        {'expr': query['model']['expr'], 'eval_time': at, 'exp_samples': [{'labels': '{}', 'value': value}]}
        for at, value in [('0m', 2), ('1m', 1), ('2m', 0), ('245m', 1)]
    ]
    path = tmp_path / 'home.yml'
    path.write_text(json.dumps({'tests': [{'interval': '1m', 'input_series': inputs, 'promql_expr_test': checks}]}))
    subprocess.run([promtool, 'test', 'rules', str(path)], check=True, timeout=10)
