"""Merge review age, stock and outcomes are observable on every dispatcher."""

from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import re
from unittest.mock import Mock

import pytest
import yaml
from google.api_core.exceptions import FailedPrecondition

from database import privacy_check_metrics as metrics
from scripts.check_prometheus_gmp_keep import kept, profile_rules

BACKEND = Path(__file__).resolve().parents[2]
NAMES = ('omi_sync_originals_owed_oldest_seconds', 'omi_sync_originals_owed_records', 'omi_sync_merge_cleanup_total')


@pytest.mark.parametrize('failure', ['index', 'count', 'scan'])
@pytest.mark.parametrize('label', ['merge_cleanup', 'merge_owner_deleted', 'merge_result_missing'])
def test_unreadable_source_review_count_is_unknown(failure, label):
    now = datetime.now(timezone.utc)
    client = Mock()
    queue = client.collection.return_value.order_by.return_value
    first = Mock()
    first.get.return_value = now - timedelta(hours=2)
    query = queue.select.return_value.limit.return_value
    query.stream.return_value = [first]
    count = queue.count.return_value
    count.get.return_value = [[Mock(value=1)]]
    age = metrics.ORIGINALS_OWED_AGE.labels(label)
    stock = metrics.ORIGINALS_OWED.labels(label)
    metrics.observe_merge_cleanup(client, now)
    assert age._value.get() == 7200 and stock._value.get() == 1
    if failure == 'scan':
        metrics.observe_session_audio_scan_failure()
    else:
        if failure == 'index':
            query.stream.side_effect = FailedPrecondition('index missing')
        else:
            count.get.side_effect = TimeoutError()
        metrics.observe_merge_cleanup(client, now)
    assert math.isnan(age._value.get()) and math.isnan(stock._value.get())
    query.stream.side_effect = None
    query.stream.return_value = []
    metrics.observe_merge_cleanup(client, now)
    assert age._value.get() == stock._value.get() == 0


@pytest.mark.parametrize(
    'uid, label',
    [
        ('omi-merge-source-review', 'merge_cleanup'),
        ('omi-merge-owner-deleted', 'merge_owner_deleted'),
        ('omi-merge-result-missing', 'merge_result_missing'),
    ],
)
def test_the_review_age_rule_preserves_missing_samples(uid, label):
    for name in ('alert-rules.json', 'alerts/go-batch.json'):
        with (BACKEND / 'charts' / 'monitoring' / name).open(encoding='utf-8') as stream:
            rules = json.load(stream)
        rule = next(rule for rule in rules if rule['uid'] == uid)
        assert rule['noDataState'] == 'NoData'
        assert rule['data'][0]['model']['expr'] == f'max(omi_sync_originals_owed_oldest_seconds{{why="{label}"}} >= 0)'
        assert rule['data'][1]['model']['expression'] == '$A > 3600'
        assert rule['for'] == '15m'


@pytest.mark.parametrize('profile', ['sidecar', 'backend_integration', 'backend_sync', 'sync'])
def test_merge_review_is_scraped_on_cloud_run(profile):
    with (BACKEND / 'deploy' / f'cloud_run_gmp_{profile}.yaml').open(encoding='utf-8') as stream:
        rules = profile_rules(stream.read())
    for sample in NAMES:
        assert kept(rules, sample), sample


@pytest.mark.parametrize('chart', ['backend-listen', 'pusher'])
def test_merge_review_is_scraped_on_the_pod(chart):
    config = BACKEND / 'charts' / chart / f"prod_omi_{chart.replace('-', '_')}_values.yaml"
    with config.open(encoding='utf-8') as stream:
        rules = yaml.safe_load(stream)['podMonitoring']
    for sample in NAMES:
        assert not re.fullmatch(rules['dropMetrics'], sample)
        assert not any(
            re.fullmatch(f'({base})(_total|_created|_bucket|_sum|_count)?', sample) for base in rules['unreadFamilies']
        )
        # The bulk job exports the exact complement of the fast list.
        assert re.fullmatch(rules['fastMetrics'], sample) or rules['bulkInterval']
