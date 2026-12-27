"""The SCA-6348 stall page and account-deletion Sev1 fire on the ruling's thresholds."""

import importlib.util
from pathlib import Path

import pytest

from database.privacy_check_metrics import (
    POST_WINDOW_ACCOUNT_DELETED_OLDEST_AGE,
    POST_WINDOW_CENSUS_OBSERVED_AT,
    POST_WINDOW_EXECUTION_DUE,
    POST_WINDOW_FUTURE_STARTS,
    POST_WINDOW_FUTURE_STARTS_OBSERVED_AT,
    POST_WINDOW_OUTCOMES,
    POST_WINDOW_OVERDUE,
    POST_WINDOW_OVERDUE_OBSERVED_AT,
    POST_WINDOW_PROOF_DUE,
)

SCRIPT = Path(__file__).resolve().parents[2] / 'scripts/alert_backtest.py'
spec = importlib.util.spec_from_file_location('alert_backtest', SCRIPT)
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)


@pytest.mark.parametrize(
    'proof_due,proof_settled,execution_due,execution_settled,expected',
    [
        (0, 0, 0, 0, 0),
        (48000, 0, 0, 0, 1),  # proof stalled with work due
        (48000, 120, 0, 0, 0),
        (0, 0, 52, 0, 1),  # execution paused or failing with work due
        (10, 5, 52, 3, 0),
        (10, 5, 52, 0, 1),
    ],
)
def test_stall_page_needs_due_work_and_no_settlement(
    proof_due, proof_settled, execution_due, execution_settled, expected
):
    rule = b.rules()['omi-batch-privacy-late-sweep-stalled']
    assert b.seconds(rule['for']) == 6 * 3600
    assert rule['labels']['tier'] == 'page'
    frames = {
        'A': {(): [proof_due]},
        'B': {(): [proof_settled]},
        'C': {(): [execution_due]},
        'D': {(): [execution_settled]},
    }
    assert b.evaluate(rule, frames)[()] == expected


@pytest.mark.parametrize('age,expected', [(0, 0), (86400, 0), (86401, 1), (9 * 86400, 1)])
@pytest.mark.parametrize('uid', ['omi-bpp-account-deletion-overdue', 'omi-bpp-delayed-erasure-overdue'])
def test_an_overdue_erasure_pages_past_24_hours(uid, age, expected):
    rule = b.rules()[uid]
    assert rule['labels']['severity'] == 'critical' and rule['labels']['tier'] == 'page'
    assert b.evaluate(rule, {'A': {(): [age]}}) == {(): expected}


def test_alert_queries_read_only_published_families():
    names = set()
    for uid in (
        'omi-batch-privacy-late-sweep-stalled',
        'omi-bpp-account-deletion-overdue',
        'omi-bpp-delayed-erasure-overdue',
        'omi-bpp-delayed-erasure-future-start',
        'omi-bpp-late-sweep-census-stale',
    ):
        for query in b.rules()[uid]['data']:
            if query['datasourceUid'] == 'gmp-cloud-run':
                names |= b.metric_names(query['model']['expr'])
    published = {
        sample.name
        for metric in (
            POST_WINDOW_PROOF_DUE,
            POST_WINDOW_EXECUTION_DUE,
            POST_WINDOW_ACCOUNT_DELETED_OLDEST_AGE,
            POST_WINDOW_CENSUS_OBSERVED_AT,
            POST_WINDOW_FUTURE_STARTS,
            POST_WINDOW_FUTURE_STARTS_OBSERVED_AT,
            POST_WINDOW_OUTCOMES,
            POST_WINDOW_OVERDUE,
            POST_WINDOW_OVERDUE_OBSERVED_AT,
        )
        for family in metric.collect()
        for sample in family.samples
    }
    assert names <= published


def test_future_start_alert_uses_latest_fresh_count_or_a_day_without_measurement():
    rule = b.rules()['omi-bpp-delayed-erasure-future-start']
    assert rule['labels']['tier'] == 'agent' and rule['notification_settings']['mute_time_intervals'] == [
        'omi-tier-silent'
    ]
    assert b.seconds(rule['for']) == 1800
    expr = rule['data'][0]['model']['expr']
    assert 'topk by (project_id) (1,' in expr and ' < 1500)' in expr
    # A count that never succeeded reads as zero, so it is stale from the start and stays so.
    assert f"[1d])) or vector(0)) < bool (time() - {86400 - int(b.seconds(rule['for']))}))" in expr
    assert b.evaluate(rule, {'A': {(): [0]}}) == {(): 0}
    assert b.evaluate(rule, {'A': {(): [1]}}) == {(): 1}
