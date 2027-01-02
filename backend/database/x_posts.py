"""Raw storage for X (Twitter) posts ingested by the X connector.

Unlike the legacy persona flow (which fetched tweets, distilled a few memories,
and threw the raw tweets away), the X connector keeps every post as a
first-class source item under `users/{uid}/x_posts`. Documents are keyed by the
tweet id so re-syncs are idempotent (a post is never stored twice). Memory
extraction + vector indexing run on top of this raw store, mirroring how
conversations are kept raw and then mined for memories.
"""

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, cast

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from ._client import db, get_firestore_client, run_transactional
from database.account_deletion_marker import account_deletion_blocks_user_work
from database.conversation_effect_fence import require_account_not_erasing

logger = logging.getLogger(__name__)

users_collection = 'users'
x_posts_collection = 'x_posts'
MEMORY_EXTRACTION_PENDING = 'pending'
MEMORY_EXTRACTION_COMPLETED = 'completed'

# Post "kinds" stored under the same collection, distinguished by the `kind` field.
KIND_TWEET = 'tweet'
KIND_BOOKMARK = 'bookmark'
KIND_LIKE = 'like'


def _posts_ref(uid: str) -> Any:
    return db.collection(users_collection).document(uid).collection(x_posts_collection)


def _merge_posts(uid: str, rows: List[tuple[str, Dict[str, Any]]]) -> None:
    """Merge every post in one commit, unless the account is being erased."""
    coll = _posts_ref(uid)

    @firestore.transactional
    def merge(transaction):
        require_account_not_erasing(transaction, db, uid)
        for post_id, fields in rows:
            transaction.set(coll.document(post_id), fields, merge=True)

    run_transactional(db, merge, transient=True)


def save_x_posts(uid: str, posts: List[Dict[str, Any]]) -> int:
    """Idempotently store raw X posts. Returns the number of NEW posts written.

    Each post dict must contain at least: id (tweet id, str), text, created_at,
    kind. We dedupe on the document id (the tweet id), so calling this repeatedly
    with overlapping pages only ever inserts each post once.
    """
    if not posts:
        return 0
    if account_deletion_blocks_user_work(uid):
        return 0

    coll = _posts_ref(uid)
    # Find which ids already exist so we can report an accurate delta and avoid
    # clobbering `ingested_at` on re-sync.
    ids = [str(p['id']) for p in posts if p.get('id') is not None]
    existing: set[str] = set()
    legacy: set[str] = set()
    # get_all is efficient for the modest page sizes the connector pulls (<=100).
    for snap in db.get_all([coll.document(i) for i in ids]):
        if getattr(snap, "exists", False):
            existing.add(str(snap.id))
            if 'memory_extraction_status' not in (snap.to_dict() or {}):
                legacy.add(str(snap.id))

    now = datetime.now(timezone.utc)
    rows: List[tuple[str, Dict[str, Any]]] = []
    new_count = 0
    for p in posts:
        pid = str(p.get('id')) if p.get('id') is not None else None
        if not pid:
            continue
        doc: Dict[str, Any] = dict(p)
        doc['id'] = pid
        doc['updated_at'] = now
        if pid in legacy:
            doc['memory_extraction_status'] = MEMORY_EXTRACTION_PENDING
        if doc.get('sync_source') == 'rapidapi' and pid in existing:
            # A public re-fetch must never demote an OAuth high-water mark.
            if pid in legacy:
                rows.append((pid, {'memory_extraction_status': MEMORY_EXTRACTION_PENDING}))
            continue
        if doc.get('kind') == KIND_TWEET:
            doc.setdefault('sync_source', 'oauth')
        if pid not in existing:
            doc['ingested_at'] = now
            # The raw post is the durable extraction source. It stays pending
            # until every memory write for its extraction batch succeeds.
            doc['memory_extraction_status'] = MEMORY_EXTRACTION_PENDING
            new_count += 1
        rows.append((pid, doc))
    _merge_posts(uid, rows)
    logger.info(f'save_x_posts uid={uid} received={len(posts)} new={new_count}')
    return new_count


def get_pending_memory_extraction_posts(uid: str, limit: int = 200) -> List[Dict[str, Any]]:
    """Read only the single-field pending index, bounded before materializing rows."""
    bounded_limit = max(1, min(limit, 500))
    if account_deletion_blocks_user_work(uid):
        return []
    pending: List[Dict[str, Any]] = []
    query = _posts_ref(uid).where(filter=FieldFilter('memory_extraction_status', '==', MEMORY_EXTRACTION_PENDING))
    for snapshot in query.limit(bounded_limit).stream():
        raw = snapshot.to_dict()
        if not isinstance(raw, dict) or raw.get('memory_extraction_status') != MEMORY_EXTRACTION_PENDING:
            continue
        row = cast(Dict[str, Any], raw)
        row.setdefault('id', str(snapshot.id))
        pending.append(row)

    pending.sort(key=lambda row: (str(row.get('ingested_at') or row.get('created_at') or ''), str(row.get('id') or '')))
    return pending[:bounded_limit]


