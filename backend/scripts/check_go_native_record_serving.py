"""Verify Go native Record serving effect after a rollout flip (SCA-7495, SCA-9678).

Owns the deterministic post-flip readiness verdict from a 30-minute counter snapshot.
Fails closed (HOLD, exit 1) whenever Go native Record completions are zero, the
observation window is shorter than 30 minutes, or any stalled/fence_lost custody
fault occurred, so a zero-completion flip is caught immediately before retiring
Python batch serving.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Mapping

MIN_WINDOW_MINUTES = 30.0
_REQUIRED_KEYS = (
    'window_minutes',
    'go_completed',
    'go_completed_partial',
    'go_stalled',
    'go_fence_lost',
)


def _nonneg_number(snapshot: Mapping[str, Any], key: str) -> float | None:
    value = snapshot.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value < 0 or value != value:  # NaN check
        return None
    return float(value)


def evaluate_serving_effect(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    """Return PASS only when a >=30m window proves non-zero Go native Record completions."""
    reasons: list[str] = []
    values: dict[str, float] = {}
    for key in _REQUIRED_KEYS:
        parsed = _nonneg_number(snapshot, key)
        if parsed is None:
            reasons.append(f'invalid_{key}')
        else:
            values[key] = parsed
    if reasons:
        return {'decision': 'HOLD', 'reasons': reasons, 'completions': 0.0}

    if values['window_minutes'] < MIN_WINDOW_MINUTES:
        reasons.append('window_under_30m')
    completions = values['go_completed'] + values['go_completed_partial']
    if completions <= 0:
        reasons.append('zero_go_native_record_completions')
    if values['go_stalled'] > 0:
        reasons.append('go_native_record_stalled')
    if values['go_fence_lost'] > 0:
        reasons.append('go_native_record_fence_lost')

    declared_completions = _nonneg_number(snapshot, 'go_declared_server_batch_completed')
    if snapshot.get('require_declared_server_batch') is True and (
        declared_completions is None or declared_completions <= 0
    ):
        reasons.append('zero_declared_server_batch_completions')

    return {
        'decision': 'PASS' if not reasons else 'HOLD',
        'reasons': reasons,
        'completions': completions,
        'window_minutes': values['window_minutes'],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Verify non-zero Go native Record completions within 30m of flip.')
    parser.add_argument('snapshot', nargs='?', help='Path to JSON counter snapshot, or omit to read stdin.')
    args = parser.parse_args(argv)
    raw = Path(args.snapshot).read_text(encoding='utf-8') if args.snapshot else sys.stdin.read()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        print(json.dumps({'decision': 'HOLD', 'reasons': ['invalid_json'], 'completions': 0.0}))
        return 1
    if not isinstance(payload, Mapping):
        print(json.dumps({'decision': 'HOLD', 'reasons': ['invalid_payload'], 'completions': 0.0}))
        return 1
    verdict = evaluate_serving_effect(payload)
    print(json.dumps(verdict, sort_keys=True))
    return 0 if verdict['decision'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
