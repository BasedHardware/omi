"""Gate an STT swap: compare a candidate engine's error rates with a base engine's, set by set.

    python -m evals.stt_wer.compare SCORES.json [CANDIDATE_SCORES.json] --base soniox --candidate parakeet \\
        [--tolerance 0.01] [--json]

Inputs are `evals.stt_wer.score --out` files (one file holding both engines, or one per side). A set regresses when
the candidate's pooled rate is worse than the base's by more than `--tolerance` (absolute, 0.01 = one point), or
when the candidate failed more blocks. Exit 0: no regression; 1: regressed; 2: misuse (no set scored by both).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def compare(
    base_scores: dict[str, Any], candidate_scores: dict[str, Any], base: str, candidate: str, tolerance: float = 0.01
) -> dict[str, Any]:
    sets: dict[str, Any] = {}
    for name, cells in sorted(base_scores['sets'].items()):
        old = cells.get(base)
        new = candidate_scores['sets'].get(name, {}).get(candidate)
        if not old or not new or (old['rate'] is None and new['rate'] is None and new['failed'] <= old['failed']):
            continue
        both = old['rate'] is not None and new['rate'] is not None
        delta = round(new['rate'] - old['rate'], 4) if both else None
        regressions = []
        if delta is not None and delta > tolerance:
            regressions.append(old['metric'])
        if new['failed'] > old['failed']:
            regressions.append('failed')  # also when every candidate block in the set failed and no rate exists
        sets[name] = {
            'metric': old['metric'],
            'base': old['rate'],
            'candidate': new['rate'],
            'delta': delta,
            'regressions': regressions,
        }
    if not sets:
        raise ValueError(f'no set scored by both {base!r} and {candidate!r}')
    return {
        'base': base,
        'candidate': candidate,
        'tolerance': tolerance,
        'regressed': any(s['regressions'] for s in sets.values()),
        'sets': sets,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('scores', type=Path)
    parser.add_argument('candidate_scores', type=Path, nargs='?')
    parser.add_argument('--base', required=True, help='base engine name, e.g. soniox')
    parser.add_argument('--candidate', required=True, help='candidate engine name, e.g. parakeet')
    parser.add_argument('--tolerance', type=float, default=0.01)
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)
    base_scores = json.loads(args.scores.read_text(encoding='utf-8'))
    candidate_scores = (
        json.loads(args.candidate_scores.read_text(encoding='utf-8')) if args.candidate_scores else base_scores
    )
    try:
        result = compare(base_scores, candidate_scores, args.base, args.candidate, args.tolerance)
    except ValueError as exc:
        print(f'stt_wer compare: {exc}', file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, indent=1))
    else:
        print(f"verdict: {'REGRESSED' if result['regressed'] else 'ok'} ({args.candidate} vs {args.base})")
        for name, row in result['sets'].items():
            flag = '  <- ' + ', '.join(row['regressions']) if row['regressions'] else ''
            delta = '-' if row['delta'] is None else f"{row['delta']:+}"
            print(f"  {name} {row['metric']}: {row['base']} -> {row['candidate']} ({delta}){flag}")
    return 1 if result['regressed'] else 0


if __name__ == '__main__':
    sys.exit(main())
