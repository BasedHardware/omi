#!/usr/bin/env python3
"""Store the date of the free-history notice email for the accounts it was delivered to.

Reads account ids from standard input, one per line. Writes nothing without ``--apply`` and prints totals only.
The first stored date of an account stays. Runbook: backend/docs/free-history-30d.md.

    python scripts/record_free_history_notice.py --sent-at 2027-01-10T15:00:00Z --apply < delivered.txt
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database import users as users_db  # noqa: E402


def record(uids: Iterable[str], sent_at: datetime, *, apply: bool) -> Counter[str]:
    totals: Counter[str] = Counter()
    for uid in sorted({line.strip() for line in uids} - {''}):
        if not apply:
            totals['would_check'] += 1
        elif users_db.record_free_history_notice(uid, sent_at, channel='email'):
            totals['stored'] += 1
        else:
            totals['already_told_or_no_account'] += 1
    return totals


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--sent-at', required=True, help='ISO-8601 time with a zone')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args(argv)
    sent_at = datetime.fromisoformat(args.sent_at.replace('Z', '+00:00'))
    if sent_at.tzinfo is None or sent_at > datetime.now(timezone.utc):
        parser.error('--sent-at needs a zone and cannot be in the future')
    print(dict(record(sys.stdin, sent_at, apply=args.apply)))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
