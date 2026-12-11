#!/usr/bin/env python3
"""Backfill and verify the plugins-service credential store (Redis <-> Firestore, SCA-8460).

Modes (all print counts only, never uids or values; Redis keys are never deleted):

    (default)        dry run: SCAN the six legacy Redis key families and count users
    --apply          reconcile every Redis user into Firestore (db.sync_user_credentials,
                     the same transaction + Lua mirror the service runs; idempotent)
    --check-mirror   read every Firestore doc and count users whose Redis mirror is
                     stale or holds a Redis-only change; exits 1 unless all are ok
    --repair-mirror  reconcile every user --check-mirror flags, then re-check

Rollback to Redis-only, in order:
  1. deploy PLUGIN_CREDENTIAL_STORE=fence (reads as dual, credential writes refused)
     and wait until no dual revision has traffic or requests in flight;
  2. --repair-mirror until it ends stale=0 diverged=0, then --check-mirror exits 0;
  3. only then deploy PLUGIN_CREDENTIAL_STORE=redis.
The fence keeps every dual write (whose mirror could fail) out of the window
between the clean check and Redis-only serving.

Writing modes (--apply, --repair-mirror) require --project naming the Firestore
project the Redis env belongs to; the resolved project, database and Redis host
are printed first and a mismatch exits 2 before any write.

Run it with the plugins service's Redis env (REDIS_DB_HOST, REDIS_DB_PORT,
REDIS_DB_USERNAME, REDIS_DB_PASSWORD) and Google credentials for the Firestore
project (FIRESTORE_DATABASE_ID defaults to omi-uc1 in based-hardware). Against
production it reads prod Redis and Firestore and writes both: it needs its own
approval on SCA-8460.
"""

import argparse
import os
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


def _firestore():
    client = db._get_firestore()
    if client is None:
        raise SystemExit('Firestore is not configured (no Google credentials)')
    return client


def _describe(client) -> tuple[str, str]:
    project = getattr(client, 'project', None) or '?'
    database = getattr(client, '_database', None) or getattr(client, 'database', None) or '?'
    print(f'target: firestore project={project} database={database} redis_host={os.getenv("REDIS_DB_HOST") or "?"}')
    return project, database


def _require_project(client, expected: str | None) -> None:
    project, _ = _describe(client)
    if not expected:
        raise SystemExit(2)  # argparse already explained; defensive
    if project != expected:
        print(f'refusing to write: resolved project {project} != --project {expected}')
        raise SystemExit(2)


def check_mirror(client) -> dict[str, list[str]]:
    flagged: dict[str, list[str]] = {'ok': [], 'stale': [], 'diverged': []}
    for snapshot in client.collection(db.CREDENTIAL_COLLECTION).stream():
        flagged[db.mirror_status(snapshot.id, snapshot.to_dict() or {})].append(snapshot.id)
    return flagged


def _report_mirror(flagged) -> bool:
    print(' '.join(f'{status}={len(uids)}' for status, uids in flagged.items()))
    return not flagged['stale'] and not flagged['diverged']


def _sync_all(uids, limit: int) -> int:
    synced = failed = 0
    for index, uid in enumerate(sorted(uids)):
        if limit and index >= limit:
            break
        try:
            db.sync_user_credentials(uid)
            synced += 1
        except Exception as e:  # noqa: BLE001 - report and continue; re-running is idempotent.
            failed += 1
            print(f'failed: {type(e).__name__}')
        if (index + 1) % 100 == 0:
            print(f'progress: {index + 1} synced={synced} failed={failed}', flush=True)
    print(f'done: synced={synced} failed={failed}')
    return failed


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--apply', action='store_true', help='reconcile every Redis user into Firestore')
    modes.add_argument('--check-mirror', action='store_true', help='count stale or diverged Redis mirrors')
    modes.add_argument('--repair-mirror', action='store_true', help='reconcile flagged users, then re-check')
    parser.add_argument('--limit', type=int, default=0, help='process at most this many users (0 = all)')
    parser.add_argument('--scan-count', type=int, default=1000, help='SCAN COUNT hint')
    parser.add_argument('--project', help='required for --apply/--repair-mirror: the expected Firestore project')
    args = parser.parse_args(argv)
    if (args.apply or args.repair_mirror) and not args.project:
        parser.error('--apply and --repair-mirror require --project')

    if args.check_mirror:
        client = _firestore()
        _describe(client)
        return 0 if _report_mirror(check_mirror(client)) else 1
    if args.repair_mirror:
        client = _firestore()
        _require_project(client, args.project)
        flagged = check_mirror(client)
        _report_mirror(flagged)
        failed = _sync_all(flagged['stale'] + flagged['diverged'], args.limit)
        clean = _report_mirror(check_mirror(client))
        return 0 if clean and not failed else 1

    per_family, uids = scan_uids(db.r, args.scan_count)
    for prefix, found in per_family.items():
        print(f'keys {prefix}: {found}')
    print(f'users: {len(uids)}')
    if not args.apply:
        print('dry run: no writes')
        return 0
    _require_project(_firestore(), args.project)
    return 1 if _sync_all(uids, args.limit) else 0


if __name__ == '__main__':
    raise SystemExit(main())
