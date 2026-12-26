"""Owns the alert on open live pages without words: when it rings, who gets it and which counters it reads."""

import json
from pathlib import Path

import pytest

from routers.listen.watched_stream import OMI_LISTEN_WATCHED_STREAM_TOTAL
from scripts.alert_backtest import math_expression

MONITORING = Path(__file__).resolve().parents[2] / 'charts' / 'monitoring'
UID = 'omi-live-words-not-attached'


def _rule(export):
    return next(rule for rule in json.loads((MONITORING / export).read_text()) if rule['uid'] == UID)


def _model(rule, ref):
    return next(node for node in rule['data'] if node['refId'] == ref)['model']


@pytest.mark.parametrize('export', ['alerts/transcription-services.json', 'alert-rules.json'])
@pytest.mark.parametrize(
    'wanted, not_attached, rings',
    [
        (3, 3, False),  # Three sessions at night, all without words.
        (29, 29, False),
        (30, 6, False),  # Exactly 20 %.
        (30, 7, True),
        (150, 30, False),
        (150, 31, True),
        (0, 0, False),
    ],
)
def test_it_rings_over_a_fifth_of_at_least_thirty_sessions(export, wanted, not_attached, rings):
    condition = _model(_rule(export), 'C')['expression']
    assert bool(math_expression(condition, {'A': wanted, 'B': not_attached / max(wanted, 1)})) is rings


def test_it_reads_a_day_of_the_outcomes_the_listen_service_exports():
    rule = _rule('alert-rules.json')
    exported = {sample.labels['outcome'] for sample in OMI_LISTEN_WATCHED_STREAM_TOTAL.collect()[0].samples}
    assert {'wanted', 'not_attached'} <= exported
    assert 'outcome="wanted"}[24h]' in _model(rule, 'A')['expr']
    assert 'outcome="not_attached"}[24h]' in _model(rule, 'B')['expr']


def test_it_reaches_people_once_a_day_and_is_not_muted():
    rule = _rule('alert-rules.json')
    assert (rule['labels']['tier'], rule['labels']['audience'], rule['labels']['severity']) == (
        'page',
        'human',
        'warning',
    )
    assert not rule['notification_settings'].get('mute_time_intervals')
    assert rule['notification_settings']['repeat_interval'] == '24h'
