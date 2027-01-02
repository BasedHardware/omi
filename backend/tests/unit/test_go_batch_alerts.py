"""Go Batch tickets and publication pages."""

import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from scripts.alert_backtest import episodes, evaluate, math_expression

MONITORING = Path(__file__).resolve().parents[2] / 'charts' / 'monitoring'
RULES = {r['uid']: r for r in json.loads((MONITORING / 'alerts' / 'go-batch.json').read_text())}


def expr(rule):
    return next(n for n in rule['data'] if n['refId'] == 'A')['model']['expr']


def test_combined_export_matches_the_split_source():
    combined = {r['uid']: r for r in json.loads((MONITORING / 'alert-rules.json').read_text())}
    for uid, rule in RULES.items():
        assert combined[uid] == rule


def test_route_age_alert_needs_old_audio_and_no_progress_and_a_second_rule_covers_a_missing_metric():
    stuck = RULES['omi-go-batch-route-oldest-runnable-stuck']
    e = expr(stuck)
    # Held audio keeps its intake age after a release, so age alone is not enough.
    assert 'omi_go_batch_route_oldest_runnable_age_seconds' in e and '> 1800' in e
    assert 'increase(omi_go_batch_route_chunks_total{job="prod-omi-workerd",outcome=~"settled|failed"}[30m])' in e
    assert '== 0' in e and stuck['for'] == '30m' and stuck['labels']['tier'] == 'agent'
    missing = RULES['omi-go-batch-route-age-missing']
    assert 'or vector(0)' in expr(missing) and missing['for'] == '15m'
    cond = next(n for n in missing['data'] if n['refId'] == 'C')['model']['expression']
    assert (
        bool(math_expression(cond, {'A': 0}))
        and bool(math_expression(cond, {'A': 2}))
        and not bool(math_expression(cond, {'A': 3}))
    )


@pytest.mark.parametrize(
    'uid, quiet, firing',
    [
        # Quiet is the highest hour measured on 2026-12-23 to 12-25, or the limit itself.
        ('omi-go-batch-gpu-chunks-left-failed', 20, 21),
        ('omi-go-batch-gpu-handover-share-high', 0.074, 0.11),
        ('omi-go-batch-reopened-chunks-surge', 1502, 2001),
    ],
)
def test_failed_gpu_audio_alerts_stay_quiet_at_the_measured_level(uid, quiet, firing):
    condition = next(n for n in RULES[uid]['data'] if n['refId'] == 'C')['model']['expression']
    assert not math_expression(condition, {'A': quiet}) and math_expression(condition, {'A': firing})
    assert RULES[uid]['labels']['tier'] == 'agent'


def test_failed_gpu_audio_alerts_read_the_outcomes_workerd_exports():
    source = (MONITORING.parents[2] / 'backend-go/internal/adapters/sessionstore/routes.go').read_text()
    outcomes = {
        'omi-go-batch-gpu-handover-share-high': ('modulate', 'no_speech'),
        'omi-go-batch-reopened-chunks-surge': ('reopened', 'hold_expired'),
    }
    for uid, names in outcomes.items():
        assert 'outcome=~"%s"' % '|'.join(names) in expr(RULES[uid])
        assert all(f'"{name}"' in source for name in names)
    # Night traffic is small: a few failures there are not a high share.
    assert '> 5000' in expr(RULES['omi-go-batch-gpu-handover-share-high'])


def test_one_invalid_record_repair_hold_opens_a_ticket_until_the_pod_is_fixed():
    rule = RULES['omi-go-record-repair-hold-invalid']
    metric = 'omi_go_batch_record_repair_hold_invalid'
    source = (MONITORING.parents[2] / 'backend-go/cmd/workerd/recording_seal.go').read_text()
    assert f'Name: "{metric}"' in source
    assert expr(rule) == f'max({metric}{{job="prod-omi-workerd"}})'
    assert not rule['isPaused'] and rule['labels']['tier'] == 'agent'
    samples = [(i * 60, evaluate(rule, {'A': {(): [value]}})) for i, value in enumerate((0, 1, 1, 0))]
    result = episodes(rule, samples, 0, 180, 60)
    assert result['episodes'] == 1 and result['total_duration_seconds'] == 120 and result['open_episodes'] == 0


