"""What each connected AI saved for the user, and whether it may.

``users/{uid}/ai_saves/{save_id}`` has one row per saved text and holds no text of its own:
the memory does. The one exception is a save that waits for the user's OK, whose text is not
a memory yet; it is stored encrypted in ``pending``.

``users/{uid}/memory_control/ai_saves`` holds the user's own choice per connection. A
connection without one follows its ``memories.write`` grant.
"""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from google.cloud import firestore

from database._client import get_firestore_client
from database.redis_db import r, try_catch_decorator

SAVED = 'saved'
WAITING = 'waiting'
UNDONE = 'undone'
REPLACED = 'replaced'

_LAST_READ_TTL_SECONDS = 24 * 60 * 60


def _saves(uid: str) -> Any:
    return get_firestore_client().collection('users').document(uid).collection('ai_saves')


def _switches(uid: str) -> Any:
    return get_firestore_client().collection('users').document(uid).collection('memory_control').document('ai_saves')


def get_switches(uid: str) -> Dict[str, bool]:
    snapshot = _switches(uid).get()
    data = (snapshot.to_dict() or {}) if snapshot.exists else {}
    switches = data.get('can_save')
    return {key: value for key, value in (switches or {}).items() if isinstance(value, bool)}


def set_switch(uid: str, connection_id: str, can_save: bool) -> None:
    _switches(uid).set({'can_save': {connection_id: can_save}}, merge=True)


def clear_switch(uid: str, connection_id: str) -> None:
    """A connection that was removed and comes back must ask again."""
    _switches(uid).set({'can_save': {connection_id: firestore.DELETE_FIELD}}, merge=True)


def get_save(uid: str, save_id: str) -> Optional[Dict[str, Any]]:
    snapshot = _saves(uid).document(save_id).get()
    return snapshot.to_dict() if snapshot.exists else None


def get_save_for_memory(uid: str, memory_id: str) -> Optional[Dict[str, Any]]:
    rows = _saves(uid).where(filter=firestore.FieldFilter('memory_id', '==', memory_id)).limit(1).stream()
    return next((row.to_dict() for row in rows), None)


def put_save(uid: str, save: Dict[str, Any]) -> Dict[str, Any]:
    now = datetime.now(timezone.utc)
    row = {'created_at': now, **save, 'updated_at': now}
    _saves(uid).document(row['id']).set(row)
    return row


def update_save(uid: str, save_id: str, fields: Dict[str, Any]) -> None:
    _saves(uid).document(save_id).update({**fields, 'updated_at': datetime.now(timezone.utc)})


def delete_save(uid: str, save_id: str) -> None:
    _saves(uid).document(save_id).delete()


def list_saves(uid: str, *, limit: int, before: Optional[datetime] = None) -> List[Dict[str, Any]]:
    query = _saves(uid).order_by('created_at', direction=firestore.Query.DESCENDING)
    if before is not None:
        query = query.start_after({'created_at': before})
    return [row.to_dict() for row in query.limit(limit).stream()]


def _last_read_key(uid: str) -> str:
    return f'mcp:last_read:{uid}'


@try_catch_decorator
def note_read(uid: str, connection_id: str) -> None:
    """The app shows this as proof that a new connection works. Losing it costs only that."""
    r.hset(_last_read_key(uid), connection_id, datetime.now(timezone.utc).isoformat())
    r.expire(_last_read_key(uid), _LAST_READ_TTL_SECONDS)


@try_catch_decorator
def last_reads(uid: str) -> Dict[str, str]:
    rows = r.hgetall(_last_read_key(uid)) or {}
    return {
        (key.decode() if isinstance(key, bytes) else key): (value.decode() if isinstance(value, bytes) else value)
        for key, value in rows.items()
    }
