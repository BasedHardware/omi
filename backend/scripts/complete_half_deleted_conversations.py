#!/usr/bin/env python3
"""Count conversations the user deleted that still exist. Read-only.

A delete records its tombstone (``users/{uid}/deleted_conversations/{id}``) first. When a later step failed, the
conversation document stayed behind.

It cannot finish a delete.

    python scripts/complete_half_deleted_conversations.py --project based-hardware   # standalone count
    python scripts/complete_half_deleted_conversations.py                            # count in the backend runtime
"""

import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from google.cloud import firestore

from database.operator_firestore import operator_firestore_database

TOMBSTONES = 'deleted_conversations'
OBLIGATIONS = 'conversation_batch_purge_jobs'
DEFAULT_SINCE = '2026-10-27'
_GET_ALL_CHUNK = 300


def _aware(value):
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return None


def scan(client, since, uid_filter=None):
    """Yield (uid, conversation_id, state) for every tombstone at or after ``since``.

    ``state`` is ``live`` (document not flagged), ``erase_owed`` (flagged by
    ``hide_deleted_conversations.py``; its content still has to be erased),
    ``soft_deleted`` (kept with ``deleted: true`` for another reason), or
    ``gone``. Reads only; one unfiltered
    collection-group stream plus batched point reads of the conversations.
    """
    pending = []

    def flush():
        refs = [
            client.collection('users').document(uid).collection('conversations').document(cid)
            for uid, cid, _owed in pending
        ]
        found = {snap.reference.path: snap for snap in client.get_all(refs, field_paths=['deleted'])}
        for (uid, cid, owed), ref in zip(pending, refs):
            snapshot = found.get(ref.path)
            if snapshot is None or not snapshot.exists:
                state = 'gone'
            elif (snapshot.to_dict() or {}).get('deleted'):
                state = 'erase_owed' if owed else 'soft_deleted'
            else:
                state = 'live'
            yield uid, cid, state
        pending.clear()

    for tombstone in client.collection_group(TOMBSTONES).select(['deleted_at', 'erase_owed']).stream():
        owner = tombstone.reference.parent.parent
        if owner is None:
            continue
        uid = owner.id
        if uid_filter and uid != uid_filter:
            continue
        marker = tombstone.to_dict() or {}
        deleted_at = _aware(marker.get('deleted_at'))
        if deleted_at is None or deleted_at < since:
            continue
        pending.append((uid, tombstone.id, marker.get('erase_owed') is True))
        if len(pending) >= _GET_ALL_CHUNK:
            yield from flush()
    if pending:
        yield from flush()


def runtime_bindings(client):
    """The data planes this process is bound to, as the digest's input."""
    return {
        'firestore_project': getattr(client, 'project', None),
        'firestore_database': getattr(client, '_database', None) or '(default)',
        'data_plane_project': os.getenv('OMI_FIRESTORE_DATA_PLANE_PROJECT') or None,
        'google_cloud_project': os.getenv('GOOGLE_CLOUD_PROJECT') or None,
        'env_stage': os.getenv('OMI_ENV_STAGE') or None,
        'pinecone_index': os.getenv('PINECONE_INDEX_NAME') or None,
        'buckets': {name: value for name, value in sorted(os.environ.items()) if name.startswith('BUCKET_')},
    }


def runtime_digest(bindings):
    return hashlib.sha256(json.dumps(bindings, sort_keys=True, default=str).encode()).hexdigest()[:16]


def runtime_client():
    from database._client import get_firestore_client

    return get_firestore_client()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--project', help='standalone scan of this project')
    parser.add_argument('--since', default=DEFAULT_SINCE, help='tombstones deleted_at >= this UTC date')
    parser.add_argument('--uid', help='limit to one account')
    args = parser.parse_args(argv)

    since = datetime.fromisoformat(args.since).replace(tzinfo=timezone.utc)
    if args.project:
        database = operator_firestore_database(args.project)
        client = firestore.Client(project=args.project, database=database)
        bindings = {'firestore_project': args.project, 'firestore_database': database}
        digest = None
    else:
        client = runtime_client()
        bindings = runtime_bindings(client)
        digest = runtime_digest(bindings)

    counts = Counter()
    owners = set()
    for uid, _, state in scan(client, since, args.uid):
        counts['tombstones'] += 1
        counts[f'conversation_{state}'] += 1
        if state == 'live':
            owners.add(uid)
    counts['accounts_with_live_leftovers'] = len(owners)
    # Obligations have SHA-256 hex IDs; underscore IDs are reserved control metadata.
    counts['batch_purge_obligations_pending'] = sum(
        1 for row in client.collection(OBLIGATIONS).select([]).stream() if not row.id.startswith('_')
    )
    print(f'since={since.date().isoformat()} mode=count')
    print(f'bindings={json.dumps(bindings, sort_keys=True, default=str)}')
    print(f'runtime_digest={digest or "n/a (standalone scan)"}')
    for key in sorted(counts):
        print(f'  {key}={counts[key]}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
