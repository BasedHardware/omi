"""A page without its receipt never settles, and only the alert says so."""

import json
import re
from pathlib import Path

from scripts.alert_backtest import math_expression
from utils.batch_pipeline.record_partial import RERUNS, PartialRerunOutcome

BACKEND = Path(__file__).resolve().parents[2]
UID = 'omi-record-partial-receipt-expired'


def rule():
    [found] = [r for r in json.loads((BACKEND / 'charts/monitoring/alert-rules.json').read_text()) if r['uid'] == UID]
    return found


def test_one_lost_receipt_is_enough():
    condition = next(node for node in rule()['data'] if node['refId'] == 'C')['model']['expression']
    assert not math_expression(condition, {'A': 0}) and math_expression(condition, {'A': 1})


def test_the_alert_reads_what_the_drain_counts():
    query = rule()['data'][0]['model']['expr']
    [metric] = RERUNS.collect()
    assert f'{metric.name}_total{{' in query and f'outcome="{PartialRerunOutcome.RECEIPT_EXPIRED}"' in query
    # Without any receipt left the recording is looked at once a day, so the window is longer than a day.
    assert int(re.search(r'\[(\d+)h\]', query).group(1)) > 24
