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


def test_an_inferred_deletion_alert_fires_on_the_first_case():
    rule = RULES['omi-go-session-inferred-deletion']
    condition = next(n for n in rule['data'] if n['refId'] == 'C')['model']['expression']
    assert not math_expression(condition, {'A': 0})
    # A recording that stays marked is one waiting row. increase() can read a first refusal as a little over 1.
    assert math_expression(condition, {'A': 1}) and math_expression(condition, {'A': 1.01}) and rule['for'] == '0m'
    code = MONITORING.parents[2] / 'backend-go'
    # Either series can be missing, and then the other one still fires.
    for name, source in {
        'omi_session_inferred_deletion_refusals_total': 'internal/adapters/sessionstore/erased.go',
        'omi_session_privacy_waiting_rows': 'cmd/workerd/session_privacy_purge.go',
    }.items():
        part = next(p for p in expr(rule).split(' + ') if name in p)
        assert part.endswith('or vector(0))') and f'"{name}"' in (code / source).read_text()
    # A new worker can already have refused a reply at its first scrape. increase() alone misses it.
    series = 'omi_session_inferred_deletion_refusals_total{job="prod-omi-workerd"}'
    first = f'max_over_time({series}[1h]) unless present_over_time({series}[1h] offset 1h)'
    assert f'(max({first}) or vector(0))' in expr(rule)
    assert 'reason="restore"' in expr(rule)
    assert 'inferred_deletion_return.sql' in rule['annotations']['safe_next_action']
    assert (code / 'internal/adapters/sessionstore/inferred_deletion_return.sql').is_file()