def test_extra_try_opens_a_ticket_only_above_twenty_in_one_day():
    source = (MONITORING.parents[2] / 'backend-go/internal/adapters/sessionstore/second_error.go').read_text()
    assert 'Name: "omi_go_batch_extra_try_total"' in source
    rule = RULES['omi-go-batch-extra-try-surge']
    assert 'increase(omi_go_batch_extra_try_total{job="prod-omi-workerd"}[24h])' in expr(rule)
    condition = next(n for n in rule['data'] if n['refId'] == 'C')['model']['expression']
    assert not math_expression(condition, {'A': 20}) and math_expression(condition, {'A': 21})
    sibling = RULES['omi-go-batch-reopened-chunks-surge']
    assert rule['labels'] == sibling['labels'] | {'alert_identity': 'omi-go-batch-extra-try-surge'}
    assert rule['notification_settings'] == sibling['notification_settings']


def test_an_erase_of_staged_sound_that_is_an_hour_late_opens_a_ticket():
    source = (MONITORING.parents[2] / 'backend-go/cmd/workerd/session_privacy_purge.go').read_text()
    # This gauge leaves out a legal hold and an open account deletion. The one by reason does not, so it would never be quiet.
    assert 'Name: "omi_session_privacy_pending_age_seconds"' in source
    assert 'm.byKind.WithLabelValues("staging")' in source
    rule = RULES['omi-go-session-staging-erase-overdue']
    assert 'omi_session_privacy_pending_age_seconds{job="prod-omi-workerd",kind="staging"}' in expr(rule)
    condition = next(n for n in rule['data'] if n['refId'] == 'C')['model']['expression']
    assert not math_expression(condition, {'A': 3600}) and math_expression(condition, {'A': 3601})
    assert rule['for'] == '15m' and rule['labels']['tier'] == 'agent' and not rule['isPaused']


def test_an_age_that_is_not_measured_opens_a_ticket_too():
    """The gauge keeps its last value after a failed read, and the alert above takes a missing one for zero."""
    source = (MONITORING.parents[2] / 'backend-go/cmd/workerd/session_privacy_purge.go').read_text()
    assert 'Name: "omi_session_privacy_purge_failures_total"' in source and 'WithLabelValues("age_read", ' in source
    rule = RULES['omi-go-session-staging-erase-unmeasured']
    failed = 'increase(omi_session_privacy_purge_failures_total{job="prod-omi-workerd",stage="age_read"}[15m])'
    # absent() can keep the labels of its selector. Without max() the sum would then miss it.
    gone = '1000 * max(absent(omi_session_privacy_pending_age_seconds{job="prod-omi-workerd",kind="staging"}) or vector(0))'
    assert expr(rule) == f'(sum({failed}) or vector(0)) + {gone}'
    condition = next(n for n in rule['data'] if n['refId'] == 'C')['model']['expression']
    # A pod whose every read hangs for its 150 seconds fails six times in 15 minutes.
    assert not math_expression(condition, {'A': 3}) and math_expression(condition, {'A': 5})
    assert math_expression(condition, {'A': 1000})
    sibling = RULES['omi-go-session-staging-erase-overdue']
    assert rule['for'] == sibling['for'] == '15m' and not rule['isPaused']
    assert rule['labels'] == sibling['labels'] | {'alert_identity': 'omi-go-session-staging-erase-unmeasured'}
    assert rule['notification_settings'] == sibling['notification_settings']


