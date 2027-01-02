"""Missing series must alert: a lost batch sample or a recreated Pusher forwarding rule cannot read as healthy."""

import json
from pathlib import Path

import pytest

MONITORING = Path(__file__).resolve().parents[2] / 'charts/monitoring'


def _rule(export, uid):
    return next(rule for rule in json.loads((MONITORING / export).read_text()) if rule['uid'] == uid)


@pytest.mark.parametrize('export', ['alerts/batch-timeliness.json', 'alert-rules.json'])
def test_stale_batch_sample_pages_a_human(export):
    rule = _rule(export, 'omi-batch-timeliness-sample-stale')
    assert 'or vector(1e9)' in rule['data'][0]['model']['expr']
    assert rule['noDataState'] == 'Alerting'
    assert rule['labels']['tier'] == 'page'
    assert rule['labels']['audience'] == 'human'
    assert rule['labels']['severity'] == 'critical'
    settings = rule['notification_settings']
    assert settings['mute_time_intervals'] == []
    assert (settings['group_wait'], settings['group_interval'], settings['repeat_interval']) == ('30s', '5m', '4h')


@pytest.mark.parametrize('export', ['alerts/pusher.json', 'alert-rules.json'])
@pytest.mark.parametrize('uid', ['cew923rcn3ncwb', 'aew926uoh6o00c'])
def test_missing_pusher_lb_series_alerts_instead_of_reading_zero(export, uid):
    rule = _rule(export, uid)
    expression = rule['data'][0]['model']['expr']
    assert 'or vector(0)' not in expression
    assert 'response_code_class=' in expression
    assert rule['noDataState'] == 'Alerting'


@pytest.mark.parametrize('export', ['alerts/go-batch.json', 'alert-rules.json'])
def test_go_batch_route_age_keeps_its_zero_fallback(export):
    rule = _rule(export, 'omi-go-batch-route-age-missing')
    assert 'or vector(0)' in rule['data'][0]['model']['expr']
