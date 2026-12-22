"""Backtest the oldest-finalization-job rule and its freshness companion with real PromQL."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile

import yaml

AGE = 'listen_finalization_oldest_nonterminal_age_seconds'
WAITS = 'listen_finalization_archive_waits'
LONGEST_WAIT = 'listen_finalization_oldest_archive_wait_age_seconds'
SUMMARY = 'listen_finalization_summary_last_success_timestamp_seconds'
OLDEST, STALE = 'omi-capture-oldest-nonterminal', 'omi-capture-summary-stale'
MISSING_AUDIO = 'omi-finalization-archive-waits'

# What the summary publishes for a 30-hour missing-audio wait while a worker holds its lease: healthy for the first
# two minutes, then the job's age. tests/unit/test_finalization_queue_age.py checks both against the real read.
RECHECK_IN_PROGRESS_AGE = 0.0
HUNG_RECHECK_AGE = 108000.0


def _pod(name, *, age, summary, waits=None, longest_wait=None):
    values = {AGE: age, SUMMARY: summary, WAITS: waits, LONGEST_WAIT: longest_wait}
    return [{'series': f'{metric}{{pod="{name}"}}', 'values': v} for metric, v in values.items() if v is not None]


def _alert(rule):
    query, _, condition = rule['data']
    evaluator = condition['model']['conditions'][0]['evaluator']
    assert evaluator['type'] == 'gt'
    (limit,) = evaluator['params']
    return {'alert': rule['uid'], 'expr': f"({query['model']['expr']}) > {limit:g}", 'for': rule['for']}


def _either_alert(rule):
    """Translate the rule's "$A > x || $B > y" math node; each query returns one unlabeled value."""
    first, second, math = (node['model'] for node in rule['data'][:3])
    age_limit, count_limit = re.fullmatch(r'\$A > (\d+) \|\| \$B > (\d+)', math['expression']).groups()
    expr = f"({first['expr']}) > {age_limit} or ({second['expr']}) > {count_limit}"
    return {'alert': rule['uid'], 'expr': expr, 'for': rule['for']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--promtool', required=True, type=Path)
    tool = parser.parse_args().promtool.resolve()
    backend = Path(__file__).resolve().parents[2]
    rules = {
        rule['uid']: rule
        for export in ('resilience.json', 'pusher-finalization.json')
        for rule in json.loads((backend / 'charts/monitoring/alerts' / export).read_text())
    }
    expr = rules[OLDEST]['data'][0]['model']['expr']
    # promtool cannot express Grafana's no-data state: an empty result pages after the same hold.
    assert rules[OLDEST]['noDataState'] == 'Alerting'

    def firing(minute, *uids):
        return [
            {
                'eval_time': f'{minute}m',
                'alertname': uid,
                'exp_alerts': [{'exp_labels': {}, 'exp_annotations': {}}] if uid in uids else [],
            }
            for uid in (OLDEST, STALE, MISSING_AUDIO)
        ]

    def value(minute, number):
        samples = [] if number is None else [{'labels': '{}', 'value': number}]
        return {'expr': expr, 'eval_time': f'{minute}m', 'exp_samples': samples}

    def case(name, series, values, alerts):
        return {
            'name': name,
            'interval': '1m',
            'input_series': series,
            'promql_expr_test': values,
            'alert_rule_test': [entry for group in alerts for entry in group],
        }

    tests = [
        case(
            'a stuck job pages although an older pod reports a young one',
            _pod('newest', age='3660+60x40', summary='0+60x40') + _pod('older', age='5x40', summary='0x40'),
            [value(0, 3660), value(20, 4860)],
            [firing(14), firing(15, OLDEST), firing(40, OLDEST)],
        ),
        case(
            'a pod that lost the lease cannot keep the alert firing',
            _pod('newest', age='5x40', summary='0+60x40') + _pod('older', age='9000x40', summary='0x40'),
            [value(20, 5)],
            [firing(20), firing(40)],
        ),
        case(
            'a stuck job keeps paging while the newest summary moves between pods',
            _pod('a', age='3660+120x10 4860x20', summary='0+60x10 600x20')
            + _pod('b', age='5x10 4320+60x19', summary='0x10 660+60x19'),
            [value(10, 4860), value(12, 4380)],
            [firing(14), firing(15, OLDEST), firing(29, OLDEST)],
        ),
        case(
            'two pods with the same newest summary: the older job counts',
            _pod('a', age='5x40', summary='0+60x40') + _pod('b', age='4000x40', summary='0+60x40'),
            [value(20, 4000)],
            [firing(15, OLDEST)],
        ),
        case(
            'no new summary: the last healthy age stays and the freshness rule pages',
            _pod('a', age='5x60', summary='0x60') + _pod('b', age='9x60', summary='_x1 0x58'),
            [value(40, 9)],
            [firing(20), firing(21, STALE), firing(40, STALE)],
        ),
        case(
            'no new summary: a stuck job keeps paging',
            _pod('a', age='4000x60', summary='0x60'),
            [value(40, 4000)],
            [firing(40, OLDEST, STALE)],
        ),
        case(
            'one sample taken during a recheck, held for 17 minutes, does not page',
            _pod('a', age=f'0x2 {RECHECK_IN_PROGRESS_AGE:g}x17 0x20', summary='0+60x2 180x17 1260+60x20'),
            [value(10, 0)],
            [firing(18), firing(20), firing(22)],
        ),
        case(
            'the same held sample pages when the worker hangs with the lease',
            _pod('a', age=f'0x2 {HUNG_RECHECK_AGE:g}x17 0x20', summary='0+60x2 180x17 1260+60x20'),
            [value(10, HUNG_RECHECK_AGE)],
            [firing(17), firing(18, OLDEST), firing(20, OLDEST), firing(22)],
        ),
        case(
            'the newest pod crashes while a job is stuck: its last age counts until the next summary',
            _pod('crashed', age='4000+60x10 stale', summary='0+60x10 stale')
            + _pod('older', age='5x60', summary='0x60')
            + _pod('next', age='_x18 5080+60x42', summary='_x18 1080+60x42'),
            [value(10, 4600), value(17, 4600), value(18, 5080)],
            [firing(14), firing(15, OLDEST), firing(20, OLDEST), firing(40, OLDEST)],
        ),
        case(
            'the newest pod crashes healthy: an old pod with an old age does not come back',
            _pod('crashed', age='5x10 stale', summary='0+60x10 stale')
            + _pod('older', age='9000x70', summary='0x70')
            + _pod('next', age='_x35 5x35', summary='_x35 2100+60x35'),
            [value(11, 5), value(34, 5), value(60, 5)],
            [firing(30), firing(45), firing(60)],
        ),
        case(
            'every series gone: the last age counts for 30 minutes, then Grafana treats the empty query as firing',
            _pod('a', age='5x5 stale', summary='0+60x5 stale'),
            [value(5, 5), value(34, 5), value(36, None)],
            [firing(20), firing(26, STALE)],
        ),
    ]
    fresh = {'age': '0x120', 'summary': '0+60x120'}
    tests += [
        case(
            'a wait that passes 24 hours warns after an hour and does not page',
            _pod('a', **fresh, waits='1x120', longest_wait='85800+60x120'),
            [],
            [firing(70), firing(71, MISSING_AUDIO), firing(120, MISSING_AUDIO)],
        ),
        case(
            'more than 50 young waits warn',
            _pod('a', **fresh, waits='50x10 51x110', longest_wait='600x120'),
            [],
            [firing(70), firing(71, MISSING_AUDIO)],
        ),
        case(
            'ordinary waits, and an old pod with old waits, stay quiet',
            _pod('a', **fresh, waits='50x120', longest_wait='86400x120')
            + _pod('older', age='0x120', summary='0x120', waits='900x120', longest_wait='900000x120'),
            [],
            [firing(60), firing(120)],
        ),
        case(
            'listeners that do not publish the wait gauges yet stay quiet',
            _pod('a', **fresh),
            [],
            [firing(120)],
        ),
    ]
    with tempfile.TemporaryDirectory(prefix='oldest-finalization-job-promql-') as directory:
        root = Path(directory)
        alerts = [_alert(rules[OLDEST]), _alert(rules[STALE]), _either_alert(rules[MISSING_AUDIO])]
        groups = [{'name': 'finalization', 'rules': alerts}]
        (root / 'rules.yml').write_text(yaml.safe_dump({'groups': groups}))
        (root / 'tests.yml').write_text(
            yaml.safe_dump({'rule_files': ['rules.yml'], 'evaluation_interval': '1m', 'tests': tests})
        )
        subprocess.run([str(tool), 'test', 'rules', 'tests.yml'], cwd=root, check=True)


if __name__ == '__main__':
    main()
