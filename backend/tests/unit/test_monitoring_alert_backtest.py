"""Synthetic Grafana chain/state tests and the offline admission contract."""

import importlib.util
import json
import re
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / 'scripts/alert_backtest.py'
spec = importlib.util.spec_from_file_location('alert_backtest', SCRIPT)
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)


def rule(kind='threshold', duration='2m', state='OK'):
    return {
        'uid': 'fixture',
        'for': duration,
        'noDataState': state,
        'condition': 'C',
        'data': [
            {'refId': 'A', 'datasourceUid': 'prometheus', 'model': {'expr': 'fixture_total', 'instant': True}},
            {
                'refId': 'B',
                'datasourceUid': '__expr__',
                'model': {'type': 'reduce', 'expression': 'A', 'reducer': 'max'},
            },
            {
                'refId': 'C',
                'datasourceUid': '__expr__',
                'model': {
                    'type': kind,
                    'expression': 'B',
                    'conditions': [{'evaluator': {'type': 'gt', 'params': [5]}}],
                },
            },
        ],
    }


def test_reduce_is_over_time_per_series_and_threshold_is_strict():
    result = b.evaluate(rule(), {'A': {(('pod', 'a'),): [1, 7, 2], (('pod', 'b'),): [5]}})
    assert result == {(('pod', 'a'),): 1, (('pod', 'b'),): 0}


