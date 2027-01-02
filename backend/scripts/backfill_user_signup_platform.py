"""One-time backfill for `signup_platform` / `platforms_used` on users.

Triage signals used (any match adds to `platforms_used`; earliest-seen wins
for `signup_platform`):

  1. `users/{uid}/fcm_tokens/{device_key}` — doc id prefix encodes platform
     (`ios_…`, `android_…`, `macos_…`, `web_…`) and carries a `created_at`
     timestamp on the doc.

  2. `users/{uid}/conversations.source` — ConversationSource enum. Values
     map to coarse platforms:
        desktop                     → desktop
        omi, friend, openglass,
        apple_watch, phone,
        phone_call                  → mobile
        fieldy, bee, plaud, frame,
        friend_com                  → mobile (paired devices go via mobile)
        screenpipe, workflow,
        sdcard, external_integration → skipped (programmatic / not user-platform)
     Timestamp is the conversation's `created_at`.

After this runs, live traffic takes over via the `get_current_user_uid`
dependency that calls `record_user_platform` on every authenticated request.

Users with zero usable signals are skipped — they'll get populated the next
time they hit the backend with `X-App-Platform` set. So are users whose signals
carry no timestamp.

Dry-run is the default. ``--checkpoint`` records the last uid of an apply run after
each page and resumes after it.

Usage:
    python scripts/backfill_user_signup_platform.py --limit 50                 # dry run
    python scripts/backfill_user_signup_platform.py --apply --checkpoint <PATH>
    python scripts/backfill_user_signup_platform.py --apply --force --confirm-force
"""

import argparse
from pathlib import Path
import sys
import time
from typing import Any, cast

import firebase_admin
from firebase_admin import firestore

_BACKEND_ROOT = str(Path(__file__).resolve().parents[1])
if _BACKEND_ROOT not in sys.path:
    sys.path.insert(0, _BACKEND_ROOT)
from database.operator_firestore import migration_firestore_client

# firebase_admin ships partial/py.typed stubs that surface as partially-unknown
# member types; the SDK boundary is treated as Any (mirrors database/_client.py).
fa: Any = cast(Any, firebase_admin)
fs: Any = cast(Any, firestore)

_PLATFORM_FROM_TOKEN_PREFIX = {
    'macos': ('desktop', 'macos'),
    'ios': ('mobile', 'ios'),
    'android': ('mobile', 'android'),
    'web': ('web', 'web'),
}

_PLATFORM_FROM_CONVERSATION_SOURCE = {
    'desktop': ('desktop', 'desktop'),
    'omi': ('mobile', 'mobile'),
    'friend': ('mobile', 'mobile'),
    'openglass': ('mobile', 'mobile'),
    'apple_watch': ('mobile', 'mobile'),
    'rayban_meta': ('mobile', 'mobile'),
    'phone': ('mobile', 'mobile'),
    'phone_call': ('mobile', 'mobile'),
    'fieldy': ('mobile', 'mobile'),
    'bee': ('mobile', 'mobile'),
    'plaud': ('mobile', 'mobile'),
    'frame': ('mobile', 'mobile'),
    'friend_com': ('mobile', 'mobile'),
}

# (timestamp, coarse_platform, os) — earliest signal seen wins signup_platform.
_Earliest = tuple[Any, str, str]


def classify_token(doc_id: str) -> tuple[str, str] | None:
    prefix = doc_id.split('_', 1)[0].lower() if doc_id else ''
    return _PLATFORM_FROM_TOKEN_PREFIX.get(prefix)


def classify_source(source: str) -> tuple[str, str] | None:
    if not source:
        return None
    return _PLATFORM_FROM_CONVERSATION_SOURCE.get(str(source).lower())


def consider(
    candidate: tuple[str, str],
    timestamp: Any,
    earliest: _Earliest | None,
) -> _Earliest | None:
    """Merge a (coarse, os, ts) signal into a (ts, coarse, os) earliest tuple."""
    coarse, os_value = candidate
    if earliest is None:
        return (timestamp, coarse, os_value)
    cur_ts = earliest[0]
    if timestamp is not None and cur_ts is not None and timestamp < cur_ts:
        return (timestamp, coarse, os_value)
    if cur_ts is None and timestamp is not None:
        return (timestamp, coarse, os_value)
    return earliest


