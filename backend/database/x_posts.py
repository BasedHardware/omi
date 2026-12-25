"""Raw storage for X (Twitter) posts ingested by the X connector.

Unlike the legacy persona flow (which fetched tweets, distilled a few memories,
and threw the raw tweets away), the X connector keeps every post as a
first-class source item under `users/{uid}/x_posts`. Documents are keyed by the
tweet id so re-syncs are idempotent (a post is never stored twice). Memory
extraction + vector indexing run on top of this raw store, mirroring how
conversations are kept raw and then mined for memories.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple, cast

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from ._client import db, get_firestore_client
from database.account_deletion_marker import account_deletion_blocks_user_work
from database.conversation_effect_fence import ConversationEffectFenced, require_active_account
from database.firestore_transaction_retry import run_with_transaction_contention_retry

logger = logging.getLogger(__name__)

users_collection = 'users'
x_posts_collection = 'x_posts'
MEMORY_EXTRACTION_PENDING = 'pending'
MEMORY_EXTRACTION_COMPLETED = 'completed'
# No longer sent to the provider, and never read for memories. The post itself stays stored and searchable.
MEMORY_EXTRACTION_GIVEN_UP = 'given_up'

# A hard limit: one post is part of at most 8 paid calls. The scheduled sync runs every 12 hours, so that is
# about four days; the waits keep manual syncs in between from using the tries up.
MEMORY_RETRY_WAITS = tuple(timedelta(hours=hours) for hours in (1, 4, 11, 11, 11, 11, 11, 1))
MAX_MEMORY_CALLS = len(MEMORY_RETRY_WAITS)
# The most one sync can store (400 posts and 200 bookmarks). A long outage cannot pile up a larger paid run.
MAX_WAITING_POSTS = 600
_WRITE_BATCH = 400

# `fetched_from` of a post stored by the short public-timeline fallback while the official API was failing.
SOURCE_PUBLIC_TIMELINE = 'rapidapi'

# Post "kinds" stored under the same collection, distinguished by the `kind` field.
KIND_TWEET = 'tweet'
KIND_BOOKMARK = 'bookmark'
KIND_LIKE = 'like'


def _posts_ref(uid: str) -> Any:
    return db.collection(users_collection).document(uid).collection(x_posts_collection)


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
    # get_all is efficient for the modest page sizes the connector pulls (<=100).
    for snap in db.get_all([coll.document(i) for i in ids]):
        if getattr(snap, "exists", False):
            existing.add(str(snap.id))

    now = datetime.now(timezone.utc)
    batch = db.batch()
    new_count = 0
    for p in posts:
        pid = str(p.get('id')) if p.get('id') is not None else None
        if not pid:
            continue
        doc: Dict[str, Any] = dict(p)
        doc['id'] = pid
        doc['updated_at'] = now
        if pid not in existing:
            doc['ingested_at'] = now
            # The raw post is the durable extraction source. It stays pending
            # until every memory write for its extraction batch succeeds.
            doc['memory_extraction_status'] = MEMORY_EXTRACTION_PENDING
            new_count += 1
        elif doc.get('fetched_from') == SOURCE_PUBLIC_TIMELINE:
            del doc['fetched_from']  # the official API already returned it; the cursor may keep counting it
        batch.set(coll.document(pid), doc, merge=True)
    batch.commit()
    logger.info(f'save_x_posts uid={uid} received={len(posts)} new={new_count}')
    return new_count


def _waiting(row: Dict[str, Any]) -> bool:
    return row.get('memory_extraction_status') not in (MEMORY_EXTRACTION_COMPLETED, MEMORY_EXTRACTION_GIVEN_UP)


def _ready(row: Dict[str, Any], now: datetime) -> bool:
    retry_at = row.get('memory_extraction_retry_at')
    return _waiting(row) and (retry_at is None or retry_at <= now)


def _tries(row: Dict[str, Any]) -> int:
    return int(row.get('memory_extraction_attempts') or 0)


def get_pending_memory_extraction_posts(
    uid: str, limit: int = 200
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Return ``(ready, over_limit)``: a bounded batch to mine now, and the posts to give up on.

    Rows created before this ledger field are intentionally pending: replaying
    source rows incrementally is safer than silently treating a historical raw
    import as successfully extracted. Posts tried least come first, so one batch
    that keeps failing does not hold up the rest.
    """
    bounded_limit = max(1, min(limit, 500))
    if account_deletion_blocks_user_work(uid):
        return [], []
    now = datetime.now(timezone.utc)
    waiting: List[Dict[str, Any]] = []
    for snapshot in _posts_ref(uid).stream():
        raw = snapshot.to_dict()
        if not isinstance(raw, dict) or not _waiting(raw):
            continue
        row = cast(Dict[str, Any], raw)
        row.setdefault('id', str(snapshot.id))
        waiting.append(row)

    waiting.sort(key=lambda row: (str(row.get('ingested_at') or row.get('created_at') or ''), str(row.get('id') or '')))
    over_limit, kept = waiting[:-MAX_WAITING_POSTS], waiting[-MAX_WAITING_POSTS:]
    ready = [row for row in kept if _ready(row, now)]
    over_limit += [row for row in ready if _tries(row) >= MAX_MEMORY_CALLS]
    ready = sorted((row for row in ready if _tries(row) < MAX_MEMORY_CALLS), key=_tries)
    return ready[:bounded_limit], over_limit


