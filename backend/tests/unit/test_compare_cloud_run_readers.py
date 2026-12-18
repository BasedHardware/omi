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
    assert row['candidate_only_firing'] == 2 and not row['live_only_firing']
    assert row['no_data'] == 'NoData' and not row['before_firing']
    assert not row['after_pending'] and not row['shared_empty']


def test_live_policy_drift_rejected_before_queries():
    rule = RULES['omi-census-snapshot-blind']
    with pytest.raises(replay.Unproven, match='policy drift'):
        replay.compare(dict(rule, **{'for': '0s'}), rule, 0, 600, 60, 0)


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


def test_snapshot_route_drift_still_blocks_matching_decisions():
    rule = RULES['omi-census-snapshot-blind']
    old = dict(rule, notification_settings=dict(rule['notification_settings'], receiver='live page'))
    row = replay.compare(old, rule, 0, 120, 60, 0, lambda node, ticks: {t: {(): [1]} for t in ticks})
    assert row['route_diff'] and not row['firing_diff']
    assert row['before_firing'] == row['after_firing'] == 3


def test_grouped_idle_export_with_omitted_zero_hold_is_still_unproven_when_empty():
    rule = RULES['omi-batch-idle-50d']
    old = {k: v for k, v in rule.items() if k not in ('ruleGroup', 'for', 'keep_firing_for')}
    old['notification_settings'] = dict(old['notification_settings'], repeat_interval='240m')
    group = {'name': rule['ruleGroup'], 'rules': [old]}
    before = replay.live_rules({'groups': [group]})[rule['uid']]
    row = replay.compare(before, rule, 0, 120, 60, 50, lambda node, ticks: {})
    assert row['shared_empty'] == row['ticks'] == 2
    assert not row['route_diff']


def test_warning_chunks_preserve_phase_and_propagate_proxy_error(monkeypatch):
    node = RULES['omi-slo-chat-warning']['data'][0]
    monkeypatch.setenv('MONITOR_GRAFANA_TOKEN', 'fixture')
    calls = []

    def read(url, expr, start, end, step, token):
        calls.append((start, end, step))
        if len(calls) == 2:
            raise replay.Unproven('query HTTP status 502')
        return {'status': 'success', 'data': {'resultType': 'matrix', 'result': [], 'stats': {}}}

    monkeypatch.setattr(replay, 'query_range', read)
    with pytest.raises(replay.Unproven, match='502'):
        replay.read_frames(node, range(17, 1000, 60))
    assert calls == [(17, 857, 60), (917, 977, 60)]


@pytest.mark.parametrize(
    'uid, phase, hold, paused, healthy, breach',
    [
        ('omi-batch-unit-unpublished-2h', 20, 5, False, {'A': 7200, 'B': 10, 'C': 0, 'F': 10}, {'A': 7201}),
        ('omi-pipeline-projection-drain-stall', 50, 15, True, {'A': 0, 'B': 9, 'C': 0}, {'C': 1}),
    ],
)
def test_one_clear_tick_restarts_the_full_hold(uid, phase, hold, paused, healthy, breach):
    rule = RULES[uid]
    assert rule['isPaused'] is paused
    ticks = range(phase, phase + 60 * (2 * hold + 3), 60)
    gap = ticks[hold + 1]

    def read(node, ticks):
        return {t: {(): [(healthy if t == gap else healthy | breach)[node['refId']]]} for t in ticks}

    rows = list(replay.decisions(rule, ticks, read))
    assert rows[hold]['firing'] and rows[hold + 1]['recovered']
    assert all(row['pending'] and not row['firing'] for row in rows[hold + 2 : -1])
    assert rows[-1]['firing']


def test_chat_reports_both_directions_even_when_firing_totals_match():
    rule = RULES['omi-slo-chat-critical']
    old = dict(rule, data=[dict(rule['data'][0], datasourceUid='prometheus'), *rule['data'][1:]])

    def read(node, ticks):
        local = node['datasourceUid'] == 'prometheus'
        return {t: {(): [int((t < 60) == local)]} for t in ticks}

    row = replay.compare(old, rule, 0, 360, 60, 0, read)
    assert row['before_firing'] == row['after_firing'] == 1
    assert row['live_only_firing'] == row['candidate_only_firing'] == 1
    assert row['firing_diff'] == 2


@pytest.mark.parametrize('present', [True, False])
def test_live_only_age_rule_blocks_removal_even_if_reader_matches(tmp_path, monkeypatch, capsys, present):
    uid = 'omi-slo-chat-critical'
    age = 'omi-census-age-test'
    monkeypatch.setattr(replay.census_age_retirement, 'reviewed', lambda: {age: 'reviewed'})
    rule = RULES[uid]
    baseline = dict(rule, data=[])
    live = [rule, {'uid': age, 'isPaused': False}] if present else [rule]
    for name, data in [
        ('baseline', [baseline]),
        ('live', live),
        ('schedule', {uid: {'interval': 60, 'anchor': 0}}),
        ('alert-rules.json', [rule]),
    ]:
        (tmp_path / name).write_text(json.dumps(data))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(replay, 'MONITORING', tmp_path)
    monkeypatch.setenv('MONITOR_GRAFANA_TOKEN', 'fixture')
    monkeypatch.setattr(replay, 'compare', lambda *args: {'uid': uid, 'shared_empty': 0, 'firing_diff': 0})
    args = 'replay --baseline baseline --live live --schedule schedule --start 0 --end 60'
    monkeypatch.setattr(replay.sys, 'argv', args.split())
    assert replay.main() == 1
    blocked, matched = map(json.loads, capsys.readouterr().out.splitlines())
    assert blocked['uid'] == age and blocked['blocked']
    assert matched['uid'] == uid