def test_pending_does_not_cross_labels_or_false_samples():
    samples = [(t, {(('pod', str(t // 120)),): 1}) for t in range(0, 600, 60)]
    assert b.episodes(rule(), samples, 0, 540, 60)['episodes'] == 0
    samples = [(t, {(): float(t in (0, 60, 120, 180, 300))}) for t in range(0, 420, 60)]
    result = b.episodes(rule(), samples, 0, 360, 60)
    assert result['episodes'] == 1
    assert result['total_duration_seconds'] == 120
    assert result['longest_seconds'] == 120


@pytest.mark.parametrize('state,count', [('OK', 0), ('NoData', 0), ('Alerting', 1)])
def test_no_data_policy(state, count):
    result = b.episodes(rule(state=state), [(t, {}) for t in range(0, 300, 60)], 0, 240, 60)
    assert result['episodes'] == count
    assert result['unknown_ticks'] == (5 if state == 'NoData' else 0)


def test_keep_last_does_not_invent_a_resolved_transition():
    result = b.episodes(rule(duration='0s', state='KeepLast'), [(0, {(): 1}), (60, {}), (120, {(): 0})], 0, 120, 60)
    assert result['total_duration_seconds'] == 120
    assert result['unknown_ticks'] == 1


def test_math_joins_by_labels_and_scalar_broadcasts():
    inputs = {'A': {(('pod', 'a'),): [7], (('pod', 'b'),): [2]}, 'B': {(('pod', 'a'),): [1]}, 'D': {(): [5]}}
    assert b.joined_math('$A > $D && $B == 1', inputs) == {(('pod', 'a'),): [1]}
    assert b.joined_math('$A / $D', inputs)[(('pod', 'b'),)] == [0.4]
    with pytest.raises(b.Unsupported):
        b.math_expression('__import__("os")', {})
    with pytest.raises(b.Unsupported):
        b.joined_math('$A + $B', {'A': {(): [1], (('pod', 'a'),): [2]}, 'B': {(): [2]}})


def test_classic_reduces_and_combines_conditions():
    r = rule()
    r['data'][2]['model'] = {
        'type': 'classic_conditions',
        'conditions': [
            {
                'query': {'params': ['A']},
                'reducer': {'type': 'mean'},
                'evaluator': {'type': 'gt', 'params': [3]},
                'operator': {'type': 'and'},
            },
            {
                'query': {'params': ['B']},
                'reducer': {'type': 'last'},
                'evaluator': {'type': 'lt', 'params': [10]},
                'operator': {'type': 'and'},
            },
        ],
    }
    assert b.evaluate(r, {'A': {(): [2, 6]}}) == {(): 1}


def test_nonfinite_reduction_modes_and_ranges():
    assert b.reduce_values([1, float('nan'), 3], 'mean', {'mode': 'dropNN'}) == 2
    assert b.reduce_values([1, float('nan')], 'sum', {'mode': 'replaceNN', 'replaceWithValue': 2}) == 3
    assert b.threshold(5, {'type': 'within_range', 'params': [2, 8]}) == 1
    assert b.threshold(8, {'type': 'outside_range', 'params': [2, 8]}) == 1


def test_flap_counts_short_instance_episodes():
    result = b.episodes(rule(duration='0s'), [(t, {(): float(t % 120 == 0)}) for t in range(0, 1200, 60)], 0, 1140, 60)
    assert result['episodes'] == 10 and result['flap']


def test_metric_inventory_extraction_includes_bare_metrics():
    assert b.metric_names('sum(rate(foo_total{reason="secret"}[5m])) / clamp_min(bar, 1) or vector(0)') == {
        'foo_total',
        'bar',
    }
    assert b.metric_names('max by (pod) (up) unless on (pod) baz offset 1h') == {'up', 'baz'}


def test_lint_blocks_new_dead_metric_and_edited_legacy_debt():
    r = rule()
    inventory = {'metrics': []}
    assert b.lint({'fixture': r}, inventory)['failures']
    inventory['legacy_debt'] = {'fixture': {'sha256': b.fingerprint(r), 'errors': b.lint_rule(r, inventory)}}
    assert not b.lint({'fixture': r}, inventory)['failures']
    r['for'] = '3m'
    assert b.lint({'fixture': r}, inventory)['failures']


def test_declared_metrics_allow_source_backed_rules_without_claiming_observation():
    r = rule()
    inventory = {'metrics': [], 'declared_metrics': ['fixture_total']}

    assert not b.lint({'fixture': r}, inventory)['failures']
    assert inventory['metrics'] == []


def test_committed_offline_admission_gate():
    assert not b.lint(b.rules(), json.loads(b.INVENTORY.read_text()))['failures']


@pytest.mark.parametrize('increase,expected', [(0, 0), (1, 1)])
def test_batch_privacy_dead_letter_alert_fires_on_first_failure(increase, expected):
    alert = b.rules()['omi-batch-privacy-erasure-dead-letter']
    query = alert['data'][0]
    assert query['datasourceUid'] == 'gmp-cloud-run'
    assert b.metric_names(query['model']['expr']) == {'omi_batch_pipeline_privacy_post_window_dead_letters_total'}
    assert not alert['isPaused'] and b.seconds(alert['for']) == 0
    assert b.evaluate(alert, {'A': {(): [increase]}}) == {(): expected}


def test_observed_metric_from_another_datasource_cannot_admit_a_local_prometheus_rule():
    r = rule()
    inventory = {
        'metrics': [],
        'datasource_metrics': {'gmp-cloud-run': {'captured_at': 123, 'metrics': ['fixture_total']}},
    }
    assert b.lint({'fixture': r}, inventory)['failures']
    r['data'][0]['datasourceUid'] = 'gmp-cloud-run'
    r['data'][0]['model']['datasource'] = {'type': 'prometheus', 'uid': 'gmp-cloud-run'}
    assert not b.lint({'fixture': r}, inventory)['failures']
    r['data'][0]['datasourceUid'] = 'prometheus'
    r['data'][0]['model']['datasource']['uid'] = 'prometheus'
    assert b.lint({'fixture': r}, inventory)['failures']
    assert inventory['metrics'] == []


@pytest.mark.parametrize(
    'full_age,full_freshness,queue_age,queue_freshness,expected',
    [
        (7201, 0, 8000, 0, 1),
        (0, 0, 7201, 0, 1),
        (7201, 1200, 7201, 120, 0),
        (7201, 1200, 7201, 0, 1),
        (7201, 0, 7201, 120, 1),
        (7200, 0, 7200, 0, 0),
    ],
)
def test_lateness_page_has_one_owner_and_requires_each_sources_fresh_measurement(
    full_age, full_freshness, queue_age, queue_freshness, expected
):
    rules = b.rules()
    assert 'omi-batch-queue-uncommitted-2h' not in rules
    actual = rules['omi-batch-unit-unpublished-2h']
    result = b.evaluate(
        actual,
        {'A': {(): [full_age]}, 'B': {(): [full_freshness]}, 'C': {(): [queue_age]}, 'F': {(): [queue_freshness]}},
    )
    assert result == {(): expected}


def test_replay_range_frames_honor_offsets_and_resolution():
    r = rule(duration='0s')
    r['data'][0]['model'].update(instant=False, intervalMs=30000, maxDataPoints=100)
    r['data'][0]['relativeTimeRange'] = {'from': 120, 'to': 30}
    calls = []

    class Client:
        def get(self, endpoint, **params):
            calls.append((endpoint, params))
            if endpoint == 'query':
                return {'result': [{'value': [0, '1']}]}
            return {'result': [{'metric': {'pod': 'a'}, 'values': [[params['start'], '7'], [params['end'], '1']]}]}

    result = b.replay(r, Client(), 300, 600, 300)
    assert result['episodes'] == 1
    queries = [params for endpoint, params in calls if endpoint == 'query_range']
    assert queries == [
        dict(query='fixture_total', start=180, end=270, step=30),
        dict(query='fixture_total', start=480, end=570, step=30),
    ]


def test_lint_rejects_cycles_noisy_no_pending_and_bad_boolean_units():
    r = rule(duration='0s')
    r['data'][0]['model']['expr'] = 'rate(fixture_total[5m])'
    assert 'no pending duration on noisy rate/ratio/average' in b.lint_rule(r, {'metrics': ['fixture_total']})
    r['data'][1]['model'] = {'type': 'math', 'expression': '$A > 0'}
    assert 'boolean threshold outside [0,1]' in b.lint_rule(r, {'metrics': ['fixture_total']})
    r['data'][1]['model']['expression'] = '$C > 0'
    assert any('cyclic' in error for error in b.lint_rule(r, {'metrics': ['fixture_total']}))


def test_retired_proactive_rule_is_absent_from_both_exports():
    assert 'omi-chat-first-proactive-stalled' not in b.rules()
    combined = json.loads((b.MONITORING / 'alert-rules.json').read_text())
    assert all(r['uid'] != 'omi-chat-first-proactive-stalled' for r in combined)


def test_admission_hold_cannot_be_unpaused_by_a_quiet_lint():
    r = rule()
    inventory = {'metrics': ['fixture_total'], 'admission_holds': {'fixture': 'incident triage required'}}
    assert b.lint({'fixture': r}, inventory)['failures']
    r['isPaused'] = True
    assert not b.lint({'fixture': r}, inventory)['failures']


def test_daily_chunks_preserve_grid_and_series_identity(monkeypatch):
    client = b.Prometheus(url='http://unused.invalid')
    calls = []

    def get(endpoint, **params):
        calls.append(params)
        return {
            'result': [
                {
                    'metric': {'pod': 'a'},
                    'values': [[t, '1'] for t in range(params['start'], params['end'] + 1, params['step'])],
                }
            ]
        }

    monkeypatch.setattr(client, 'get', get)
    series = client.range('fixture_total', 0, 86400, 300)
    assert [t for t, _ in series[0]['values']] == list(range(0, 86401, 300))
    assert [(c['start'], c['end']) for c in calls] == [(0, 86100), (86400, 86400)]


def test_debt_fingerprint_ignores_routing_and_annotations():
    rule = next(iter(b.rules().values()))
    rerouted = json.loads(json.dumps(rule))
    rerouted['notification_settings'] = {'receiver': 'x', 'repeat_interval': '24h'}
    rerouted['annotations'] = {**rerouted.get('annotations', {}), '__dashboardUid__': 'other'}
    rerouted['labels'] = {**rerouted.get('labels', {}), 'severity': 'warning'}
    assert b.fingerprint(rerouted) == b.fingerprint(rule)
    retuned = json.loads(json.dumps(rule))
    retuned['for'] = '99m'
    assert b.fingerprint(retuned) != b.fingerprint(rule)


def test_declared_gmp_log_metrics_are_not_admitted_as_observed_or_local():
    r = rule()
    inventory = {
        'metrics': [],
        'datasource_metrics': {'gmp-cloud-run': {'declared_metrics': ['fixture_total']}},
    }
    assert b.lint({'fixture': r}, inventory)['failures']
    r['data'][0]['datasourceUid'] = 'gmp-cloud-run'
    r['data'][0]['model']['datasource'] = {'type': 'prometheus', 'uid': 'gmp-cloud-run'}
    assert not b.lint({'fixture': r}, inventory)['failures']
    assert 'metrics' not in inventory['datasource_metrics']['gmp-cloud-run']


def test_record_lease_invariant_pages_on_first_event_without_pending():
    actual = b.rules()['omi-record-token-lease-late-append']
    assert actual['for'] == '0s'
    # A positive five-minute counter increase has the same >0 trigger as its
    # rate, and represents an invariant event rather than a noisy rate level.
    assert actual['data'][0]['model']['expr'] == (
        'sum(increase(omi_record_token_late_append_total[5m])) > 0 or vector(0)'
    )
    quiet = b.evaluate(actual, {'A': {(): [0]}})
    event = b.evaluate(actual, {'A': {(): [1]}})
    assert quiet == {(): 0}
    assert event == {(): 1}
    result = b.episodes(actual, [(0, quiet), (60, event), (120, quiet)], 0, 120, 60)
    assert result['episodes'] == 1
    assert result['total_duration_seconds'] == 60


def test_spoken_dates_daily_cost_threshold():
    alert = b.rules()['omi-spoken-task-dates-daily']
    assert not alert['isPaused'] and b.seconds(alert['for']) == 60
    assert b.evaluate(alert, {'A': {(): [19.9995]}}) == {(): 0}
    assert b.evaluate(alert, {'A': {(): [20]}}) == {(): 1}


def test_spoken_dates_reach_threshold_with_only_unpriced_attempts(tmp_path):
    import os
    import shutil
    import subprocess

    promtool = os.environ.get('PROMTOOL_BIN') or shutil.which('promtool')
    if not promtool:
        pytest.skip('local PromQL execution requires promtool')
    expression = b.rules()['omi-spoken-task-dates-daily']['data'][0]['model']['expr']
    fixture = tmp_path / 'unpriced.json'
    fixture.write_text(
        json.dumps(
            {
                'tests': [
                    {
                        'interval': '1m',
                        'input_series': [
                            {
                                'series': 'llm_gateway_spoken_task_dates_attempts_total{job="llm-gateway-metrics",pricing="unpriced"}',
                                'values': '0+0x1439 40000',
                            }
                        ],
                        'promql_expr_test': [
                            {'expr': expression, 'eval_time': '24h', 'exp_samples': [{'labels': '{}', 'value': 20}]}
                        ],
                    }
                ]
            }
        )
    )
    subprocess.run([promtool, 'test', 'rules', str(fixture)], check=True, timeout=30)


def test_unreadable_conversation_alert_fires_on_one_omission():
    rule = b.rules()['omi-transcript-omissions']
    assert not rule['isPaused'] and rule['for'] == '0s'
    query = rule['data'][0]
    assert query['datasourceUid'] == 'gmp-cloud-run'
    metric = 'omi_journey_transcript_omissions_total{cluster="__run__"}'
    expr = query['model']['expr']
    assert f'increase({metric}[15m]) > 0' in expr
    # A new instance can count before its first scrape. That sample has no prior zero to subtract.
    assert f'({metric} > 0) unless {metric} offset 15m' in expr
    assert b.evaluate(rule, {'A': {(): [0]}}) == {(): 0}
    assert b.evaluate(rule, {'A': {(): [1]}}) == {(): 1}


def test_service_not_found_surge():
    alert = b.rules()['omi-service-not-found-surge']
    query = alert['data'][0]
    assert query['datasourceUid'] == 'gmp-cloud-run'
    assert not alert['isPaused'] and b.seconds(alert['for']) == 0
    # Grafana stores dashboard and panel identifiers alongside the human-readable text.
    text = ' '.join(v for k, v in alert['annotations'].items() if k not in {'__dashboardUid__', '__panelId__'})
    assert not re.search(r'\d|@|https?://', alert['title'] + text)
    assert alert['notification_settings']['mute_time_intervals'] == ['omi-tier-silent']
    limits = {}
    for branch in query['model']['expr'].split(' or '):
        # GMP includes both endpoints. Five minute-aligned DELTA samples, plus publication lag.
        match = re.fullmatch(
            r'\(sum by \(service_name\) \(sum_over_time\(run_googleapis_com:request_count'
            r'\{monitored_resource="cloud_run_revision",project_id="based-hardware",response_code="404",'
            r'service_name=~"([a-z|-]+)"\}\[4m59s\] offset 2m\)\) - (\d+)\)',
            branch,
        )
        assert match
        for service in match[1].split('|'):
            assert service not in limits
            limits[service] = int(match[2])
    # Five percent above the previous fortnight's rolling maxima, rounded up.
    maxima = {
        'backend': 3590,
        'backend-integration': 25,
        'backend-sync': 72,
        'desktop-backend': 906,
        'omi-enterprise-backend': 40,
        'omi-web-app': 1371,
        'frontend': 947,
        'omi-admin-dashboard': 1180,
        'omi-affiliate-dashboard': 676,
        'plugins': 15,
        'omi-web': 0,
        'omi-support-api': 4,
        'omi-carrier-service': 274,
    }
    assert limits == {service: max(1, (peak * 105 + 99) // 100) for service, peak in maxima.items()}
    for service, limit in limits.items():
        label = (('service_name', service),)

        def fires(count):
            return b.evaluate(alert, {'A': {label: [count - limit]}})[label]

        assert not fires(limit) and fires(limit + 1)
        normal = [limit // 10] * (24 * 60)
        assert not any(fires(sum(normal[i - 5 : i])) for i in range(5, len(normal) + 1))
        burst = [2000] * 5
        assert next(i + 2 for i in range(1, 6) if fires(sum(burst[:i]))) <= 5


def test_service_not_found_surge_no_data_stays_ok():
    alert = b.rules()['omi-service-not-found-surge']
    assert alert['noDataState'] == 'OK'
    empty = b.evaluate(alert, {'A': {}})
    assert empty == {}
    samples = [(t, empty) for t in range(0, 600, 60)]
    assert b.episodes(alert, samples, 0, 540, 60)['episodes'] == 0

    # Missing services must not inherit another service's firing state.
    label = (('service_name', 'plugins'),)
    assert b.evaluate(alert, {'A': {label: [1]}}) == {label: 1}
