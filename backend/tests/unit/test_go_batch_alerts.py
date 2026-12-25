"""Go Batch route alerts (SCA-10339): agent tickets, never pages."""

import json
from pathlib import Path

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
