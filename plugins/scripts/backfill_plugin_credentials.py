#!/usr/bin/env python3
"""Copy every plugins-service user credential from Redis into Firestore (SCA-8460).

Dry run by default: it SCANs the six legacy key families and prints counts
only (never key values or uids). `--apply` runs `db.migrate_user_credentials`
per user, the same transaction the service runs lazily, so it is safe to run
while the service serves traffic and safe to re-run. Redis keys are never
deleted.

Run it with the plugins service's Redis env (REDIS_DB_HOST, REDIS_DB_PORT,
REDIS_DB_USERNAME, REDIS_DB_PASSWORD) and Google credentials for the Firestore
project. Running against production reads prod Redis key names and writes
prod Firestore: it needs its own approval on SCA-8460.

    python3 plugins/scripts/backfill_plugin_credentials.py            # counts
    python3 plugins/scripts/backfill_plugin_credentials.py --apply    # migrate
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import db  # noqa: E402


def scan_uids(client, scan_count: int) -> tuple[dict[str, int], set[str]]:
    per_family: dict[str, int] = {}
    uids: set[str] = set()
    for prefix in db.LEGACY_KEY_PREFIXES:
        found = 0
        for key in client.scan_iter(match=f'{prefix}:*', count=scan_count):
            key = key.decode('utf-8') if isinstance(key, bytes) else key
            uid = key[len(prefix) + 1 :]
            if uid:
                uids.add(uid)
                found += 1
        per_family[prefix] = found
    return per_family, uids


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--apply', action='store_true', help='write Firestore (default: dry-run counts only)')
    parser.add_argument('--limit', type=int, default=0, help='migrate at most this many users (0 = all)')
    parser.add_argument('--scan-count', type=int, default=1000, help='SCAN COUNT hint')
    args = parser.parse_args(argv)

    per_family, uids = scan_uids(db.r, args.scan_count)
    for prefix, found in per_family.items():
        print(f'keys {prefix}: {found}')
    print(f'users: {len(uids)}')
    if not args.apply:
        print('dry run: no Firestore writes')
        return 0

    migrated = already = failed = 0
    for index, uid in enumerate(sorted(uids)):
        if args.limit and index >= args.limit:
            break
        try:
            if db.migrate_user_credentials(uid):
                migrated += 1
            else:
                already += 1
        except Exception as e:  # noqa: BLE001 - report and continue; re-running is idempotent.
            failed += 1
            print(f'failed: {type(e).__name__}')
        if (index + 1) % 100 == 0:
            print(f'progress: {index + 1} migrated={migrated} already={already} failed={failed}', flush=True)
    print(f'done: migrated={migrated} already={already} failed={failed}')
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
