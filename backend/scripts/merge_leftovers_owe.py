#!/usr/bin/env python3
# LIFECYCLE: one-time (SCA-11150); delete once no rolled-back merge from before that release is left (90 days).
"""Count the copies that stopped merges left, and owe the cleanup of those stopped in a given window. Dry run by default.

    python scripts/merge_leftovers_owe.py --since 2026-12-26T12:00:00Z --until 2026-12-29T12:00:00Z

That prints totals and writes nothing. ``--apply`` owes the jobs in the window, and the sweep then deletes their
copies, so it needs David's approval of the window and the job count.

``--since`` is when the release that keeps hidden sound in a merge (#30781) began to serve, and ``--until`` when every
service ran the code that owes its own cleanup. Jobs outside the window are counted and never owed. This script deletes nothing. The finalization sweep
does, with every check in ``utils/conversations/merge_leftovers.py``. Run it once every pod serves that code. A second
run owes only what the first one missed.

Reads one job row per rolled-back merge of the last 90 days and lists up to 18 folders for each. Prints totals, no IDs.
"""

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from google.cloud.firestore_v1.base_query import FieldFilter

from database import conversation_merge_jobs as store
from database._client import get_firestore_client
from utils.conversations.merge_leftovers import listed

MAX_JOBS = 5000


def run(since: datetime, until: datetime, apply: bool, *, firestore_client) -> dict:
    query = (
        firestore_client.collection(store.COLLECTION)
        .where(filter=FieldFilter('kind', '==', store.KIND))
        .where(filter=FieldFilter('phase', '==', 'rolled_back'))
        .limit(MAX_JOBS + 1)
    )
    jobs = [(snapshot.id, snapshot.to_dict() or {}) for snapshot in query.stream()]
    if len(jobs) > MAX_JOBS:
        raise SystemExit(f'more than {MAX_JOBS} rolled-back merges; nothing was owed')
    totals = {'window': [since.isoformat(), until.isoformat()], 'rows_read': len(jobs), 'owed': 0}
    totals |= {part: Counter() for part in ('before', 'inside', 'after', 'admitted_per_day')}
    for job_id, row in jobs:
        totals['admitted_per_day'][row['created_at'].date().isoformat()] += 1
        if not store.unowed(row):
            continue
        copies = listed(row['uid'], row['merge_target_id'])
        at = row['updated_at']
        found = totals['before' if at < since else 'inside' if at < until else 'after']
        found.update(jobs=1, jobs_with_copies=bool(copies), objects=len(copies), bytes=sum(b.size or 0 for b in copies))
        if apply and store.owe_leftovers(job_id, since, until, firestore_client=firestore_client):
            totals['owed'] += 1
    return totals


def moment(text: str) -> datetime:
    value = datetime.fromisoformat(text.replace('Z', '+00:00'))
    if value.tzinfo is None or value > datetime.now(timezone.utc):
        raise argparse.ArgumentTypeError('needs a past time with its zone')
    return value


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--since', type=moment, required=True)
    parser.add_argument('--until', type=moment, required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    print(
        json.dumps(
            run(args.since, args.until, args.apply, firestore_client=get_firestore_client()), indent=2, sort_keys=True
        )
    )
