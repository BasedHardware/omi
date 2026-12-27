#!/usr/bin/env python3
"""Count stored restricted memories by what the secret-text check says about them.

Read-only: it never writes to Firestore and prints totals per reason, never text or ids.
Every memory row costs one read, restricted or not, so no new index is needed. A run stops
at --max-reads; run the same command again to continue from --state-file. That file (0600)
holds the scan position, which is a document path: keep it private and delete it after the
last run.

    python scripts/count_restricted_memory_text.py --project <project> --max-reads 20000 --state-file <path>
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from models.product_memory import NEVER_LISTED_LABELS, RESTRICTED_SENSITIVITY_LABELS, memory_secret_text_reason

PAGE_SIZE = 300
FIELDS = ['sensitivity_labels', 'content', 'body', 'slot', 'trigger_condition', 'promotion.tags']


def reason_for(row: dict[str, Any]) -> str | None:
    """The total this row counts toward, or None when it carries no restricted label."""
    restricted = RESTRICTED_SENSITIVITY_LABELS.intersection(row.get('sensitivity_labels') or [])
    if not restricted:
        return None
    if restricted & NEVER_LISTED_LABELS:
        return 'never_listed_label'
    item = SimpleNamespace(**{name: row.get(name) for name in ('content', 'body', 'slot', 'trigger_condition')})
    item.promotion = row.get('promotion')
    return memory_secret_text_reason(item) or 'ordinary_text'


def count(db: Any, *, max_reads: int, state_file: Path) -> dict[str, Any]:
    state = json.loads(state_file.read_text()) if state_file.exists() else {}
    totals, cursor, reads, done = Counter(state.get('totals')), state.get('cursor'), 0, state.get('done', False)
    while not done and reads < max_reads:
        limit = min(PAGE_SIZE, max_reads - reads)
        query = db.collection_group('memory_items').select(FIELDS).order_by('__name__').limit(limit)
        if cursor:
            query = query.start_after({'__name__': db.document(cursor)})
        page = list(query.stream())
        reads += len(page)
        totals.update(reason for snapshot in page if (reason := reason_for(snapshot.to_dict() or {})))
        cursor, done = page[-1].reference.path if page else cursor, len(page) < limit
        partial = state_file.with_suffix('.partial')
        with os.fdopen(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w') as handle:
            json.dump({'cursor': cursor, 'done': done, 'totals': totals}, handle)
        partial.replace(state_file)
    return {'reads_this_run': reads, 'done': done, 'totals': dict(sorted(totals.items()))}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--project', required=True)
    parser.add_argument('--max-reads', type=int, required=True, help='stop after this many document reads')
    parser.add_argument('--state-file', type=Path, required=True, help='private file that lets the next run continue')
    args = parser.parse_args()
    if args.max_reads < 1:
        parser.error('--max-reads must be at least 1')

    from google.cloud import firestore

    from database.operator_firestore import operator_firestore_database

    db = firestore.Client(project=args.project, database=operator_firestore_database(args.project))
    print(json.dumps(count(db, max_reads=args.max_reads, state_file=args.state_file), indent=2))


if __name__ == '__main__':
    main()
