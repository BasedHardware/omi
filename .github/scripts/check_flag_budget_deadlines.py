"""ADR 0009: only new or edited exceptions need a current review date."""

import argparse
from datetime import date, datetime, timezone
import json

from economic_diff import changed

BUDGET = 'backend/config/flag_budget.json'


def violations(before, after, today):
    for name, row in after.items():
        if row == before.get(name) or 'review_by' not in row:
            continue
        try:
            if date.fromisoformat(row['review_by']) >= today:
                continue
        except (TypeError, ValueError):
            pass
        yield f'{BUDGET}: {name} needs a current review_by (UTC {today})'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', default='origin/main')
    args = parser.parse_args()
    for _, before, after in changed(args.base, None, BUDGET):
        previous = json.loads(before)['names'] if before else {}
        current = json.loads(after)['names'] if after else {}
        errors = list(violations(previous, current, datetime.now(timezone.utc).date()))
        if errors:
            print(*errors, sep='\n')
            return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
