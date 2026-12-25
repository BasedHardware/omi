"""Staged tasks — AI-generated tasks awaiting user promotion to action items.

Collection: users/{uid}/staged_tasks
"""

import logging
import json
import functools
from database.action_item_fence import fenced_action_item_commit
from typing import Any, List, Optional

from google.api_core.exceptions import AlreadyExists, Conflict, FailedPrecondition
from google.cloud.firestore_v1.base_query import FieldFilter

from ._client import db, get_firestore_client
from .action_items_cache import bump_action_items_list_version
from .firestore_index_registry import LEGACY_CONVERSATION_RECOVERY_QUERY
from database import redis_db
from database.staged_promote_cache import compatibility_version_key, invalidate_around_write

logger = logging.getLogger(__name__)


# Recovery uses one atomic create-if-absent batch per row. Keep the page small
# enough that a user with a large historical migration never holds an HTTP
# request open for an unbounded number of Firestore commits.
LEGACY_CONVERSATION_RECOVERY_PAGE_SIZE = 50
LEGACY_CONVERSATION_RECOVERY_MAX_CONTENTION_RETRIES = 3


def _user_col(uid: str, collection: str):
    """Shorthand for users/{uid}/{collection}."""
    return db.collection('users').document(uid).collection(collection)


def get_all_staged_tasks_for_migration(uid: str) -> List[dict[str, Any]]:
    """Read active and terminal staged rows for idempotent Candidate reconciliation."""

    items: List[dict[str, Any]] = []
    for snapshot in _user_col(uid, 'staged_tasks').stream():
        data = snapshot.to_dict() or {}
        data['id'] = snapshot.id
        items.append(data)
    return items


@functools.lru_cache(maxsize=1)
def _clear_redis():
    return redis_db.create_bounded_redis_client(0.1)


def load_clear_cursor(uid: str, generation: int) -> tuple[str, str, str]:
    """A missing checkpoint or intervening write restarts the idempotent scan."""
    try:
        client = _clear_redis()
        raw = client.get(f'staged-clear:v1:{generation}:{uid}')
        if raw:
            version, phase, after, evidence = json.loads(raw)
            if version == str(client.get(compatibility_version_key(uid))):
                return phase, after, evidence
    except Exception:
        logger.warning('Staged clear checkpoint unavailable')
    return 'candidates', '', ''


def save_clear_cursor(uid: str, generation: int, cursor: tuple[str, str, str] | None) -> None:
    key = f'staged-clear:v1:{generation}:{uid}'
    try:
        client = _clear_redis()
        if cursor is None:
            client.delete(key)
        else:
            version = str(client.get(compatibility_version_key(uid)))
            client.set(key, json.dumps([version, *cursor]), ex=3600)
    except Exception:
        logger.warning('Staged clear checkpoint write unavailable')
        if cursor is not None:
            raise


