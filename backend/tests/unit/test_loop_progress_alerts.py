"""Loop progress alarms (SCA-7910): the overflow-pump stall, scan-loop and error-loop rules."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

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


# The periodic Integration supervisor runs these even if its scan finds zero rows.
MAINTENANCE = ('artifact_cleanup', 'staging_reaper', 'batch_lease_recovery', 'batch_retry_recovery')
INTEGRATION = 'project_id="based-hardware",cluster="__run__",job="omi-cloud-run-application-metrics",namespace="backend-integration"'


def test_scan_pass_absence_is_scoped_to_periodic_maintenance():
    rule = _split()['omi-scan-loop-pass-stale']
    expr = _expr(rule)
    assert rule['for'] == '5m'
    assert expr.count('absent_over_time(') == len(MAINTENANCE)
    for loop in MAINTENANCE:
        assert (
            f'absent_over_time(omi_scan_loop_last_pass_timestamp_seconds{{{INTEGRATION},loop="{loop}"}}[30m])' in expr
        )
    assert 'role="upload_coalescing_scan",outcome="attempt"' in expr


def test_scan_pass_replay(tmp_path):
    executable = os.environ.get('PROMTOOL_BIN') or shutil.which('promtool')
    if not executable:
        pytest.skip('Set PROMTOOL_BIN to replay the committed Grafana query with Prometheus.')
    rule = _split()['omi-scan-loop-pass-stale']
    alert = {'alert': 'ScanPass', 'expr': f'({_expr(rule)}) > {_threshold(rule)[1][0]}', 'for': rule['for']}
    (tmp_path / 'rules.yaml').write_text(yaml.safe_dump({'groups': [{'name': 'scan', 'rules': [alert]}]}))

    def series(metric, labels, values, resource=INTEGRATION):
        return {'series': f'{metric}{{{resource},{labels}}}', 'values': values}

    def passes(loop, values='0+60x90', **kwargs):
        return series('omi_scan_loop_last_pass_timestamp_seconds', f'loop="{loop}"', values, **kwargs)

    supervisor = series('omi_batch_leader_lease_total', 'role="upload_coalescing_scan",outcome="attempt"', '1+1x90')
    deployed = series('omi_scan_loop_last_progress_timestamp_seconds', 'loop="staging_reaper"', '1x90')
    old_deploy = {**deployed, 'values': '1x40 stale'}
    old_supervisor = {**supervisor, 'values': '1+1x40 stale'}
    old_passes = [passes(loop, '0+60x40 stale') for loop in MAINTENANCE]
    active = [supervisor, deployed]
    peers = [passes(loop) for loop in MAINTENANCE[1:]]
    cleanup = MAINTENANCE[0]

    def case(name, inputs, checks):
        return {
            'name': name,
            'interval': '1m',
            'input_series': inputs,
            'alert_rule_test': [
                {
                    'alertname': 'ScanPass',
                    'eval_time': at,
                    'exp_alerts': [{'exp_labels': {'loop': loop}} for loop in loops],
                }
                for at, loops in checks
            ],
        }

    cases = [
        case('pre-rollout', [supervisor], [('80m', [])]),
        case('disabled supervisor despite imported scans', [deployed], [('80m', [])]),
        case('worker turned off', [old_supervisor, deployed] + old_passes, [('76m', [])]),
        case('rolled back to pre-instrumentation', [supervisor, old_deploy] + old_passes, [('76m', [])]),
        case(
            'new disabled revision and old active revision',
            [
                supervisor,
                series(
                    'omi_scan_loop_last_progress_timestamp_seconds', 'loop="staging_reaper",instance="disabled"', '1x90'
                ),
            ],
            [('80m', [])],
        ),
        case('all pass series gone', active, [('34m', []), ('35m', MAINTENANCE), ('80m', MAINTENANCE)]),
        case('healthy, optional workers absent', active + peers + [passes(cleanup)], [('80m', [])]),
        case(
            'one disappeared, another service cannot cover it, then it recovers',
            active
            + peers
            + [
                passes(cleanup, '0+60x10 stale _x38 3000+60x40'),
                passes(cleanup, resource=INTEGRATION.replace('backend-integration', 'backend-sync')),
            ],
            [('44m', []), ('46m', [cleanup]), ('51m', [])],
        ),
        case('still scraped but frozen', active + peers + [passes(cleanup, '0x90')], [('35m', []), ('36m', [cleanup])]),
        case(
            'fresh replica wins',
            active + peers + [passes(cleanup, '0x90'), passes(cleanup, resource=INTEGRATION + ',instance="peer"')],
            [('80m', [])],
        ),
    ]
    fixture = {'rule_files': ['rules.yaml'], 'evaluation_interval': '1m', 'tests': cases}
    (tmp_path / 'cases.yaml').write_text(yaml.safe_dump(fixture))
    subprocess.run([executable, 'test', 'rules', 'cases.yaml'], cwd=tmp_path, check=True)
