#!/usr/bin/env python3
"""Set ``deleted: true`` on conversation rows that have a deletion tombstone and no flag.

A delete commits both together, so the script brings every row to that state. It erases nothing and never
prints an ID. In the same commit it puts ``erase_owed: true`` on the tombstone, which
``complete_half_deleted_conversations.py`` counts as ``conversation_erase_owed``. A recording that
started after its tombstone is not what the delete covered: its row is left alone, counted ``newer`` and never
marked for erasure.

Run it once every service that deletes conversations commits both together. Then repeat the dry run:
``to_hide`` and ``too_large`` must both be 0 before a reader drops its lookup. A row counted ``too_large``
has no room for the flag; repeating its delete hides it.

    python scripts/hide_deleted_conversations.py                                  # count only (default)
    python scripts/hide_deleted_conversations.py --checkpoint /tmp/hide.json      # count, resumable
    python scripts/hide_deleted_conversations.py --apply --checkpoint /tmp/a.json # hide, resumable

A run that stops continues from its checkpoint when the same command is repeated. The checkpoint holds a
document path, so keep it private; a finished run removes it. Without one, a repeat starts over, which is safe.
"""

import argparse
import json
import os
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from google.cloud import firestore

from database._client import get_firestore_client, is_document_size_limit_error, run_transactional
from database.conversation_epoch import EpochWriter, bump_conversation_epoch
from database.conversation_tombstones import COLLECTION, hide_row

PAGE = 300


def _newer(row, mark):
    created, deleted = row.get('created_at'), (mark.to_dict() or {}).get('deleted_at')
    return isinstance(created, datetime) and isinstance(deleted, datetime) and created > deleted


def _hide(client, tombstone_ref, conversation_ref):
    """Re-read both documents and hide the row in one transaction; the scan's reads are only a hint."""

    @firestore.transactional
    def body(transaction):
        tombstone = tombstone_ref.get(transaction=transaction)
        if not tombstone.exists:
            return 'changed'
        snapshot = conversation_ref.get(field_paths=['deleted', 'status', 'created_at'], transaction=transaction)
        row = snapshot.to_dict() or {}
        if not snapshot.exists or row.get('deleted'):
            return 'changed'
        if _newer(row, tombstone):
            return 'newer'
        hide_row(transaction, conversation_ref, row)
        transaction.update(tombstone_ref, {'erase_owed': True})
        return 'hidden'

    owner = conversation_ref.parent.parent.id
    with bump_conversation_epoch(owner, conversation_ref.id, writer=EpochWriter.USER_DELETE):
        try:
            return run_transactional(client, body)
        except Exception as error:  # noqa: BLE001 - one row must not stop the scan; a repeat retries it
            return 'too_large' if is_document_size_limit_error(error) else 'failed'


def scan(client, *, apply, after=None, limit=0, interval=0.0):
    """Yield ``(cursor, counts)`` after each page. ``cursor`` is None once every tombstone has been read."""
    query = client.collection_group(COLLECTION).select(['deleted_at']).order_by('__name__')
    read = 0
    while True:
        take = min(PAGE, limit - read) if limit else PAGE
        page_query = query.limit(take)
        if after:
            page_query = page_query.start_after({'__name__': client.document(after)})
        page = list(page_query.stream())
        read += len(page)
        counts = Counter(tombstones=len(page))
        rows = {}
        for tombstone in page:
            owner = tombstone.reference.parent.parent
            if owner is not None:
                rows[owner.collection('conversations').document(tombstone.id).path] = tombstone
        found = (
            client.get_all([client.document(path) for path in rows], field_paths=['deleted', 'created_at'])
            if rows
            else []
        )
        for snapshot in found:
            if not snapshot.exists:
                counts['gone'] += 1
            elif (snapshot.to_dict() or {}).get('deleted'):
                counts['already_hidden'] += 1
            elif _newer(snapshot.to_dict() or {}, rows[snapshot.reference.path]):
                counts['newer'] += 1
            elif not apply:
                counts['to_hide'] += 1
            else:
                counts[_hide(client, rows[snapshot.reference.path].reference, snapshot.reference)] += 1
                time.sleep(interval)
        after = page[-1].reference.path if page else after
        done = len(page) < take
        yield (None if done else after), counts
        if done or (limit and read >= limit):
            return


def _scope(client, apply):
    """What a checkpoint belongs to: a dry run's position must never let ``--apply`` skip rows."""
    return {
        'mode': 'apply' if apply else 'dry-run',
        'project': client.project,
        'database': getattr(client, '_database', None) or '(default)',
    }


def _save(path, state):
    partial = f'{path}.partial'
    with os.fdopen(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w') as file:
        json.dump(state, file)
    os.replace(partial, path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--apply', action='store_true', help='hide the rows; the default only counts them')
    parser.add_argument('--checkpoint', help='private file that keeps the position and totals between runs')
    parser.add_argument('--limit', type=int, default=0, help='stop after this many tombstones')
    parser.add_argument('--max-per-minute', type=int, default=600, help='ceiling for rows hidden per minute')
    args = parser.parse_args(argv)

    client = get_firestore_client()
    scope = _scope(client, args.apply)
    after, totals = None, Counter()
    if args.checkpoint and os.path.exists(args.checkpoint):
        state = json.loads(Path(args.checkpoint).read_text())
        if state['scope'] != scope:
            print('refusing: the checkpoint belongs to another mode or database', file=sys.stderr)
            return 2
        after, totals = state['after'], Counter(state['totals'])

    interval = 60.0 / max(1, args.max_per_minute)
    for after, counts in scan(client, apply=args.apply, after=after, limit=args.limit, interval=interval):
        totals.update(counts)
        if args.checkpoint and after:
            _save(args.checkpoint, {'scope': scope, 'after': after, 'totals': totals})
    if args.checkpoint and after is None:
        Path(args.checkpoint).unlink(missing_ok=True)

    print(json.dumps({**scope, 'complete': after is None, **dict(sorted(totals.items()))}))
    return 1 if totals['failed'] or totals['too_large'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
