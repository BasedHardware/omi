"""Offline coverage check for the two 24h aggregates. Never authorizes a rollout."""

import json
import math
import sys

ORIGINS = ('upload', 'status', 'list', 'reconcile')
CHECKS = ('fresh', 'terminal', 'recovery', 'edit', 'delete')


def check(report):
    rates = {}
    for arm in ('control', 'treatment'):
        row = report[arm]

        def count(name, *, allow_zero=False):
            value = row[name]
            if (
                type(value) not in (float, int)
                or not math.isfinite(value)
                or value < 0
                or (not value and not allow_zero)
            ):
                raise ValueError(f'{arm} invalid or missing {name}')
            return value

        if count('gaps', allow_zero=True):
            raise ValueError(f'{arm} has unresolved coverage or safety gaps')
        for check_name in CHECKS:
            expected = count(check_name + '_expected')
            if count(check_name + '_verified') != expected:
                raise ValueError(f'{arm} incomplete {check_name} parity')
        if count('fresh_accepted') > count('fresh_attempts'):
            raise ValueError(f'{arm} inconsistent fresh attempts')
        count('terminal_p95')
        count('recovered')
        cursors = count('opt_in_cursors', allow_zero=True)
        if cursors > count('opt_ins') or row['opt_ins'] > count('eligible') or bool(cursors) != (arm == 'treatment'):
            raise ValueError(f'{arm} invalid day exposure')
        first = count('first')
        changed = count('changed')
        reconcile = count('reconcile_changed')
        if reconcile > changed:
            raise ValueError(f'{arm} invalid reconcile subset')
        rates[arm] = {
            key: count(key + '_reads') / units for key, units in zip(ORIGINS, (first, first, changed, reconcile))
        }
    return rates


if __name__ == '__main__':
    try:
        print(json.dumps(check(json.load(sys.stdin)), indent=2, allow_nan=False))
    except (KeyError, TypeError, ValueError, OverflowError) as error:
        sys.exit(f'Incomplete pair: {error}')