def _update_posts(
    uid: str,
    post_ids: List[str],
    change: Callable[[Dict[str, Any]], Optional[Dict[str, Any]]],
    *,
    connected: bool = False,
    firestore_client: Any = None,
) -> List[str]:
    """Update each stored post for which ``change`` returns fields, and return their ids.

    One transaction. Never recreates a post, and writes nothing to an account
    that is being deleted or, with ``connected``, that is no longer connected to X.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user = client.collection(users_collection).document(uid)
    posts = user.collection(x_posts_collection)

    @firestore.transactional
    def commit(transaction: Any) -> List[str]:
        try:
            require_active_account(transaction, client, uid)
        except ConversationEffectFenced:
            return []
        if connected:
            integration = user.collection('integrations').document('x').get(transaction=transaction).to_dict() or {}
            if not integration.get('connected'):
                return []
        refs = [posts.document(post_id) for post_id in post_ids]
        rows = {snap.id: snap.to_dict() for snap in client.get_all(refs, transaction=transaction) if snap.exists}
        patches = {ref.id: change(rows[ref.id]) for ref in refs if ref.id in rows}
        for ref in refs:
            if patches.get(ref.id):
                transaction.update(ref, patches[ref.id])
        return [post_id for post_id, patch in patches.items() if patch]

    if not post_ids:
        return []
    return run_with_transaction_contention_retry(
        lambda: client.transaction(max_attempts=1), commit, operation_name='x_posts_update'
    )


def claim_memory_extraction(uid: str, post_ids: List[str], *, firestore_client: Any = None) -> List[str]:
    """Count one paid call on each post before it is made, and return the posts this caller may send.

    Counting first means a crash cannot hide a call, and a second sync running at
    the same time gets none of these posts.
    """
    now = datetime.now(timezone.utc)

    def claim(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        tries = _tries(row)
        if not _ready(row, now) or tries >= MAX_MEMORY_CALLS:
            return None
        return {
            'memory_extraction_attempts': tries + 1,
            'memory_extraction_retry_at': now + MEMORY_RETRY_WAITS[tries],
            'updated_at': now,
        }

    return _update_posts(uid, post_ids, claim, connected=True, firestore_client=firestore_client)


def mark_memory_extraction_completed(uid: str, post_ids: List[str], *, firestore_client: Any = None) -> None:
    """Acknowledge extraction only after its canonical/legacy memory writes succeed."""
    now = datetime.now(timezone.utc)
    done = {'memory_extraction_status': MEMORY_EXTRACTION_COMPLETED, 'memory_extracted_at': now, 'updated_at': now}
    _update_posts(uid, post_ids, lambda _row: done, firestore_client=firestore_client)


def give_up_memory_extraction(uid: str, post_ids: List[str], *, firestore_client: Any = None) -> int:
    """Stop sending these posts to the provider. Returns how many were still waiting."""
    now = datetime.now(timezone.utc)
    given_up = {'memory_extraction_status': MEMORY_EXTRACTION_GIVEN_UP, 'updated_at': now}
    return sum(
        len(
            _update_posts(
                uid,
                post_ids[start : start + _WRITE_BATCH],
                lambda row: given_up if _waiting(row) else None,
                firestore_client=firestore_client,
            )
        )
        for start in range(0, len(post_ids), _WRITE_BATCH)
    )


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

    Posts from the public-timeline fallback do not move the cursor: it returns only
    the latest few, so counting them would skip every older post it did not return.
    """
    docs = list(_posts_ref(uid).where(filter=FieldFilter('kind', '==', KIND_TWEET)).stream())
    best: Optional[int] = None
    for d in docs:
        if (d.to_dict() or {}).get('fetched_from') == SOURCE_PUBLIC_TIMELINE:
            continue
        try:
            v = int(d.id)
        except (TypeError, ValueError):
            continue
        if best is None or v > best:
            best = v
    return str(best) if best is not None else None
