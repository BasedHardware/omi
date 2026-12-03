"""Backtest the Core Features dead-letter panels across a summary lease handoff."""

import argparse
import json
from pathlib import Path
import subprocess
import tempfile

import yaml


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--promtool', required=True, type=Path)
    tool = parser.parse_args().promtool.resolve()
    dashboard_path = Path(__file__).resolve().parents[2] / 'charts/monitoring/dashboards/general/omi-core-features.json'
    dashboard = json.loads(dashboard_path.read_text())
    panels = {panel['id']: panel for panel in dashboard['panels']}
    tile = panels[31]['targets'][0]['expr'].replace('$__range', '1h')
    trend = panels[122]['targets'][0]['expr'].replace('$__interval', '1h').replace('${__interval_ms}', '3600000')

    # The old leader keeps exporting 10 after the lease moves. The new leader
    # first reports 9 after a replay, then reports 10 when another job arrives.
    stock = 'listen_finalization_jobs'
    timestamp = 'listen_finalization_summary_last_success_timestamp_seconds'
    input_series = [
        {'series': f'{stock}{{pod="old",status="dead_letter"}}', 'values': '10x120'},
        {'series': f'{timestamp}{{pod="old"}}', 'values': '0 60x119'},
        {'series': f'{stock}{{pod="new",status="dead_letter"}}', 'values': '_ _ 9x117 10'},
        {'series': f'{timestamp}{{pod="new"}}', 'values': '_ _ 120+60x118'},
    ]
    # Round the hourly rate for the assertion because delta extrapolates the
    # minute samples to the edges of the window.
    checks = [
        {'expr': expr, 'eval_time': minute, 'exp_samples': [{'labels': '{}', 'value': expected}]}
        for expr in (tile, f'round({trend})')
        for minute, expected in (('119m', 0), ('120m', 1))
    ]
    tests = {
        'evaluation_interval': '1m',
        'tests': [
            {
                'name': 'replay and lease handoff followed by one dead-letter arrival',
                'interval': '1m',
                'input_series': input_series,
                'promql_expr_test': checks,
            }
        ],
    }
    with tempfile.TemporaryDirectory(prefix='core-feature-dead-letters-promql-') as directory:
        test_file = Path(directory) / 'tests.yml'
        test_file.write_text(yaml.safe_dump(tests))
        subprocess.run([str(tool), 'test', 'rules', str(test_file)], check=True)


if __name__ == '__main__':
    main()
