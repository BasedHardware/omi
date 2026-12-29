"""Go Batch route tickets and the final vendor retry page."""

import json
from pathlib import Path

import pytest

from scripts.alert_backtest import math_expression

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


def test_damaged_audio_blocks_planning_and_fires_within_an_hour():
    rule = RULES['omi-go-session-audio-damaged']
    # increase alone misses a new instance whose first observed sample is already positive.
    metric = 'omi_go_batch_session_audio_damaged_total{job="prod-omi-workerd"}'
    assert expr(rule) == (
        f'sum((increase({metric}[30m]) > 0) or '
        f'(max_over_time({metric}[30m]) unless max_over_time({metric}[30m] offset 30m))) or vector(0)'
    )
    assert rule['for'] == '5m' and not rule['isPaused']
    assert rule['data'][1]['model']['expression'] == '$A > 0'
    assert rule['data'][2]['model']['expression'] == 'C'
