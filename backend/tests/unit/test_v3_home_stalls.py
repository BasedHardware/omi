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
    monkeypatch.setattr(census, 'time', NOW.timestamp)
    rows = SimpleNamespace(
        aside=[],
        builders=[lease('first', 'document_too_large')],
        oldest=CUTOFF,
        latest=NOW - timedelta(minutes=1),
        cards=[],
    )
    monkeypatch.setattr(census.store, 'set_aside_builders', lambda client: rows.aside)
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


async def test_rule_hidden_card_cannot_clear_a_full_locked_stall(evidence):
    evidence.builders = [lease('first', 'full_locked_held'), lease('first', 'target_deleted')]
    card = {
        'status': 'completed',
        'discarded': False,
        'relevance_decision': {'verdict': 'discard', 'decided_by': 'rule', 'reason': 'filler_only'},
    }
    evidence.cards = [SimpleNamespace(to_dict=lambda: card)]
    assert await sample() == {'held': 0, 'new': 1}
    assert census.PEOPLE.labels('new', 'document_too_large')._value.get() == 1
    evidence.oldest = census.INCIDENT - census.WINDOW
    assert await sample() == {'held': 1, 'new': 0}
    assert census.PEOPLE.labels('held', 'document_too_large')._value.get() == 1
    card['sync_relevance_user_kept'] = True
    assert await sample() == {'held': 0, 'new': 0}


async def test_publish_clock_follows_gauges_and_classification_uses_start(evidence, monkeypatch):
    # This arrival qualifies at the start but ages out during a 70-second scan.
    evidence.latest = CUTOFF + timedelta(seconds=1)
    completed = NOW.timestamp() + 70
    last_gauge = census.AGE.labels('all')
    last_gauge.set(123)
    snapshots = []

    def clock():
        snapshots.append((census.PEOPLE.labels('new', 'document_too_large')._value.get(), last_gauge._value.get()))
        return completed

    monkeypatch.setattr(census, 'time', clock)
    assert await sample() == {'held': 0, 'new': 1}
    assert snapshots == [(1, 0)]
    assert census.OBSERVED.labels('all')._value.get() == completed
    evidence.latest = None
    assert await sample(NOW + timedelta(minutes=2)) == {}
    assert snapshots == [(1, 0)]
    assert census.OBSERVED.labels('all')._value.get() == completed


@pytest.mark.parametrize(
    'interval, clock, missing, complete, expected',
    [
        ('1h', '0 3600 7200', '0 _ 0', '0 0 0', [('0h', 0), ('1h', 1), ('2h', 0)]),
        # Owners' inflight.yml: a previous zero scraped at 3540s during a scan started at 3530s.
        ('1m', '0+0x59 3530+0x6 4020', '0+0x59 _ _ _ _ _ _ _ 0', '0+0x67', [('1h', 1), ('66m', 1), ('67m', 0)]),
    ],
)
def test_missing_bucket_on_same_replica_cannot_reuse_previous_zero(
    tmp_path, interval, clock, missing, complete, expected
):
    promtool = shutil.which('promtool')
    if not promtool:
        pytest.skip('promtool required')
    rule = json.loads((Path(__file__).parents[2] / 'charts/monitoring/alerts/v3-home-stalls.json').read_text())[0]
    inputs = [{'series': 'omi_v3_home_stalls_observed_at_seconds{scope="all",instance="a"}', 'values': clock}]
    for reason in census.REASONS:
        inputs.append(
            {
                'series': f'omi_v3_home_stalled_people{{state="new",reason="{reason}",instance="a"}}',
                'values': missing if reason == 'document_too_large' else complete,
            }
        )
    checks = [
        {'expr': rule['data'][0]['model']['expr'], 'eval_time': at, 'exp_samples': [{'labels': '{}', 'value': value}]}
        for at, value in expected
    ]
    path = tmp_path / 'missing.yml'
    path.write_text(json.dumps({'tests': [{'interval': interval, 'input_series': inputs, 'promql_expr_test': checks}]}))
    subprocess.run([promtool, 'test', 'rules', str(path)], check=True, timeout=10)


def aside(uid, ids, *, expired=(), pulled=()):
    stamps = {rid: NOW - timedelta(hours=24 if rid in expired else 1) for rid in ids}
    return SimpleNamespace(
        reference=lease(uid, None).reference,
        read_time=NOW,
        to_dict=lambda: {
            'v3_size_quarantine': ids,
            'v3_size_quarantine_at': stamps,
            'v3_set_aside_reason': {rid: 'pulled_back' for rid in pulled},
        },
    )


def recording(rid, days, pending=True):
    return SimpleNamespace(
        id=rid,
        exists=True,
        read_time=NOW,
        to_dict=lambda: {
            'source': 'omi',
            'recording': True,
            'v3_pending': pending,
            'v3_pending_since': NOW - timedelta(days=days),
        },
    )


def moving_sample():
    return tuple(metric.labels('all')._value.get() for metric in (census.MOVING, census.RECORDINGS, census.AGE))


async def test_moving_home_counts_people_recordings_and_median_pending_age(evidence, monkeypatch):
    # The second lease's block reason was cleared by a successful commit.
    first = aside('first', ['a', 'a', 'b', 'c', 'old', 'released'], expired=['old'], pulled=['released'])
    evidence.aside = [first, first, aside('second', ['d'])]
    evidence.cards = [SimpleNamespace(to_dict=lambda: {'status': 'completed'})]
    rows = {
        'first': [recording('a', 30), recording('b', 20), recording('c', 40, False)],
        'second': [recording('d', 10)],
    }

    def read(client, uid, ids):
        assert set(ids) == {doc.id for doc in rows[uid]}
        return rows[uid]

    monkeypatch.setattr(census.store, 'held_recordings', read)
    assert await sample() == {'held': 0, 'new': 0}
    assert moving_sample() == (2, 3, 20 * 86400)
    evidence.cards.clear()
    assert await sample() == {'held': 0, 'new': 1}
    assert moving_sample() == (0, 0, 0)


async def test_set_aside_recovery_and_partial_batch(evidence, monkeypatch):
    evidence.aside = [aside('first', ['a', 'b'])]
    evidence.cards = [SimpleNamespace(to_dict=lambda: {'status': 'completed'})]
    rows = [recording('a', 3), recording('b', 0)]  # b became pending again after this hold
    monkeypatch.setattr(census.store, 'held_recordings', lambda *args: rows)
    assert await sample() == {'held': 0, 'new': 0}
    assert moving_sample() == (1, 1, 3 * 86400)
    rows.pop()
    assert await sample(NOW + timedelta(minutes=1)) == {}
    assert moving_sample() == (1, 1, 3 * 86400)
    assert census.OBSERVED.labels('all')._value.get() == NOW.timestamp()
    rows[:] = [recording('a', 3, False), recording('b', 0)]
    assert await sample() == {'held': 0, 'new': 0}
    assert moving_sample() == (0, 0, 0)
    monkeypatch.setattr(census.store, 'MAX_SET_ASIDE_RECORDINGS', 1)
    assert await sample() == {}
