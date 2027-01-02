"""One-time migration: rewrite ISO-string conversation timestamps back to Firestore Timestamps.

Between the deploy of PR #7101 (2026-05-26) and the fix in #7580, `process_conversation.py`
wrote `created_at` / `started_at` / `finished_at` as ISO-8601 strings (via
`Conversation.as_dict_cleaned_dates()`) instead of native Firestore Timestamps.
A field that holds both strings and timestamps sorts strings above timestamps and
is excluded from timestamp range queries, so affected conversations vanish from the
default `created_at DESC` list and from date-range filters.

This walks each user's conversations and converts any string-typed timestamp field
back to a native datetime. Conversations written before the regression (and via merge)
are already Timestamps and are left untouched.

Every conversation of every user is scanned: a native ``created_at`` on a newer row
says nothing about ``started_at`` / ``finished_at`` on older ones.

Dry-run is the default. ``--apply`` writes and needs ``--confirm-project`` naming the
Firestore project. ``--checkpoint`` records the last completed uid of an apply run and
resumes after it.

Usage (run as a module from backend/):
    python -m scripts.migrate_conversation_timestamps --uid <UID>             # one user, no writes
    python -m scripts.migrate_conversation_timestamps                         # all users, no writes
    python -m scripts.migrate_conversation_timestamps --apply --confirm-project <ID> --uid <UID>
    python -m scripts.migrate_conversation_timestamps --apply --confirm-project <ID> --checkpoint <PATH>
    python -m scripts.migrate_conversation_timestamps --workers 20            # tune parallelism
"""

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from google.cloud import firestore
from google.cloud.firestore_v1 import LastUpdateOption

from database._client import db, get_users_uid

TIMESTAMP_FIELDS = ('created_at', 'started_at', 'finished_at')
CHUNK_SIZE = 100


def parse_iso(value: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00'))
    except (ValueError, AttributeError):
        return None


def build_updates(data: Dict[str, Any]) -> Dict[str, datetime]:
    updates: Dict[str, datetime] = {}
    for field in TIMESTAMP_FIELDS:
        value = data.get(field)
        if isinstance(value, str):
            parsed = parse_iso(value)
            if parsed is not None:
                updates[field] = parsed
    return updates


def process_user(uid: str, apply: bool) -> Dict[str, Any]:
    """Fix string-typed timestamps for one user's conversations."""
    fixed = 0
    try:
        convs = (
            db.collection('users')
            .document(uid)
            .collection('conversations')
            .order_by('created_at', direction=firestore.Query.DESCENDING)
            .stream()
        )
        for conv in convs:
            data: Dict[str, Any] = conv.to_dict() or {}
            updates = build_updates(data)
            if not updates:
                continue
            if not apply:
                print(f'DRY {uid}/{conv.id}: {sorted(updates.keys())}')
            elif conv.update_time:
                conv.reference.update(updates, option=LastUpdateOption(conv.update_time))
            else:
                conv.reference.update(updates)
            fixed += 1
        return {'uid': uid, 'fixed': fixed, 'status': 'ok'}
    except Exception as e:  # noqa: BLE001 — one user shouldn't abort the run
        return {'uid': uid, 'fixed': fixed, 'status': f'error: {e}'}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='Rewrite ISO-string conversation timestamps to Firestore Timestamps')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true', help='Write updates. Default is a dry run.')
    mode.add_argument('--dry-run', action='store_true', help='Only print what would change (default)')
    parser.add_argument('--confirm-project', help='Firestore project id; required with --apply')
    parser.add_argument('--checkpoint', type=Path, help='File holding the last completed uid of an apply run')
    parser.add_argument('--uid', help='Process a single user by uid instead of all users')
    parser.add_argument('--workers', type=int, default=10, help='Number of parallel workers (default 10)')
    parser.add_argument('--limit', type=int, default=0, help='Max users to process (0 = all)')
    args = parser.parse_args(argv)
    if args.apply and args.confirm_project != db.project:
        parser.error(f'--apply requires --confirm-project {db.project}')

    print(f'Conversation timestamp migration — {"APPLY" if args.apply else "DRY RUN"}')

    checkpoint: Optional[Path] = args.checkpoint if args.apply and not args.uid else None
    if args.uid:
        uids = [args.uid]
    else:
        uids = sorted(get_users_uid())
        if checkpoint and checkpoint.exists():
            done_uid = checkpoint.read_text().strip()
            uids = [uid for uid in uids if uid > done_uid]
        if args.limit:
            uids = uids[: args.limit]
    print(f'Processing {len(uids)} user(s) with {args.workers} workers')

    results: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        for start in range(0, len(uids), CHUNK_SIZE):
            chunk = uids[start : start + CHUNK_SIZE]
            results.extend(executor.map(process_user, chunk, [args.apply] * len(chunk)))
            if checkpoint:
                # Never checkpoint past a failed user, so a rerun retries it.
                completed = 0
                while completed < len(results) and results[completed]['status'] == 'ok':
                    completed += 1
                if completed:
                    checkpoint.write_text(results[completed - 1]['uid'])
            done = sum(r['fixed'] for r in results)
            print(f'  processed {len(results)}/{len(uids)} users, convs_fixed={done}...', flush=True)

    convs_fixed = sum(r['fixed'] for r in results)
    users_with_fixes = sum(1 for r in results if r['fixed'])
    errors: List[Dict[str, Any]] = [r for r in results if r['status'].startswith('error')]

    print('=' * 60)
    print(f'users_scanned={len(results)} users_with_fixes={users_with_fixes} convs_fixed={convs_fixed}', end='')
    print('' if args.apply else ' (dry-run, no writes)')
    print(f'errors={len(errors)}')
    for r in errors:
        print(f'  {r["uid"]}: {r["status"]}')

    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
