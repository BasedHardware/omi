"""Storage for keeping Omi tasks in step with the to-do app they were created in.

On the task: ``external_task_id`` and ``external_list_id`` name the outside task,
``external_app_state`` is what the outside app last showed, ``external_omi_state`` is what
Omi held when both sides last agreed. On ``users/{uid}/task_integrations/{app}``:
``pull_at`` is when the connection is next due, ``pull_lease`` keeps one pass per connection,
``pull`` is the feed position and ``pull_deletes`` the tasks the person deleted in Omi.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Mapping, Optional, Sequence

from google.api_core.exceptions import NotFound
from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from config.task_app_sync import SYNCED_TASK_APPS, task_app_sync_enabled
from database._client import get_firestore_client
from database.action_item_codec import prepare_action_item_for_read

logger = logging.getLogger(__name__)

LEASE = timedelta(minutes=10)
_IDS_PER_QUERY = 30


def _connection(uid: str, app_key: str) -> Any:
    return get_firestore_client().collection('users').document(uid).collection('task_integrations').document(app_key)


def _tasks(uid: str) -> Any:
    return get_firestore_client().collection('users').document(uid).collection('action_items')


def _linked_app(row: Mapping[str, Any]) -> Optional[str]:
    app_key = row.get('export_platform')
    return app_key if row.get('external_task_id') and app_key in SYNCED_TASK_APPS else None


def request_pull(uid: str, app_key: str) -> bool:
    """Make a connection due now. Repeats and reordering are harmless: a pass reads current state."""
    try:
        _connection(uid, app_key).update({'pull_at': datetime.now(timezone.utc)})
    except NotFound:
        return False
    return True


def start_following(uid: str, app_key: str) -> None:
    """Omi created its first task there with the sync on. Best effort: the next export tries again."""
    if app_key not in SYNCED_TASK_APPS or not task_app_sync_enabled():
        return
    try:
        request_pull(uid, app_key)
    except Exception as error:
        logger.warning('event=task_app_sync stage=start error_type=%s', type(error).__name__)


def note_edit(uid: str, row: Mapping[str, Any], update: Mapping[str, Any]) -> None:
    """The person's task changed in Omi. The sync's own writes carry ``external_app_state``."""
    app_key = _linked_app(row)
    if app_key is None or 'external_app_state' in update or not task_app_sync_enabled():
        return
    if not {'description', 'due_at', 'due', 'completed'} & set(update):
        return
    try:
        request_pull(uid, app_key)
    except Exception as error:
        # The regular pass still finds the edit by updated_at.
        logger.warning('event=task_app_sync stage=note_edit error_type=%s', type(error).__name__)


def linked_among(uid: str, item_ids: Sequence[str]) -> list[dict[str, Any]]:
    """Link fields of the given tasks that live in a synced app, read just before the person deletes them."""
    if not item_ids or not task_app_sync_enabled():
        return []
    rows: list[dict[str, Any]] = []
    fields = ['external_task_id', 'external_list_id', 'external_app_state', 'export_platform']
    try:
        for start in range(0, len(item_ids), 500):
            refs = [_tasks(uid).document(item_id) for item_id in item_ids[start : start + 500]]
            for snapshot in get_firestore_client().get_all(refs, field_paths=fields):
                row = (snapshot.to_dict() or {}) if snapshot.exists else {}
                if _linked_app(row):
                    rows.append(row)
    except Exception as error:
        logger.warning('event=task_app_sync stage=read_deleted error_type=%s', type(error).__name__)
    return rows


def note_deleted(uid: str, rows: Iterable[Mapping[str, Any]]) -> None:
    """The person deleted these tasks in Omi, so the copies Omi created outside go too."""
    by_app: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        app_key = _linked_app(row)
        if app_key is not None:
            by_app.setdefault(app_key, []).append(
                {
                    'id': row['external_task_id'],
                    'list_id': row.get('external_list_id'),
                    'seen': row.get('external_app_state'),
                }
            )
    for app_key, entries in by_app.items():
        try:
            _connection(uid, app_key).update(
                {'pull_deletes': firestore.ArrayUnion(entries), 'pull_at': datetime.now(timezone.utc)}
            )
        except NotFound:
            continue
        except Exception as error:
            logger.warning('event=task_app_sync stage=note_deleted error_type=%s', type(error).__name__)


def list_due(now: datetime, *, limit: int) -> list[tuple[str, str]]:
    query = (
        get_firestore_client()
        .collection_group('task_integrations')
        .where(filter=FieldFilter('pull_at', '<=', now))
        .order_by('pull_at')
        .limit(limit)
    )
    due = []
    for snapshot in query.stream():
        parts = snapshot.reference.path.split('/')
        if len(parts) == 4 and parts[0] == 'users' and parts[3] in SYNCED_TASK_APPS:
            due.append((parts[1], parts[3]))
    return due


def find_people(app_key: str, external_user_id: str) -> list[str]:
    """Omi accounts connected to this outside account."""
    query = (
        get_firestore_client()
        .collection_group('task_integrations')
        .where(filter=FieldFilter('external_user_id', '==', external_user_id))
        .limit(10)
    )
    people = []
    for snapshot in query.stream():
        parts = snapshot.reference.path.split('/')
        if len(parts) == 4 and parts[0] == 'users' and parts[3] == app_key:
            people.append(parts[1])
    return people


def claim(uid: str, app_key: str, now: datetime) -> Optional[dict[str, Any]]:
    """The connection with a fresh lease, or None when another pass holds it or it is not due."""
    ref = _connection(uid, app_key)
    lease = {'token': uuid.uuid4().hex, 'until': now + LEASE}

    @firestore.transactional
    def take(transaction: Any) -> Optional[dict[str, Any]]:
        snapshot = ref.get(transaction=transaction)
        data = snapshot.to_dict() if snapshot.exists else None
        if not data or not data.get('pull_at') or data['pull_at'] > now:
            return None
        held = data.get('pull_lease')
        if held and held['until'] > now:
            return None
        transaction.update(ref, {'pull_lease': lease})
        return {**data, 'pull_lease': lease}

    return take(get_firestore_client().transaction())


def finish(
    uid: str,
    app_key: str,
    claimed: Mapping[str, Any],
    *,
    next_at: datetime,
    fields: Mapping[str, Any],
    deletes_done: Sequence[Mapping[str, Any]] = (),
) -> None:
    """Store the feed position and release the lease. A change noted meanwhile keeps its earlier due time."""
    ref = _connection(uid, app_key)

    @firestore.transactional
    def release(transaction: Any) -> None:
        snapshot = ref.get(transaction=transaction)
        data = snapshot.to_dict() if snapshot.exists else None
        if not data or (data.get('pull_lease') or {}).get('token') != claimed['pull_lease']['token']:
            return
        update: dict[str, Any] = {**fields, 'pull_lease': None}
        if data.get('pull_at') == claimed['pull_at']:
            update['pull_at'] = next_at
        if deletes_done:
            update['pull_deletes'] = firestore.ArrayRemove(list(deletes_done))
        transaction.update(ref, update)

    release(get_firestore_client().transaction())


def mark_signed_out(uid: str, app_key: str, access_token: str) -> None:
    """Record a refused sign-in, unless the person reconnected since that token was read."""
    ref = _connection(uid, app_key)

    @firestore.transactional
    def mark(transaction: Any) -> None:
        snapshot = ref.get(transaction=transaction)
        if snapshot.exists and (snapshot.to_dict() or {}).get('access_token') == access_token:
            transaction.update(ref, {'connected': False})

    mark(get_firestore_client().transaction())


def _live_rows(snapshots: Iterable[Any], app_key: str) -> list[dict[str, Any]]:
    rows = []
    for snapshot in snapshots:
        row = prepare_action_item_for_read(snapshot.to_dict() or {})
        if _linked_app(row) == app_key and not row.get('deleted'):
            rows.append({**row, 'id': snapshot.id})
    return rows


def linked_tasks(uid: str, app_key: str) -> list[dict[str, Any]]:
    return _live_rows(_tasks(uid).where(filter=FieldFilter('export_platform', '==', app_key)).stream(), app_key)


def linked_tasks_by_external_id(uid: str, app_key: str, external_ids: Sequence[str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for start in range(0, len(external_ids), _IDS_PER_QUERY):
        chunk = list(external_ids[start : start + _IDS_PER_QUERY])
        query = _tasks(uid).where(filter=FieldFilter('external_task_id', 'in', chunk))
        rows.extend(_live_rows(query.stream(), app_key))
    return rows


def linked_tasks_changed_since(uid: str, app_key: str, since: datetime) -> list[dict[str, Any]]:
    return _live_rows(_tasks(uid).where(filter=FieldFilter('updated_at', '>=', since)).stream(), app_key)


def record_link_state(uid: str, item_id: str, state: Mapping[str, Any]) -> None:
    """Remember what both sides hold. No ``updated_at``: nothing a person sees changed."""
    try:
        _tasks(uid).document(item_id).update(dict(state))
    except NotFound:
        return
