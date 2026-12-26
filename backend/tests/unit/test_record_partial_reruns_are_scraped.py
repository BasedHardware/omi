"""The outcomes of partial recordings reach monitoring from the service that drains recordings."""

import re
from pathlib import Path

import yaml

from utils.batch_pipeline.record_partial import RERUNS

BACKEND = Path(__file__).resolve().parents[2]


def test_the_counter_is_scraped_where_recordings_are_drained():
    profile = yaml.safe_load((BACKEND / 'deploy/cloud_run_gmp_backend_integration.yaml').read_text())
    [metric] = RERUNS.collect()
    for relabel in profile['spec']['endpoints'][0]['metricRelabeling']:
        if relabel['sourceLabels'] == ['__name__'] and relabel['action'] in {'keep', 'drop'}:
            matched = re.fullmatch(relabel['regex'], f'{metric.name}_total') is not None
            assert matched == (relabel['action'] == 'keep')
