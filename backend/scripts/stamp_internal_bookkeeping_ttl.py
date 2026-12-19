#!/usr/bin/env python3
"""Bounded internal-only bookkeeping TTL back-stamping for Firestore.

Owns cursor-resumable TTL back-stamping strictly for approved internal
bookkeeping collections (`batch_pipeline_prod_artifacts`,
`batch_pipeline_dev_artifacts`, and `llm_gateway_attempts`).

Data-safety invariant:
- NEVER touches any user conversation, memory, transcript, audio, photo,
  message, action item, recording session, or user profile collection.
- `batch_pipeline_*_artifacts`: stamps `expires_at` ONLY on already-cleaned
  terminal receipts (no `uri`, no `cleanup_after`, not `erasure_requested`,
  no `cleanup_hold`, no `cleanup_error`, and no existing `expires_at`).
- `llm_gateway_attempts`: stamps `ledger_expires_at` (never `expires_at`),
  explicitly skips `notes_v2_*` claim documents, and skips rows already
  carrying `ledger_expires_at`.
- Dry-run by default; `--apply` requires explicit confirmation.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import time
from typing import Any, Mapping

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

CONFIRMATION = 'STAMP_INTERNAL_BOOKKEEPING_TTL'
NOTES_CLAIM_PREFIX = 'notes_v2_'


@dataclass(frozen=True)
class BookkeepingTTLTarget:
    collection: str
    ttl_field: str
    retention_days: int
    kind: str  # 'artifacts' | 'llm_gateway_attempts'


# Hardcoded allowlist of internal-only bookkeeping collections approved by David (2026-12-19).
INTERNAL_BOOKKEEPING_TARGETS: dict[str, BookkeepingTTLTarget] = {
    'batch_pipeline_prod_artifacts': BookkeepingTTLTarget(
        collection='batch_pipeline_prod_artifacts',
        ttl_field='expires_at',
        retention_days=45,
        kind='artifacts',
    ),
    'batch_pipeline_dev_artifacts': BookkeepingTTLTarget(
        collection='batch_pipeline_dev_artifacts',
        ttl_field='expires_at',
        retention_days=45,
        kind='artifacts',
    ),
    'llm_gateway_attempts': BookkeepingTTLTarget(
        collection='llm_gateway_attempts',
        ttl_field='ledger_expires_at',
        retention_days=30,
        kind='llm_gateway_attempts',
    ),
}

# Explicit denylist asserted in unit tests and before any collection lookup.
FORBIDDEN_USER_COLLECTIONS: frozenset[str] = frozenset(
    {
        'users',
        'conversations',
        'memories',
        'memory_items',
        'transcript_segments',
        'transcript_parts',
        'audio_files',
        'photos',
        'action_items',
        'messages',
        'recording_sessions',
        'screen_activity',
        'llm_gateway_user_days',
        'llm_gateway_idempotency_claims',
        'llm_gateway_idempotency_results',
    }
)


def resolve_target(collection: str) -> BookkeepingTTLTarget:
    """Resolve and validate an internal-only bookkeeping TTL target."""
    normalized = (collection or '').strip()
    if not normalized or '/' in normalized:
        raise ValueError(f'invalid collection name: {collection!r}')
    if normalized in FORBIDDEN_USER_COLLECTIONS:
        raise ValueError(f'refusing user-data or protected collection: {normalized!r}')
    target = INTERNAL_BOOKKEEPING_TARGETS.get(normalized)
    if target is None:
        allowed = ', '.join(sorted(INTERNAL_BOOKKEEPING_TARGETS))
        raise ValueError(f'collection {normalized!r} is not in internal bookkeeping allowlist ({allowed})')
    return target


def is_eligible_for_ttl_stamp(
    target: BookkeepingTTLTarget,
    doc_id: str,
    data: Mapping[str, Any],
) -> tuple[bool, str]:
    """Return (eligible, reason) for stamping a single bookkeeping document."""
    if not isinstance(data, Mapping):
        return False, 'non_mapping'
    if data.get(target.ttl_field) is not None:
        return False, 'already_stamped'

    if target.kind == 'llm_gateway_attempts':
        if doc_id.startswith(NOTES_CLAIM_PREFIX):
            return False, 'notes_v2_claim'
        # Never touch claim documents even if their ID does not carry the standard prefix.
        if 'claim_token' in data or ('expires_at' in data and 'attempt_id' not in data):
            return False, 'claim_document'
        return True, 'eligible'

    if target.kind == 'artifacts':
        # Only terminal, already-cleaned receipts may be stamped for TTL expiry.
        if data.get('erasure_requested'):
            return False, 'erasure_requested'
        if data.get('uri'):
            return False, 'active_object_uri'
        if data.get('cleanup_after') is not None:
            return False, 'cleanup_pending'
        if data.get('cleanup_hold'):
            return False, 'cleanup_held'
        if data.get('cleanup_error'):
            return False, 'cleanup_error'
        return True, 'eligible'

    raise ValueError(f'unsupported target kind: {target.kind!r}')


def compute_expiry(target: BookkeepingTTLTarget, now: datetime) -> datetime:
    utc_now = now.astimezone(timezone.utc) if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    return utc_now + timedelta(days=target.retention_days)


def stamp_collection(
    db: Any,
    collection: str,
    *,
    apply: bool = False,
    confirmation: str = '',
    max_docs: int = 1000,
    page_size: int = 200,
    rows_per_second: int = 50,
    start_after_id: str | None = None,
    now: datetime | None = None,
    sleep: Any = time.sleep,
) -> dict[str, Any]:
    """Scan up to max_docs in an allowlisted internal collection and stamp eligible rows."""
    target = resolve_target(collection)
    if apply and confirmation != CONFIRMATION:
        raise ValueError(f'--apply requires --confirmation {CONFIRMATION}')
    if max_docs < 1:
        raise ValueError('max_docs must be >= 1')
    if page_size < 1 or page_size > 500:
        raise ValueError('page_size must be in [1, 500]')
    if rows_per_second < 1:
        raise ValueError('rows_per_second must be >= 1')

    clock_now = now or datetime.now(timezone.utc)
    expiry = compute_expiry(target, clock_now)
    col_ref = db.collection(target.collection)

    scanned = 0
    eligible = 0
    stamped = 0
    skipped: dict[str, int] = {}
    last_id = start_after_id

    while scanned < max_docs:
        limit = min(page_size, max_docs - scanned)
        query = col_ref.order_by('__name__')
        if last_id:
            query = query.start_after({'__name__': col_ref.document(last_id)})
        docs = list(query.limit(limit).stream())
        if not docs:
            break
        started = time.monotonic()
        for idx, snap in enumerate(docs, 1):
            scanned += 1
            last_id = snap.id
            data = snap.to_dict() or {}
            ok, reason = is_eligible_for_ttl_stamp(target, snap.id, data)
            if not ok:
                skipped[reason] = skipped.get(reason, 0) + 1
                continue
            eligible += 1
            if apply:
                snap.reference.update({target.ttl_field: expiry})
                stamped += 1
            if rows_per_second and idx % rows_per_second == 0:
                elapsed = time.monotonic() - started
                if elapsed < idx / rows_per_second:
                    sleep((idx / rows_per_second) - elapsed)
        if len(docs) < limit:
            break

    return {
        'collection': target.collection,
        'ttl_field': target.ttl_field,
        'retention_days': target.retention_days,
        'mode': 'apply' if apply else 'dry_run',
        'expiry': expiry.isoformat(),
        'scanned': scanned,
        'eligible': eligible,
        'stamped': stamped,
        'skipped': skipped,
        'last_id': last_id,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--collection', required=True, choices=sorted(INTERNAL_BOOKKEEPING_TARGETS))
    parser.add_argument('--project', default='based-hardware')
    parser.add_argument('--database', default='omi-uc1')
    parser.add_argument('--max-docs', type=int, default=1000)
    parser.add_argument('--page-size', type=int, default=200)
    parser.add_argument('--rows-per-second', type=int, default=50)
    parser.add_argument('--start-after-id', default=None)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--confirmation', default='')
    args = parser.parse_args(argv)

    resolve_target(args.collection)
    if args.apply and args.confirmation != CONFIRMATION:
        parser.error(f'--apply requires --confirmation {CONFIRMATION}')

    from google.cloud import firestore

    db = firestore.Client(project=args.project, database=args.database)
    report = stamp_collection(
        db,
        args.collection,
        apply=args.apply,
        confirmation=args.confirmation,
        max_docs=args.max_docs,
        page_size=args.page_size,
        rows_per_second=args.rows_per_second,
        start_after_id=args.start_after_id,
    )
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