def test_a_playback_sample_that_stops_opens_a_ticket():
    """The leader drops a stale sample and the alerts below read a missing one as zero."""
    rule = RULES['omi-go-session-audio-unmeasured']
    assert rule['for'] == '15m' and not rule['isPaused']
    assert expr(rule) == 'max(omi_go_batch_session_audio_sample_age_seconds{job="prod-omi-workerd"}) or vector(0)'
    condition = next(n for n in rule['data'] if n['refId'] == 'C')['model']['expression']
    assert not math_expression(condition, {'A': 2700}) and math_expression(condition, {'A': 2701})
    assert rule['labels'] == RULES['omi-go-session-audio-unmarked']['labels'] | {'alert_identity': rule['uid']}


@pytest.mark.parametrize('suffix,seconds', [('unmarked', '1h'), ('expiring', '0s')])
def test_playback_sample_alerts(suffix, seconds):
    rule = RULES[f'omi-go-session-audio-{suffix}']
    assert rule['for'] == seconds and not rule['isPaused']
    assert expr(rule) == f'max(omi_go_batch_session_audio_{suffix}{{job="prod-omi-workerd"}}) or vector(0)'
    condition = next(n for n in rule['data'] if n['refId'] == 'C')['model']['expression']
    assert not math_expression(condition, {'A': 0})
    assert math_expression(condition, {'A': 1})


@pytest.mark.parametrize(
    'rate,waiting,desired,firing',
    [
        (0, 0, 6, False),  # off or no eligible work
        (0, 1, 0, False),  # deliberately scaled to zero
        (0, 200, 1, False),  # review hold
        (0, 1, 6, True),  # all Pending or missing
        (9.99, 1, 6, True),
        (10, 1, 6, False),
    ],
)
def test_playback_speed_uses_desired_capacity_even_without_a_saver_sample(rate, waiting, desired, firing):
    rule = RULES['omi-go-session-audio-slow']
    assert rule['for'] == '1h' and not rule['isPaused']
    nodes = {n['refId']: n for n in rule['data']}
    assert nodes['A']['datasourceUid'] == nodes['B']['datasourceUid'] == 'gmp-cloud-run'
    assert expr(rule) == (
        'sum(rate(omi_go_session_audio_chunks_total{namespace="prod-omi-backend",job="go-playback-saver",'
        'outcome="stored"}[5m])) or vector(0)'
    )
    assert 'omi_go_batch_session_audio_pull_waiting' in nodes['B']['model']['expr']
    assert nodes['E']['datasourceUid'] == 'prometheus'
    assert nodes['E']['model']['expr'] == (
        'max(kube_deployment_spec_replicas{namespace="prod-omi-backend",deployment="go-playback-saver"}) or vector(0)'
    )
    assert bool(math_expression(nodes['C']['model']['expression'], {'A': rate, 'B': waiting, 'E': desired})) == firing


def test_playback_hourly_rate_shows_actual_and_declared_pods():
    dashboard = json.loads((MONITORING / 'dashboards/general/batch-stuck-census.json').read_text())
    panel = next(p for row in dashboard['panels'] for p in row.get('panels', []) if p['id'] == 123)
    rate, running, desired = panel['targets']
    assert rate['expr'] == expr(RULES['omi-go-session-audio-slow']).replace('[5m]', '[1h]')
    assert 'kube_pod_status_phase' in running['expr'] and 'phase="Running"' in running['expr']
    assert 'kube_deployment_spec_replicas' in desired['expr']
    assert all(t['expr'].endswith('or vector(0)') for t in panel['targets'])


