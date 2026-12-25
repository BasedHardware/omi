#!/usr/bin/env python3
"""The email half of the free-history notice. It sends nothing. Runbook: backend/docs/free-history-30d.md.

Both commands read account ids from standard input, one per line, and print totals to standard error.

    # Which of these accounts the email may go to: the same check as the notice in the app
    python scripts/free_history_notice.py select < accounts.txt > recipients.txt

    # After sending: store the date the email named, for the accounts it was delivered to
    python scripts/free_history_notice.py record --sent-at 2027-01-10T15:00:00Z --starts-on 2027-01-20 --apply < delivered.txt

``record`` writes nothing without ``--apply``. The first stored date of an account stays.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database import free_history as free_history_db  # noqa: E402
from utils import free_history_notice as notice  # noqa: E402
from utils.conversations import history_gate  # noqa: E402


def select(uids: Iterable[str], now: datetime) -> tuple[list[str], Counter[str]]:
    """The accounts to email. The email names the rule's own date, so a date that is too near selects nobody."""
    chosen: list[str] = []
    totals: Counter[str] = Counter()
    for uid in uids:
        settings = notice.settings_for(uid)
        if settings is None:
            totals['control_or_no_rule'] += 1
            continue
        day = notice.due(uid, settings, now)
        if day == settings.starts_on:
            chosen.append(uid)
        totals['nothing_to_tell' if day is None else 'selected' if day == settings.starts_on else 'date_too_near'] += 1
    return chosen, totals


def record(uids: Iterable[str], sent_at: datetime, starts_on: date, *, apply: bool) -> Counter[str]:
    totals: Counter[str] = Counter()
    for uid in uids:
        if not apply:
            totals['would_check'] += 1
        elif free_history_db.record_notice(uid, sent_at, history_gate.start_of(starts_on), channel='email'):
            totals['stored'] += 1
        else:
            totals['already_told_or_no_account'] += 1
    return totals


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('select')
    recording = commands.add_parser('record')
    recording.add_argument('--sent-at', required=True, help='ISO-8601 time with a zone')
    recording.add_argument('--starts-on', required=True, help='the date the email named, YYYY-MM-DD')
    recording.add_argument('--apply', action='store_true')
    args = parser.parse_args(argv)
    now = datetime.now(timezone.utc)
    uids = sorted({line.strip() for line in sys.stdin} - {''})
    if args.command == 'select':
        chosen, totals = select(uids, now)
        sys.stdout.writelines(f'{uid}\n' for uid in chosen)
    else:
        sent_at = datetime.fromisoformat(args.sent_at.replace('Z', '+00:00'))
        starts_on = history_gate.parse_day(args.starts_on)
        if sent_at.tzinfo is None or sent_at > now:
            parser.error('--sent-at needs a zone and cannot be in the future')
        if starts_on is None or history_gate.start_of(starts_on) < sent_at + timedelta(days=history_gate.NOTICE_DAYS):
            parser.error(f'--starts-on must be a day at least {history_gate.NOTICE_DAYS} days after --sent-at')
        totals = record(uids, sent_at, starts_on, apply=args.apply)
    print(dict(totals), file=sys.stderr)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
