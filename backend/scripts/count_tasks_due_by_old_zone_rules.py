#!/usr/bin/env python3
# LIFECYCLE: permanent
"""Count future open tasks stored an hour off because their time was worked out with old zone rules.

Read-only: it never writes, and prints totals only (no ids, words or times). A task counts only
when all of this holds: due later than now, not completed, cancelled or deleted, not sent to another
task app, and its stored words and zone give exactly the stored time by the old rules and a time one
hour away by the pinned rules, through the parser that stored it. Most tasks keep no words; those are
totalled as ``no_stored_words`` and nothing is claimed about them.

It looks at accounts whose own time zone moved, so a task recorded in such a zone by an account that
is now elsewhere is not seen. ``--max-reads`` bounds the documents read (an empty query costs one);
``complete`` is false when the limit ended the count early.

The old rules come from an unpacked old pytz, for example:
    pip download --no-deps -d old pytz==2024.1 && unzip -d old old/pytz-*.whl
    python scripts/count_tasks_due_by_old_zone_rules.py --project PROJECT \\
        --old-zone-files old/pytz/zoneinfo --max-reads 5000
"""

import argparse
import json
import sys
import zoneinfo
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

import pytz

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from database.firestore_target import resolve_database_id
from utils.other.daily_summary_budget import ZONES_MOVED_SINCE_2024A
from utils.task_intelligence.reminder_policy import resolve_due

NEW_ZONE_FILES = Path(pytz.__file__).parent / 'zoneinfo'
USER_PAGE = 200
TASK_FIELDS = ('due', 'due_at', 'status', 'deleted', 'exported')
HOUR = timedelta(hours=1)


@contextmanager
def _rules(zone_files: Path) -> Iterator[None]:
    before = zoneinfo.TZPATH
    zoneinfo.reset_tzpath([str(zone_files.resolve())])
    zoneinfo.ZoneInfo.clear_cache()
    try:
        yield
    finally:
        zoneinfo.reset_tzpath(before)
        zoneinfo.ZoneInfo.clear_cache()


def _instant(words: str, zone: str, now: datetime, zone_files: Path) -> Optional[datetime]:
    with _rules(zone_files):
        # Only a full date and time gives an instant, and that does not depend on when it was said.
        return resolve_due(words, source_at=now, capture_timezone=zone).instant


def check_old_rules(zone_files: Path) -> None:
    """Refuse a folder that is not old rules: a wrong one would quietly count nothing."""
    if not (zone_files / 'America/Vancouver').is_file():
        raise ValueError('no zone files in --old-zone-files')
    with _rules(zone_files):
        winter = datetime(2026, 12, 25, 12, tzinfo=zoneinfo.ZoneInfo('America/Vancouver'))
        if winter.utcoffset() != -8 * HOUR:
            raise ValueError('--old-zone-files already has the new rules')


def classify(task: dict[str, Any], now: datetime, old_zone_files: Path) -> str:
    if task.get('deleted') or task.get('status') in ('completed', 'cancelled', 'superseded'):
        return 'not_open'
    if task.get('exported'):
        return 'sent_to_another_app'
    due = task.get('due') or {}
    words, zone, stored = due.get('expression'), due.get('timezone'), task.get('due_at')
    if due.get('kind') != 'instant' or not words or not zone or stored is None:
        return 'no_stored_words'
    if _instant(words, zone, now, old_zone_files) != stored:
        return 'not_reproduced'
    new = _instant(words, zone, now, NEW_ZONE_FILES)
    if new is None:
        return 'not_reproduced'
    return 'an_hour_off' if abs(new - stored) == HOUR else 'right'


def count(client: Any, *, old_zone_files: Path, max_reads: int, now: datetime) -> dict[str, Any]:
    check_old_rules(old_zone_files)
    totals: Counter[str] = Counter()
    left = max_reads
    last = None
    complete = False
    while left > 0:
        size = min(USER_PAGE, left)
        query = (
            client.collection('users')
            .where(filter=FieldFilter('time_zone', 'in', sorted(ZONES_MOVED_SINCE_2024A)))
            .order_by('__name__')
            .select(['time_zone'])
            .limit(size)
        )
        users = list((query.start_after(last) if last is not None else query).stream())
        left -= max(1, len(users))
        for user in users:
            if left <= 0:
                break
            tasks = (
                user.reference.collection('action_items')
                .where(filter=FieldFilter('completed', '==', False))
                .where(filter=FieldFilter('due_at', '>', now))
                .order_by('due_at')
                .select(TASK_FIELDS)
                .limit(left)
            )
            rows = list(tasks.stream())
            left -= max(1, len(rows))
            totals['accounts'] += 1
            for row in rows:
                totals['future_tasks'] += 1
                totals[classify(row.to_dict() or {}, now, old_zone_files)] += 1
        else:
            if len(users) < size:
                # With nothing left, the last account may have more tasks than were read.
                complete = left > 0 or not users
                break
            last = users[-1]
            continue
        break
    names = ('accounts', 'future_tasks', 'an_hour_off', 'right', 'not_reproduced', 'no_stored_words')
    return {
        **{name: totals[name] for name in (*names, 'sent_to_another_app', 'not_open')},
        'reads': max_reads - left,
        'complete': complete,
    }


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError('must be at least 1')
    return number


def main(argv: Optional[list[str]] = None, client: Any = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--project', required=True)
    parser.add_argument('--old-zone-files', required=True, type=Path, help='zoneinfo folder of pytz 2024.1')
    parser.add_argument('--max-reads', required=True, type=_positive, help='most documents to read')
    args = parser.parse_args(argv)
    client = client or firestore.Client(project=args.project, database=resolve_database_id(args.project))
    result = count(client, old_zone_files=args.old_zone_files, max_reads=args.max_reads, now=datetime.now(timezone.utc))
    print(json.dumps(result))


if __name__ == '__main__':
    main()
