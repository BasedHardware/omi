#!/usr/bin/env python3
"""Tier 1 power-proxy CLI: score run bundles and compare A/B batches.

  score   BUNDLE.json [--event-log LOG.jsonl] --out DIR   -> DIR/power_summary.json
  compare --before DIR_OR_FILE... --after DIR_OR_FILE... [--out FILE]

A batch argument is a power_summary.json file, a run directory containing one,
or a Tier 2 power_device_receipt.json (its trials are expanded). Exit 0 when the
comparison passes, 1 on regression or inconclusive variance, 2 on invalid input.
See POWER_README.md.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import sys

_spec = importlib.util.spec_from_file_location('power_proxy_scorer', Path(__file__).with_name('power_proxy_scorer.py'))
scorer = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(scorer)


def load_bundle(path, event_log=None):
    bundle = json.loads(Path(path).read_text())
    if not isinstance(bundle, dict):
        raise ValueError('bundle must be a JSON object')
    if event_log is not None:
        if bundle.get('network_events'):
            raise ValueError('pass network_events in the bundle or --event-log, not both')
        bundle['network_events'] = scorer.read_event_log(Path(event_log).read_text().splitlines())
    return bundle


def load_batch(paths):
    summaries = []
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            path = path / 'power_summary.json'
        value = json.loads(path.read_text())
        if value.get('schema') == 'omi.power_device_receipt/v1':
            summaries.extend(value['trials'])
        else:
            summaries.append(value)
    return summaries


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.pending')
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + '\n')
    temporary.replace(path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    run = sub.add_parser('score', help='score one run bundle')
    run.add_argument('bundle')
    run.add_argument('--event-log', help='JSONL from power_radio_proxy.py')
    run.add_argument('--out', required=True, help='output directory')
    versus = sub.add_parser('compare', help='A/B compare two batches')
    versus.add_argument('--before', nargs='+', required=True)
    versus.add_argument('--after', nargs='+', required=True)
    versus.add_argument('--max-regression-percent', type=float, default=5.0)
    versus.add_argument('--max-cv-percent', type=float, default=10.0)
    versus.add_argument('--min-runs', type=int, default=2)
    versus.add_argument('--out')
    args = parser.parse_args(argv)
    if args.command == 'score':
        summary = scorer.score(load_bundle(args.bundle, args.event_log))
        write_json(Path(args.out) / 'power_summary.json', summary)
        print(f"estimated_mw={summary['estimated_mw']:.3f} radio_duty={summary['budgets']['radio']['duty_cycle']:.3f} "
              f"bursts={summary['budgets']['radio']['bursts']}")
        return 0
    result = scorer.compare(load_batch(args.before), load_batch(args.after),
                            args.max_regression_percent, args.max_cv_percent, args.min_runs)
    if args.out:
        write_json(args.out, result)
    print(f"{result['verdict']}: median {result['before']['median']:.3f} -> {result['after']['median']:.3f} "
          f"{result['headline_unit']} "
          f"({result['change_percent']}%), noisy={result['gates']['noisy_arms']}")
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ValueError, KeyError, OSError, json.JSONDecodeError) as error:
        print(f'power proxy: {error}', file=sys.stderr)
        raise SystemExit(2)
