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


def test_playback_list_alerts_only_report_fleet_numbers():
    refused = RULES['omi-go-audio-list-refused']
    age = RULES['omi-go-audio-list-age']
    assert (
        expr(refused)
        == 'sum(increase(omi_go_batch_audio_claim_refused_total{job="prod-omi-workerd"}[3m])) or vector(0)'
    )
    assert refused['for'] == '10m'
    assert expr(age) == 'max(omi_go_batch_audio_leave_out_age_seconds{job="prod-omi-workerd"}) or vector(0)'
    for rule, threshold in [(refused, 0), (age, 30 * 3600)]:
        assert rule['labels']['severity'] == 'ticket'
        assert rule['annotations']['runbook'] == 'backend/docs/runbooks/batch-runtime-ramp.md'
        decision = next(n for n in rule['data'] if n['refId'] == 'C')['model']['expression']
        assert not math_expression(decision, {'A': threshold})
        assert math_expression(decision, {'A': threshold + 1})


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
