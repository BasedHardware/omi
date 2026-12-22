"""Compare two results files from run.py and flag regressions.

Exit status: 0 when the candidate is no worse than the base past the thresholds, 1 when it regressed, 2 on misuse.
Both files must be scored on the same dataset digest, otherwise the comparison is refused.
Unresolved trap judge cache misses also prevent comparison.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

# metric: (direction, tolerated change). +1 means higher is better.
THRESHOLDS: dict[str, tuple[int, float]] = {
    'keep_recall': (1, 0.03),
    'critical_recall': (1, 0.03),
    'precision': (1, 0.05),
    'distinct_precision': (1, 0.05),
    'noise_rate': (-1, 0.05),
    'trap_hit_rate': (-1, 0.02),
}
COUNT_THRESHOLDS: dict[str, int] = {'wrong_subject': 1, 'errors': 0}


def _conversation_sets(condition: dict[str, Any]) -> tuple[set[str], set[str]]:
    missed, traps = set(), set()
    for row in condition['conversations']:
        missed.update(f"{row['conversation']}/{item['id']}" for item in row['keep_missed'])
        traps.update(f"{row['conversation']}/{item['id']}" for item in row['traps_hit'])
    return missed, traps


def _labels(condition: dict[str, Any]) -> dict[str, str]:
    text: dict[str, str] = {}
    for row in condition['conversations']:
        for item in row['keep_missed']:
            text[f"{row['conversation']}/{item['id']}"] = item['fact']
        for item in row['traps_hit']:
            text[f"{row['conversation']}/{item['id']}"] = f"[{item['trap']}] {item['claim']}"
    return text


def compare(base: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    if base['meta']['dataset_sha256'] != candidate['meta']['dataset_sha256']:
        raise ValueError('dataset_mismatch: rerun both sides on the same days')
    for side, run in (('base', base), ('candidate', candidate)):
        trap_judge: dict[str, Any] = run['meta'].get('trap_judge') or {}
        misses = trap_judge.get('misses', 0)
        if misses > 0:
            raise ValueError(f'trap_judge_misses: {side} has {misses} unconfirmed trap candidates; rerun with a judge')
    shared = [name for name in base['conditions'] if name in candidate['conditions']]
    if not shared:
        raise ValueError('no_shared_condition')
    result: dict[str, Any] = {'regressed': False, 'conditions': {}}
    for name in shared:
        before, after = base['conditions'][name], candidate['conditions'][name]
        old, new = before['aggregate'], after['aggregate']
        metrics: dict[str, Any] = {}
        regressions: list[str] = []
        for metric, (direction, tolerance) in THRESHOLDS.items():
            if old.get(metric) is None or new.get(metric) is None:
                continue
            delta = round(new[metric] - old[metric], 4)
            metrics[metric] = {'base': old[metric], 'candidate': new[metric], 'delta': delta}
            if direction * delta < -tolerance:
                regressions.append(metric)
        for metric, tolerance in COUNT_THRESHOLDS.items():
            delta = new[metric] - old[metric]
            metrics[metric] = {'base': old[metric], 'candidate': new[metric], 'delta': delta}
            if delta > tolerance:
                regressions.append(metric)
        old_missed, old_traps = _conversation_sets(before)
        new_missed, new_traps = _conversation_sets(after)
        labels = {**_labels(before), **_labels(after)}
        result['conditions'][name] = {
            'metrics': metrics,
            'regressions': regressions,
            'newly_missed': {key: labels[key] for key in sorted(new_missed - old_missed)},
            'newly_found': {key: labels[key] for key in sorted(old_missed - new_missed)},
            'new_trap_hits': {key: labels[key] for key in sorted(new_traps - old_traps)},
            'fixed_trap_hits': {key: labels[key] for key in sorted(old_traps - new_traps)},
        }
        result['regressed'] = result['regressed'] or bool(regressions)
    return result


def render(result: dict[str, Any]) -> str:
    lines = [f"verdict: {'REGRESSED' if result['regressed'] else 'ok'}"]
    for name, condition in result['conditions'].items():
        lines.append(f'\n[{name}]')
        for metric, values in condition['metrics'].items():
            flag = '  <- regression' if metric in condition['regressions'] else ''
            lines.append(f"  {metric}: {values['base']} -> {values['candidate']} ({values['delta']:+}){flag}")
        for title, key in (
            ('newly missed', 'newly_missed'),
            ('new trap hits', 'new_trap_hits'),
            ('newly found', 'newly_found'),
            ('fixed trap hits', 'fixed_trap_hits'),
        ):
            if condition[key]:
                lines.append(f'  {title}:')
                lines.extend(f'    {label}: {text}' for label, text in condition[key].items())
    return '\n'.join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('--json', action='store_true', help='print the comparison as JSON')
    args = parser.parse_args(argv)
    try:
        result = compare(
            json.loads(args.base.read_text(encoding='utf-8')), json.loads(args.candidate.read_text(encoding='utf-8'))
        )
    except ValueError as exc:
        print(f'memory_accuracy compare: {exc}', file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False) if args.json else render(result))
    return 1 if result['regressed'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
