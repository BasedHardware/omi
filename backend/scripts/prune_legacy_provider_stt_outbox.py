#!/usr/bin/env python3
"""One-off cleanup of closed provider wake records written before TTL.

Run from backend/ as a module. The default dry run reads one page and reports
counts. Apply after all provider outbox writers stamp expiry at close.
"""

from __future__ import annotations

import argparse
import json
from time import sleep

from google.api_core.exceptions import FailedPrecondition, NotFound
from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from database.outbox_provider_stt import CLOSED, collection_name

PAGE_SIZE = 400


def _delete_page(client, snapshots):
    batch = client.batch()
    for snapshot in snapshots:
        batch.delete(snapshot.reference, option=firestore.LastUpdateOption(snapshot.update_time))
    try:
        batch.commit()
        return len(snapshots), 0
    except (FailedPrecondition, NotFound):
        # A reopen or TTL delete can invalidate the whole batch. Keep the original
        # preconditions when retrying so no replacement row is touched.
        conflicts = 0
        for snapshot in snapshots:
            try:
                snapshot.reference.delete(option=firestore.LastUpdateOption(snapshot.update_time))
            except (FailedPrecondition, NotFound):
                conflicts += 1
        return len(snapshots) - conflicts, conflicts


def prune(client, collection: str, *, apply: bool = False, limit: int | None = None) -> dict[str, int]:
    query = (
        client.collection(collection)
        .where(filter=FieldFilter('state', '==', CLOSED))
        .select(['expires_at'])
        .order_by('__name__')
    )
    counts = {'scanned': 0, 'legacy_closed': 0, 'deleted': 0, 'conflicts': 0}
    cursor = None
    while limit is None or counts['scanned'] < limit:
        size = PAGE_SIZE if limit is None else min(PAGE_SIZE, limit - counts['scanned'])
        page = query if cursor is None else query.start_after(cursor)
        snapshots = list(page.limit(size).stream(timeout=60))
        if not snapshots:
            break
        cursor = snapshots[-1]
        candidates = [snapshot for snapshot in snapshots if 'expires_at' not in snapshot.to_dict()]
        counts['scanned'] += len(snapshots)
        counts['legacy_closed'] += len(candidates)
        if apply and candidates:
            deleted, conflicts = _delete_page(client, candidates)
            counts['deleted'] += deleted
            counts['conflicts'] += conflicts
        if len(snapshots) < size:
            break
        if apply:
            sleep(1)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', required=True)
    parser.add_argument('--database', default='(default)')
    parser.add_argument('--stage', choices=('prod', 'dev'), required=True)
    parser.add_argument('--limit', type=int, help='Maximum rows examined (dry-run default: 400)')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error('--limit must be positive')
    limit = args.limit if args.apply else args.limit or PAGE_SIZE
    client = firestore.Client(project=args.project, database=args.database)
    print(json.dumps(prune(client, collection_name(args.stage), apply=args.apply, limit=limit)))


if __name__ == '__main__':
    main()