def record_memory_extraction_failure(uid: str, post_ids: List[str]) -> None:
    """Count only still-pending posts. A concurrent successful extraction wins."""
    client = get_firestore_client()
    coll = client.collection(users_collection).document(uid).collection(x_posts_collection)
    refs = [coll.document(pid) for pid in set(post_ids)]
    if not refs:
        return

    @firestore.transactional
    def record(transaction):
        require_account_not_erasing(transaction, client, uid)
        snapshots = list(client.get_all(refs, transaction=transaction))
        for snapshot in snapshots:
            row = snapshot.to_dict() or {}
            if row.get('memory_extraction_status') != MEMORY_EXTRACTION_PENDING:
                continue
            attempts = int(row.get('memory_extraction_attempts', 0)) + 1
            fields: Dict[str, Any] = {'memory_extraction_attempts': attempts}
            if attempts >= 5:
                fields['memory_extraction_status'] = 'failed'
            transaction.update(snapshot.reference, fields)

    run_transactional(client, record)


def mark_memory_extraction_completed(uid: str, post_ids: List[str]) -> None:
    """Acknowledge extraction only after its canonical/legacy memory writes succeed."""
    if not post_ids:
        return
    now = datetime.now(timezone.utc)
    done = {
        'memory_extraction_status': MEMORY_EXTRACTION_COMPLETED,
        'memory_extracted_at': now,
        'updated_at': now,
    }
    _merge_posts(uid, [(str(post_id), done) for post_id in post_ids])


def get_x_posts(uid: str, limit: int = 100, kind: Optional[str] = None) -> List[Dict[str, Any]]:
    """Return stored posts, newest first. Optionally filter by kind.

    A kind filter + order_by would require a composite index, so when filtering
    by kind we use the single-field equality query (auto-indexed) and sort in
    Python — post volumes per user are small enough for this to be cheap.
    """
    coll = _posts_ref(uid)
    if kind:
        docs: List[Dict[str, Any]] = []
        for d in coll.where(filter=FieldFilter('kind', '==', kind)).stream():
            raw: object = d.to_dict()
            if isinstance(raw, dict):
                docs.append(cast(Dict[str, Any], raw))
        docs.sort(key=lambda x: str(x.get('created_at') or ''), reverse=True)
        return docs[:limit]
    query = coll.order_by('created_at', direction=firestore.Query.DESCENDING).limit(limit)
    out: List[Dict[str, Any]] = []
    for d in query.stream():
        raw = d.to_dict()
        if isinstance(raw, dict):
            out.append(cast(Dict[str, Any], raw))
    return out


def get_x_posts_by_ids(uid: str, ids: List[str]) -> List[Dict[str, Any]]:
    """Fetch specific posts by id (used by semantic search to hydrate matches)."""
    if not ids:
        return []
    coll = _posts_ref(uid)
    out: List[Dict[str, Any]] = []
    for snap in db.get_all([coll.document(str(i)) for i in ids]):
        if getattr(snap, "exists", False):
            raw: object = snap.to_dict()
            if isinstance(raw, dict):
                out.append(cast(Dict[str, Any], raw))
    return out


def count_x_posts(uid: str) -> int:
    """Total number of stored X posts for the user."""
    agg = _posts_ref(uid).count().get()
    # Firestore aggregation returns a list of AggregationResult rows.
    try:
        return int(agg[0][0].value)
    except Exception:
        return len(list(_posts_ref(uid).stream()))


def get_newest_tweet_id(uid: str) -> Optional[str]:
    """Highest stored tweet id for incremental sync (X `since_id`).

    Tweet ids are snowflake ids — lexicographically larger ids are newer once
    zero-padded, but they're numeric strings of equal-ish length so we compare
    as ints to be safe.
    """
    docs = list(_posts_ref(uid).where(filter=FieldFilter('kind', '==', KIND_TWEET)).stream())
    best: Optional[int] = None
    for d in docs:
        if (d.to_dict() or {}).get('sync_source') == 'rapidapi':
            continue
        try:
            v = int(d.id)
        except (TypeError, ValueError):
            continue
        if best is None or v > best:
            best = v
    return str(best) if best is not None else None