def main() -> None:
    # This standalone Admin SDK producer does not import database._client.
    # Metadata merges can recreate a missing user: install the same atomic
    # existence/authorization fence before constructing its client.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from database.batch_privacy_write_fence import install_write_fence

    install_write_fence()
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true', help='Write to Firestore. Default is a dry run.')
    mode.add_argument('--dry-run', action='store_true', help='Only print what would change (default)')
    parser.add_argument('--limit', type=int, default=0, help='Max users to process (0 = all)')
    parser.add_argument('--force', action='store_true', help='Overwrite existing signup_platform even if set')
    parser.add_argument('--confirm-force', action='store_true', help='Required with --force')
    parser.add_argument('--checkpoint', type=Path, help='File holding the last finished uid of an apply run')
    parser.add_argument('--page-sleep', type=float, default=0.1, help='Seconds between pages when applying')
    parser.add_argument(
        '--scan-conversations',
        action='store_true',
        default=True,
        help='Also scan users/{uid}/conversations.source (default on)',
    )
    parser.add_argument(
        '--no-scan-conversations',
        action='store_false',
        dest='scan_conversations',
    )
    args = parser.parse_args()
    if args.force and not args.confirm_force:
        parser.error('--force requires --confirm-force')

    app = fa.get_app() if fa._apps else fa.initialize_app()
    db: Any = migration_firestore_client(app)

    # The users collection has 100K+ docs; a single `stream()` blows through
    # the gRPC deadline. Paginate via `order_by(__name__).limit().start_after`
    # so each RPC is bounded.
    page_size = 500
    scanned = 0
    updated = 0
    skipped_no_signal = 0
    skipped_already_set = 0
    skipped_no_timestamp = 0
    last_doc: Any = None
    checkpoint: Path | None = args.checkpoint if args.apply else None
    if checkpoint and checkpoint.exists():
        last_doc = {'__name__': checkpoint.read_text().strip()}
    finished_uid: str | None = None
    failed = False

    while True:
        if args.limit and scanned >= args.limit:
            break
        query = db.collection('users').order_by('__name__').limit(page_size)
        if last_doc is not None:
            query = query.start_after(last_doc)
        batch: list[Any] = list(query.stream())
        if not batch:
            break

        for user_snapshot in batch:
            if args.limit and scanned >= args.limit:
                break
            scanned += 1

            uid = str(user_snapshot.id)
            existing = cast(dict[str, Any], user_snapshot.to_dict() or {})

            if existing.get('signup_platform') and not args.force:
                skipped_already_set += 1
                finished_uid = finished_uid if failed else uid
                continue

            earliest: _Earliest | None = None
            platforms_used: set[str] = set()
            user_scan_failed = False

            try:
                for token in user_snapshot.reference.collection('fcm_tokens').stream():
                    klass = classify_token(str(token.id))
                    if not klass:
                        continue
                    platforms_used.add(klass[0])
                    created = cast(dict[str, Any], token.to_dict() or {}).get('created_at')
                    earliest = consider(klass, created, earliest)
            except Exception as e:  # noqa: BLE001 — one user's subcollection shouldn't abort the run
                user_scan_failed = True
                print(f'WARN fcm_tokens scan failed for {uid}: {e}')

            if args.scan_conversations:
                try:
                    # Cap the per-user scan to keep runtime bounded; 50
                    # earliest conversations is enough to find a platform
                    # signal.
                    convs = (
                        user_snapshot.reference.collection('conversations').order_by('created_at').limit(50).stream()
                    )
                    for conv in convs:
                        data = cast(dict[str, Any], conv.to_dict() or {})
                        klass = classify_source(str(data.get('source') or ''))
                        if not klass:
                            continue
                        platforms_used.add(klass[0])
                        created = data.get('created_at')
                        earliest = consider(klass, created, earliest)
                except Exception as e:  # noqa: BLE001
                    user_scan_failed = True
                    print(f'WARN conversations scan failed for {uid}: {e}')

            # A partial scan could pick the wrong platform: write nothing, and
            # never checkpoint past a failed user, so a rerun retries it.
            if user_scan_failed:
                failed = True
                continue
            if not earliest:
                skipped_no_signal += 1
                finished_uid = finished_uid if failed else uid
                continue

            signup_at, coarse, os_value = earliest
            if signup_at is None:
                skipped_no_timestamp += 1
                finished_uid = finished_uid if failed else uid
                continue
            update: dict[str, Any] = {
                'signup_platform': coarse,
                'signup_os': os_value,
                'signup_platform_at': signup_at,
                'platforms_used': fs.ArrayUnion(sorted(platforms_used)),
            }

            if not args.apply:
                print(f'DRY {uid}: signup={coarse}/{os_value} used={sorted(platforms_used)}')
            else:
                try:
                    user_snapshot.reference.set(update, merge=True)
                except Exception as e:  # noqa: BLE001
                    failed = True
                    print(f'WARN write failed for {uid}: {e}')
                    continue
            updated += 1
            finished_uid = finished_uid if failed else uid

            if scanned % 1000 == 0:
                print(
                    f'scanned={scanned} updated={updated} '
                    f'no_signal={skipped_no_signal} already_set={skipped_already_set}',
                    flush=True,
                )

        last_doc = batch[-1]
        if checkpoint and finished_uid:
            checkpoint.write_text(finished_uid)
        if len(batch) < page_size:
            break
        if args.apply:
            time.sleep(args.page_sleep)

    print(
        f'Done. scanned={scanned} updated={updated} '
        f'skipped_no_signal={skipped_no_signal} skipped_already_set={skipped_already_set} '
        f'skipped_no_timestamp={skipped_no_timestamp}'
    )


if __name__ == '__main__':
    main()