def clear_page(uid: str, collection: str, after: str, limit: int, *, firestore_client=None):
    """Page raw documents so malformed, completed and pre-completed-field rows all advance."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    rows = client.collection('users').document(uid).collection(collection)
    query = rows.order_by('__name__')
    if after:
        query = query.start_after({'__name__': rows.document(after)})
    return list(query.limit(limit).stream())


def active_rows_by_id(uid: str, ids: list[str], *, firestore_client=None) -> dict[str, dict]:
    client = firestore_client if firestore_client is not None else get_firestore_client()
    rows = client.collection('users').document(uid).collection('staged_tasks')
    active = {}
    for snapshot in client.get_all([rows.document(key) for key in ids]):
        data = snapshot.to_dict()
        if data is not None and not data.get('completed'):
            active[snapshot.id] = {**data, 'id': snapshot.id}
    return active


def get_active_staged_tasks_for_compatibility(uid: str) -> List[dict]:
    """Read every active historical row for complete released compatibility."""

    # Do not filter in Firestore: old rows may predate the ``completed`` field,
    # and a field predicate would silently hide exactly the data this adapter
    # exists to preserve.
    query = _user_col(uid, 'staged_tasks').order_by('__name__')
    items: List[dict] = []
    for snapshot in query.stream():
        data = snapshot.to_dict() or {}
        if data.get('completed'):
            continue
        data['id'] = snapshot.id
        items.append(data)
    return items


def get_staged_task_for_compatibility(uid: str, staged_id: str) -> Optional[dict]:
    """Point-read one active historical row without scanning the account."""

    snapshot = _user_col(uid, 'staged_tasks').document(staged_id).get()
    if not snapshot.exists:
        return None
    data = snapshot.to_dict() or {}
    if data.get('completed'):
        return None
    data['id'] = snapshot.id
    return data


@invalidate_around_write
def delete_staged_task(uid: str, task_id: str) -> bool:
    ref = _user_col(uid, 'staged_tasks').document(task_id)
    if not ref.get().exists:
        return False
    ref.delete()
    return True


@invalidate_around_write
def restore_legacy_conversation_items(
    uid: str,
    *,
    limit: int = LEGACY_CONVERSATION_RECOVERY_PAGE_SIZE,
    cursor: Optional[str] = None,
    firestore_client=None,
) -> dict:
    """Restore rows moved by the retired desktop conversation migration.

    Only active ``conversation_migration`` rows qualify. Each row is restored
    with an atomic create+delete batch, so an existing action item is never
    overwritten; an action item created or restored concurrently wins. Results
    are ordered by document ID and cursor-paginated so the client can finish a
    large recovery without one request exceeding its Firestore deadline.
    """

    if limit < 1:
        raise ValueError('limit must be positive')

    # Resolve the client at the call boundary. The legacy ``db`` proxy is safe
    # for older helpers in this module, but recovery must be independently
    # testable and must not capture a client during import.
    client = firestore_client or get_firestore_client()
    user_doc = client.collection('users').document(uid)
    action_items_col = user_doc.collection('action_items')
    staged_col = user_doc.collection('staged_tasks')
    migrated_query = LEGACY_CONVERSATION_RECOVERY_QUERY.build(
        staged_col,
        {'source': 'conversation_migration'},
        field_filter_factory=FieldFilter,
    ).order_by('__name__')
    if cursor:
        migrated_query = migrated_query.start_after({'__name__': staged_col.document(cursor)})
    # Read one look-ahead document so the caller can distinguish a complete
    # recovery from a page that must be continued with ``next_cursor``.
    migrated_rows = list(migrated_query.limit(limit + 1).stream())
    page = migrated_rows[:limit]
    has_more = len(migrated_rows) > limit
    next_cursor = page[-1].id if has_more and page else None
    restored = 0
    skipped_existing = 0

    for staged_snapshot in page:
        # Keep the marker check in addition to the indexed query so a permissive
        # fake or future query refactor can never restore an ordinary staged row.
        action_item_ref = action_items_col.document(staged_snapshot.id)
        staged_ref = staged_col.document(staged_snapshot.id)
        for attempt in range(LEGACY_CONVERSATION_RECOVERY_MAX_CONTENTION_RETRIES + 1):
            staged_row = staged_snapshot.to_dict() or {}
            if staged_row.get('source') != 'conversation_migration' or staged_row.get('completed'):
                break

            action_item = dict(staged_row)
            # `id` is document identity and `source` is the recovery marker, not
            # original action-item data. Recreating either would mutate the legacy
            # task's meaning rather than restoring it.
            action_item.pop('id', None)
            action_item.pop('source', None)

            batch = client.batch()
            batch.create(action_item_ref, action_item)
            # Keep the streamed staged row as the delete authority. If promotion
            # or another recovery attempt updates it after the query, Firestore
            # rejects the atomic batch instead of deleting the newer record.
            delete_option = client.write_option(last_update_time=staged_snapshot.update_time)
            batch.delete(staged_ref, option=delete_option)
            try:
                with fenced_action_item_commit(uid):
                    batch.commit()
            except (AlreadyExists, Conflict):
                # An action-item collision preserves both copies for the next
                # recovery pass or manual inspection.
                skipped_existing += 1
                break
            except FailedPrecondition:
                # A stale-row update is not an identity collision: it may be a
                # score or metadata write with no corresponding action item.
                # Refresh the row and retry so recovery never acknowledges an
                # arbitrary contention as complete. Exhaustion re-raises and
                # leaves the sweep unacknowledged for a later request.
                if attempt >= LEGACY_CONVERSATION_RECOVERY_MAX_CONTENTION_RETRIES:
                    raise
                refreshed_snapshot = staged_ref.get()
                if not refreshed_snapshot.exists:
                    break
                staged_snapshot = refreshed_snapshot
                continue
            else:
                restored += 1
                break

    if restored:
        # Recovery creates action items directly (not through
        # database.action_items), so the list cache is invalidated here too.
        bump_action_items_list_version(uid)

    return {
        'restored': restored,
        'skipped_existing': skipped_existing,
        'has_more': has_more,
        'next_cursor': next_cursor,
    }
