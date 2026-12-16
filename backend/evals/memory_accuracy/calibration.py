"""Agreement of the matcher and the trap judge with hand verdicts in labels/match_review.jsonl.

Each reviewed row is one memory from a baseline run with the matcher's outcome, the judge's verdict where the matcher
proposed a trap, and the hand verdict: trap / not_trap for trap candidates, correct / wrong_label for matched keep
facts, unlabeled for memories no label covers.
"""

from __future__ import annotations

import json
from typing import Any

from evals.memory_accuracy.contracts import ROOT

REVIEW = ROOT / 'labels' / 'match_review.jsonl'


def summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    traps = [row for row in rows if row['matcher'] == 'trap']
    keeps = [row for row in rows if row['matcher'] == 'correct']
    unlabeled = [row for row in rows if row['matcher'] == 'unlabeled']
    return {
        'reviewed': len(rows),
        'trap_candidates': len(traps),
        'matcher_alone_agrees_on_traps': sum(row['hand'] == 'trap' for row in traps),
        'judge_agrees_on_traps': sum((row['hand'] == 'trap') == row.get('judge') for row in traps),
        'keep_matches_reviewed': len(keeps),
        'keep_matches_right': sum(row['hand'] == 'correct' for row in keeps),
        'unlabeled_reviewed': len(unlabeled),
        'unlabeled_right': sum(row['hand'] == 'unlabeled' for row in unlabeled),
        'unlabeled_worth_adding_to_gold': sum('candidate for gold' in row.get('note', '') for row in unlabeled),
    }


def main() -> int:
    rows = [json.loads(line) for line in REVIEW.read_text(encoding='utf-8').splitlines() if line.strip()]
    print(json.dumps(summary(rows), indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
