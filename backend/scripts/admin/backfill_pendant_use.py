"""Release-only pendant use sweep. Run from backend with python -m scripts.admin.backfill_pendant_use."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import json
import os
from pathlib import Path
import time

from google.cloud.firestore_v1 import DELETE_FIELD
from google.cloud.firestore_v1.base_query import FieldFilter

from database import _client
from database.cloud_admission_grace import PENDANT_USE_BY, pendant_use_by
from utils.cloud_admission import FIRST_PAIRING_WINDOW_SECONDS


def process(client, user, now, *, apply, undo):
    data = user.to_dict()
    if undo:
        if PENDANT_USE_BY not in data:
            return 'absent'
        value = DELETE_FIELD
    else:
        if PENDANT_USE_BY in data:
            return 'already_set'
        if data.get('subscription', {}).get('plan') not in ('basic', 'free'):
            return 'skipped'
        # Prefer evidence that already proves expiry. A recent witness becomes
        # sufficient on its own seven days later, even without another sweep.
        value = pendant_use_by(user.id, now - FIRST_PAIRING_WINDOW_SECONDS, firestore_client=client)
        if value is None:
            value = pendant_use_by(user.id, now, firestore_client=client)
        if value is None:
            return 'no_evidence'
    if not apply:
        return 'would_delete' if undo else 'would_set'
    user.reference.update({PENDANT_USE_BY: value}, option=client.write_option(last_update_time=user.update_time))
    return 'deleted' if undo else 'written'


def sweep(client, checkpoint, limit, *, apply=False, undo=False):
    users = client.collection('users')
    # Undo includes accounts that upgraded after the fill.
    query = users if undo else users.where(filter=FieldFilter('subscription.plan', 'in', ['basic', 'free']))
    query = query.order_by('__name__').select([PENDANT_USE_BY] if undo else [PENDANT_USE_BY, 'subscription.plan'])
    state = dict(apply=apply, undo=undo, project=client.project)
    cursor = None
    if checkpoint.exists():
        saved = json.loads(checkpoint.read_text())
        cursor = saved.pop('cursor')
        if saved != state:
            raise ValueError('Use a separate checkpoint per operation')
        if cursor is None:
            return Counter(complete=1)
    counts = Counter(scanned=0, errors=0, complete=0)
    now = time.time()
    while counts['scanned'] < limit:
        size = min(100, limit - counts['scanned'])
        page = query.start_after({'__name__': users.document(cursor)}) if cursor else query
        rows = page.limit(size).get()
        counts['scanned'] += len(rows)
        handle = partial(process, client, now=now, apply=apply, undo=undo)
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(handle, user) for user in rows]
            for future in futures:
                if future.exception() is not None:
                    counts['errors'] += 1
                else:
                    counts[future.result()] += 1
        if counts['errors']:
            # Retry this page. Successful writes are skipped on the next pass.
            return counts
        cursor = rows[-1].id if len(rows) == size else None
        tmp = checkpoint.with_name(checkpoint.name + '.tmp')
        tmp.write_text(json.dumps(dict(state, cursor=cursor)))
        tmp.replace(checkpoint)
        if cursor is None:
            counts['complete'] = 1
            break
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--checkpoint', type=Path, required=True)
    parser.add_argument('--limit', type=int, default=1000)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--undo', action='store_true')
    args = parser.parse_args()
    if not 1 <= args.limit <= 100000:
        parser.error('limit must be 1..100000')
    os.umask(0o077)
    try:
        counts = sweep(_client.get_firestore_client(), **vars(args))
    except Exception:
        counts = Counter(errors=1, complete=0)
    print(json.dumps(counts, sort_keys=True))
    return int(counts['errors'] > 0)


if __name__ == '__main__':
    raise SystemExit(main())
