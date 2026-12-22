"""Read-only replay must distinguish missing data, a true condition, and a held page."""

import json

import pytest

from scripts import compare_cloud_run_readers as replay

RULES = {r['uid']: r for r in json.loads((replay.MONITORING / 'alert-rules.json').read_text())}


@pytest.mark.parametrize('uid', sorted(replay.census_age_retirement.reviewed()))
def test_unknown_age_holds_prior_decision_and_real_zero_recovers(uid):
    rule = RULES[uid]
    threshold = int(rule['data'][1]['model']['expression'].removeprefix('$A > '))
    # Missing and -1 both produce empty PromQL frames (cloud_run_readers.py).
    frames = {60: {(): [threshold + 1]}, 2160: {(): [threshold + 1]}, 2220: {(): [0]}}
    rows = list(replay.decisions(rule, range(0, 2280, 60), lambda node, ticks: frames))
    assert not any(rows[0].values())
    assert rows[1]['condition'] and rows[1]['pending']
    assert all(not r['condition'] and not r['coverage'] and not r['recovered'] for r in rows[2:36])
    assert all(r['pending'] and not r['firing'] for r in rows[2:11])
    # Grafana 13.1.3 keeps the original 10m deadline through NoData.
    assert all(r['firing'] and not r['pending'] for r in rows[11:37])
    assert rows[36]['condition'] and rows[36]['coverage']
    assert rows[37]['coverage'] and rows[37]['recovered'] and not rows[37]['firing']


def test_pending_age_cancels_only_on_a_real_clear_and_restarts_from_next_breach():
    rule = RULES['omi-census-age-b-ready_runnable']
    frames = {0: {(): [7201]}, 540: {(): [7200]}, 600: {(): [7201]}}
    rows = list(replay.decisions(rule, range(0, 1201, 60), lambda node, ticks: frames))
    assert rows[8]['pending'] and not rows[9]['pending'] and not rows[9]['firing']
    assert rows[19]['pending'] and rows[20]['firing']


@pytest.mark.parametrize('missing', [16, 17, 23, 24])
def test_runnable_replay_exposes_old_firing_interruption_and_marks_unknown(missing):
    rule = RULES['omi-census-age-b-ready_runnable']
    node = rule['data'][0]
    expr = node['model']['expr'].replace(' >= 0) and', ') and') + ' or vector(0)'
    old_node = dict(node, datasourceUid='prometheus', model=dict(node['model'], expr=expr))
    old = dict(rule, noDataState='OK', data=[old_node, *rule['data'][1:]])
    assert replay.selectors(old) == [expr.removesuffix(' or vector(0)') + ' >= 0']
    assert replay.selectors(rule) == [node['model']['expr']]

    def read(query, ticks):
        local = query['datasourceUid'] == 'prometheus'
        return {t: {(): [0 if 0 <= t < missing * 60 else 7201]} for t in ticks if local or not 0 <= t < missing * 60}

    row = replay.compare(old, rule, 0, (missing + 10) * 60, 60, 0, read)
    assert row['no_data'] == 'OK' and row['candidate_no_data'] == 'KeepLast'
    assert row['coverage_diff'] == missing and not row['route_diff']
    assert row['after_firing'] == row['ticks'] and not row['after_recovered']
    assert row['before_recovered'] == 1 and row['candidate_only_firing'] == missing + 10
    with pytest.raises(replay.Unproven, match='policy drift'):
        replay.compare(rule, old, 0, 600, 60, 0, read)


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


def test_snapshot_fires_immediately_above_900_and_recovers_on_a_recent_pass():
    rule = RULES['omi-census-snapshot-blind']
    ages = {0: {(): [900]}, 60: {(): [901]}, 120: {(): [1]}}
    rows = list(replay.decisions(rule, range(0, 121, 60), lambda node, ticks: ages))
    assert not rows[0]['firing'] and not rows[0]['pending']
    assert rows[1]['firing'] == {()}
    assert rows[2]['recovered'] == {()}


def test_snapshot_route_drift_still_blocks_matching_decisions():
    rule = RULES['omi-census-snapshot-blind']
    old = dict(rule, notification_settings=dict(rule['notification_settings'], receiver='live page'))
    row = replay.compare(old, rule, 0, 120, 60, 0, lambda node, ticks: {t: {(): [901]} for t in ticks})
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


