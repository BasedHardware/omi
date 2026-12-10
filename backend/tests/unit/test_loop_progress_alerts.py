"""Loop progress alarms (SCA-7910): the overflow-pump stall, scan-loop and error-loop rules."""

import json
import re
from pathlib import Path

import pytest

MONITORING = Path(__file__).resolve().parents[2] / 'charts/monitoring'
UIDS = (
    'omi-batch-overflow-pump-stalled',
    'omi-scan-loop-no-progress',
    'omi-scan-loop-pass-stale',
    'omi-error-loop-repeating',
)


def _split():
    return {rule['uid']: rule for rule in json.loads((MONITORING / 'alerts/loop-progress.json').read_text())}


def _expr(rule):
    return next(node for node in rule['data'] if node['refId'] == 'A')['model']['expr']


def _threshold(rule):
    node = next(node for node in rule['data'] if node['refId'] == rule['condition'])
    evaluator = node['model']['conditions'][0]['evaluator']
    return evaluator['type'], evaluator['params']


def test_split_and_combined_exports_carry_the_same_rules():
    combined = {rule['uid']: rule for rule in json.loads((MONITORING / 'alert-rules.json').read_text())}
    split = _split()
    assert tuple(split) == UIDS
    for uid, rule in split.items():
        assert combined[uid] == rule


def test_tiers_follow_the_backtest_contract():
    rules = _split()
    # Backtested on 7 days of GMP: fires only on the 12-09 stall, 13 minutes in (David's page rule).
    assert rules['omi-batch-overflow-pump-stalled']['labels']['tier'] == 'page'
    assert 'mute_time_intervals' not in rules['omi-batch-overflow-pump-stalled']['notification_settings']
    # No history (new metrics) or a 48-hour trial: agent tier, muted by omi-tier-silent.
    for uid in UIDS[1:]:
        assert rules[uid]['labels']['tier'] == 'agent'
        assert rules[uid]['notification_settings']['mute_time_intervals'] == ['omi-tier-silent']


@pytest.mark.parametrize('uid', UIDS)
def test_rules_read_managed_prometheus_and_name_their_identity(uid):
    rule = _split()[uid]
    assert rule['labels']['alert_identity'] == uid
    assert len(uid) <= 40
    assert rule['noDataState'] == 'OK'
    assert {node['datasourceUid'] for node in rule['data'] if node['refId'] == 'A'} == {'gmp-cloud-run'}
    assert all(node['model'].get('reducer') for node in rule['data'] if node['model'].get('type') == 'reduce')


def test_pump_stall_needs_no_move_free_slots_and_waiting_work():
    rule = _split()['omi-batch-overflow-pump-stalled']
    expr = _expr(rule)
    assert (
        'increase(omi_batch_pipeline_vendor_overflow_diverted_total{' in expr
        and '[5m])) or vector(0)) < bool 1' in expr
    )
    assert 'namespace="backend-integration"' in expr
    assert '[5m:1m]) >= bool 8' in expr
    assert 'priority="deep"}) >= bool 500' in expr and 'priority="fresh"}) >= bool 300' in expr
    assert rule['for'] == '2m'
    assert _threshold(rule) == ('gt', [0])


def test_error_loop_counts_eleven_of_twelve_five_minute_buckets():
    rule = _split()['omi-error-loop-repeating']
    expr = _expr(rule)
    assert expr.startswith('count_over_time(((sum by (namespace, job, event, exception_type) (increase(')
    assert 'omi_log_exception_events_total{' in expr and '[5m])) > 0) unless on (event, exception_type) (' in expr
    assert expr.endswith('))[1h:5m])')
    assert 'event!="_other"' in expr
    assert _threshold(rule) == ('gt', [10])


def _expected():
    return json.loads((MONITORING / 'error-loop-expected.json').read_text())


def error_loop_expr(expected) -> str:
    """The rule expression for an expected list (SCA-8084): types are excluded on the selector, pairs by `unless`."""
    metric, scope = 'omi_log_exception_events_total', 'project_id="based-hardware"'
    types = '|'.join(sorted(entry['exception_type'] for entry in expected['types']))
    by_event = {}
    for entry in expected['pairs']:
        by_event.setdefault(entry['event'], []).append(entry['exception_type'])
    pairs = ' or '.join(
        f'{metric}{{{scope},event="{event}",exception_type=~"{"|".join(sorted(kinds))}"}}'
        for event, kinds in sorted(by_event.items())
    )
    return (
        'count_over_time(((sum by (namespace, job, event, exception_type) (increase('
        f'{metric}{{{scope},event!="_other",exception_type!~"{types}"}}[5m])) > 0)'
        f' unless on (event, exception_type) ({pairs}))[1h:5m])'
    )


def test_error_loop_expected_entries_each_carry_a_reason():
    expected = _expected()
    identifier = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,63}')
    keys = [entry['exception_type'] for entry in expected['types']]
    keys += [(entry['event'], entry['exception_type']) for entry in expected['pairs']]
    assert len(keys) == len(set(keys))
    for entry in expected['types'] + expected['pairs']:
        assert identifier.fullmatch(entry['exception_type'])
        assert re.fullmatch(r'[a-z][a-z0-9_]{0,63}', entry.get('event', 'x'))
        reason = entry['reason'].strip()
        assert reason and '\n' not in reason and len(reason) <= 200, entry


def test_error_loop_expression_is_derived_from_the_expected_list():
    expected_expr = error_loop_expr(_expected())
    actual = _expr(_split()['omi-error-loop-repeating'])
    assert actual == expected_expr, f'Paste into both rule files and the GMP inventory:\n{expected_expr}'


def test_scan_loop_rules_read_the_guarded_scan_metrics():
    rules = _split()
    no_progress = _expr(rules['omi-scan-loop-no-progress'])
    assert 'omi_scan_loop_rows_total{' in no_progress and 'outcome=~"stayed|error"' in no_progress
    assert 'omi_scan_loop_last_progress_timestamp_seconds' in no_progress and '> 600' in no_progress
    assert 'omi_scan_loop_last_pass_timestamp_seconds' in no_progress
    assert 'omi_scan_loop_last_pass_timestamp_seconds' in _expr(rules['omi-scan-loop-pass-stale'])
    assert _threshold(rules['omi-scan-loop-pass-stale']) == ('gt', [1800])