def test_publication_wait_pages_go_batch_on_call():
    source = (MONITORING.parents[2] / 'backend-go/cmd/workerd/ages.go').read_text()
    assert 'Name: "omi_go_batch_unpublished_sessions_over_1h"' in source
    assert 'unpublished.WithLabelValues("create")' in source and 'unpublished.WithLabelValues("update")' in source
    rule = RULES['omi-go-batch-publication-waiting']
    assert not rule['isPaused'] and rule['noDataState'] == 'Alerting' and rule['for'] == '30m'
    assert rule['labels'] == RULES['omi-go-batch-route-age-missing']['labels'] | {
        'alert_identity': rule['uid'],
        'severity': 'critical',
        'impact': 'product',
        'tier': 'page',
        'audience': 'human',
    }
    assert rule['notification_settings']['receiver'] == 'Omi - Services Alerting (Telegram)'
    assert rule['notification_settings']['mute_time_intervals'] == []
    assert rule['data'][0]['datasourceUid'] == 'gmp-cloud-run'
    assert expr(rule) == (
        'sum(max by (step) (omi_go_batch_unpublished_sessions_over_1h{job="prod-omi-workerd"}'
        ' and on (pod) (omi_go_batch_sampler_leader{job="prod-omi-workerd"} == 1)))'
    )


@pytest.mark.parametrize(
    'total, minutes, fires', [(500, 30, False), (501, 20, False), (501, 30, True), (None, 20, False), (None, 30, True)]
)
def test_publication_wait_requires_a_sustained_backlog(total, minutes, fires):
    rule = RULES['omi-go-batch-publication-waiting']
    frame = evaluate(rule, {'A': {} if total is None else {(): [total]}})
    samples = [(minute * 60, frame) for minute in range(minutes + 1)]
    result = episodes(rule, samples, 0, minutes * 60, 60)
    assert result['total_duration_seconds'] == (60 if fires else 0)


def test_publication_wait_reads_only_the_current_leader(tmp_path):
    promtool = os.environ.get('PROMTOOL_BIN') or shutil.which('promtool')
    if not promtool:
        pytest.skip('set PROMTOOL_BIN to replay the leader change')
    rule = RULES['omi-go-batch-publication-waiting']

    def series(name, labels, values):
        return {'series': f'{name}{{job="prod-omi-workerd",{labels}}}', 'values': values}

    waiting, leader = 'omi_go_batch_unpublished_sessions_over_1h', 'omi_go_batch_sampler_leader'
    # The old leader loses its lock at minute 10 and keeps exporting 501. No pod leads at minutes 10 to 14.
    case = {
        'interval': '1m',
        'input_series': [
            series(waiting, 'pod="old",step="create"', '300x30'),
            series(waiting, 'pod="old",step="update"', '201x30'),
            series(leader, 'pod="old"', '1x9 0x20'),
            series(waiting, 'pod="new",step="create"', '_x14 7x15'),
            series(waiting, 'pod="new",step="update"', '_x14 5x15'),
            series(leader, 'pod="new"', '0x14 1x15'),
        ],
        'promql_expr_test': [
            {
                'expr': expr(rule),
                'eval_time': f'{minute}m',
                'exp_samples': [] if total is None else [{'labels': '{}', 'value': total}],
            }
            for minute, total in ((0, 501), (9, 501), (10, None), (14, None), (15, 12), (30, 12))
        ],
    }
    fixture = tmp_path / 'publication.yml'
    fixture.write_text(json.dumps({'tests': [case]}))
    subprocess.run([promtool, 'test', 'rules', str(fixture)], check=True, timeout=30)


def test_damaged_audio_in_any_reader_fires_within_an_hour():
    rule = RULES['omi-go-session-audio-damaged']
    # increase alone misses a new instance whose first observed sample is already positive.
    metric = 'omi_go_batch_session_audio_damaged_total{project_id="based-hardware"}'
    assert 'overlap' in rule['annotations']['user_impact']
    assert 'repair' in rule['annotations']['safe_next_action']
    assert expr(rule) == (
        f'sum((increase({metric}[30m]) > 0) or '
        f'(max_over_time({metric}[30m]) unless max_over_time({metric}[30m] offset 30m))) or vector(0)'
    )
    assert rule['for'] == '5m' and not rule['isPaused']
    assert rule['data'][1]['model']['expression'] == '$A > 0'
    assert rule['data'][2]['model']['expression'] == 'C'