def test_warning_chunks_preserve_phase_and_retry_502_once(monkeypatch):
    node = RULES['omi-slo-chat-warning']['data'][0]
    monkeypatch.setenv('MONITOR_GRAFANA_TOKEN', 'fixture')
    calls = []

    def read(url, expr, start, end, step, token):
        calls.append((start, end, step))
        if len(calls) == 2:
            raise replay.Unproven('query HTTP status 502')
        return {'status': 'success', 'data': {'resultType': 'matrix', 'result': [], 'stats': {}}}

    monkeypatch.setattr(replay, 'query_range', read)
    assert replay.read_frames(node, range(17, 1000, 60)) == {}
    assert calls == [(17, 857, 60), (917, 977, 60), (917, 917, 60), (977, 977, 60)]

    def fail(*args):
        raise replay.Unproven('query HTTP status 502')

    monkeypatch.setattr(replay, 'query_range', fail)
    with pytest.raises(replay.Unproven, match='gmp-cloud-run/A 17..377: query HTTP status 502'):
        replay.read_frames(node, range(17, 1000, 60))


def test_idle_null_matrix_names_failed_chunk_without_reporting_parity(monkeypatch):
    node = RULES['omi-batch-idle-50d']['data'][0]
    monkeypatch.setenv('MONITOR_GRAFANA_TOKEN', 'fixture')
    payload = {'status': 'success', 'data': {'resultType': 'matrix', 'result': None}}
    monkeypatch.setattr(replay, 'query_range', lambda *args: payload)
    with pytest.raises(replay.Unproven, match='gmp-cloud-run/A 50..110: null matrix'):
        replay.read_frames(node, range(50, 120, 60))


def test_control_probes_keep_the_actual_scopes_and_missing_numerators():
    selected = {uid: replay.selectors(r) for uid, r in RULES.items() if replay.selectors(r)}
    assert len(selected) == 11 + 27
    for uid in replay.census_age_retirement.reviewed():
        (expr,) = selected[uid]
        assert 'or vector' not in expr and ' < 1800' in expr
    assert all('project_id="based-hardware"' in expr for exprs in selected.values() for expr in exprs)
    assert any('mode="enqueue_uncertain"' in s for s in selected['bfobs1syncenq01'])
    assert any('outcome!="success"' in s for s in selected['omi-sync-total-failure-share-ceiling'])
    assert any('leg="idle_backlog"' in s for s in selected['omi-batch-idle-50d'])
    for uid, exprs in selected.items():
        if uid.startswith('omi-device-'):
            assert len(exprs) == 4
            assert sum('signal="' in s for s in exprs) == 2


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
def test_missing_or_paused_age_reader_blocks_removal(tmp_path, monkeypatch, capsys, present):
    uid = 'omi-slo-chat-critical'
    age = 'omi-census-age-test'
    monkeypatch.setattr(replay.census_age_retirement, 'reviewed', lambda: {age: 'reviewed'})
    rule = RULES[uid]
    baseline = dict(rule, data=[])
    live = [rule, {'uid': age, 'isPaused': True}] if present else [rule]
    for name, data in [
        ('baseline', [baseline]),
        ('live', live),
        ('schedule', {uid: {'interval': 60, 'anchor': 0}}),
        ('alert-rules.json', [rule, dict(rule, uid=age)]),
    ]:
        (tmp_path / name).write_text(json.dumps(data))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(replay, 'MONITORING', tmp_path)
    monkeypatch.setenv('MONITOR_GRAFANA_TOKEN', 'fixture')
    monkeypatch.setattr(replay, 'compare', lambda *args: {'uid': uid, 'shared_empty': 0, 'firing_diff': 0})
    args = 'replay --baseline baseline --live live --schedule schedule --start 0 --end 60'
    monkeypatch.setattr(replay.sys, 'argv', args.split())
    assert replay.main() == 1
    blocked, missing_schedule, matched = map(json.loads, capsys.readouterr().out.splitlines())
    assert missing_schedule['uid'] == age
    assert blocked['uid'] == age and blocked['blocked']
    assert matched['uid'] == uid
