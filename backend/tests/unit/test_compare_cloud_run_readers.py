"""Read-only replay must distinguish missing data, a true condition, and a held page."""

import json

import pytest

from scripts import compare_cloud_run_readers as replay

RULES = {r['uid']: r for r in json.loads((replay.MONITORING / 'alert-rules.json').read_text())}


def test_census_missing_uses_alerting_and_recovers_only_when_complete():
    rule = RULES['omi-census-stocks-blind']
    frames = {960: {(): [0]}}
    rows = list(replay.decisions(rule, range(0, 961, 60), lambda node, ticks: frames))
    assert rows[14]['pending'] and not rows[14]['firing']
    assert rows[15]['firing'] and not rows[15]['coverage']
    assert not rows[16]['firing'] and rows[16]['recovered']


def test_held_age_uses_each_legs_own_hold_and_resets_on_ok_gap():
    rule = RULES['omi-pipeline-held-row-age']
    a, b = (('leg', 'assignment_held'),), (('leg', 'record_pending'),)
    values = {t: {a: [21601], b: [21600 if t == 0 else 21602]} for t in range(0, 601, 60)}
    rows = list(replay.decisions(rule, range(0, 661, 60), lambda node, ticks: values))
    assert rows[10]['pending'] == {b}
    assert rows[10]['firing'] == {a}
    assert rows[11]['recovered'] == {a} and not rows[11]['pending']


def test_chat_comparison_warms_pending_and_preserves_live_phase():
    rule = RULES['omi-slo-chat-critical']

    def read(node, ticks):
        assert ticks[0] == 17 - 360
        return {t: {(): [1]} for t in ticks} if node['datasourceUid'] == 'gmp-cloud-run' else {}

    old_node = dict(rule['data'][0], datasourceUid='prometheus')
    old = dict(rule, data=[old_node, *rule['data'][1:]])
    row = replay.compare(old, rule, 0, 120, 60, 137, read)
    assert row['ticks'] == row['coverage_diff'] == row['firing_diff'] == 2
    assert row['no_data'] == 'NoData' and not row['before_firing']
    assert not row['after_pending'] and not row['shared_empty']


def test_live_policy_drift_rejected_before_queries():
    rule = RULES['omi-census-snapshot-blind']
    with pytest.raises(replay.Unproven, match='policy drift'):
        replay.compare(dict(rule, **{'for': '15m'}), rule, 0, 600, 60, 0)


def test_proxy_empty_result_is_not_a_transport_error(monkeypatch):
    node = RULES['omi-slo-chat-critical']['data'][0]
    monkeypatch.setenv('MONITOR_GRAFANA_TOKEN', 'fixture')
    response = {'status': 'success', 'data': {'resultType': 'matrix', 'result': []}}

    def read(url, *args):
        assert url == replay.GRAFANA_MANAGED_URL
        return response

    monkeypatch.setattr(replay, 'query_range', read)
    assert replay.read_frames(node, range(0, 60, 60)) == {}
    response['warnings'] = ['truncated']
    with pytest.raises(replay.Unproven):
        replay.read_frames(node, range(0, 60, 60))
