"""Firestore reads of the summary-ready push (utils/other/summary_ready_push.py).

Every read is served by an automatic single-field index, and none of them writes. Conversation
rows are read whole (a read is billed per document, not per field) so the product visibility
predicate ``is_visible_conversation`` sees every field it decides on.
"""

from datetime import datetime
from typing import Any, Dict, List, NamedTuple, Optional, Tuple, cast

from models.pre_pairing_quarantine import is_pre_pairing_quarantined

_USER_FIELDS = ['time_zone', 'notifications_enabled', 'fcm_token', 'signup_platform_at', 'language']
# Written by workerd's session publication (backend-go/internal/adapters/batchconv/session.go).
_COVER_RELEASED = 'go_batch_cover_released'


class EarlyConversation(NamedTuple):
    """What the push reads off one of an account's oldest conversations."""

    id: str
    created_at: datetime
    discarded: bool
    # Not shown in the app's list: deleted, failed, a v3 recording row, hidden from Home, a duplicate,
    # a settling fragment, discarded by rule (``is_visible_conversation``).
    hidden: bool
    locked: bool
    source: Optional[str]
    status: Optional[str]
    # Seconds since the epoch at which the first usable summary was committed; None before.
    summary_completed_at: Optional[float]
    summary_stored: bool
    title: str
    topics: int
    tasks: int
    # Holds audio Go Batch released from an allowance hold, on this row or on a recording a v3 card was made from.
    cover_released: bool = False


def _client(firestore_client: Any) -> Any:
    if firestore_client is not None:
        return firestore_client
    # Imported at call time: the notifications job's tests load this module beside stubbed
    # database modules, and importing the client module loads the Firestore SDK.
    from ._client import get_firestore_client

    return get_firestore_client()


def _fields(doc: Any) -> Dict[str, Any]:
    raw: object = doc.to_dict()
    return cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}


def _early_conversation(doc_id: str, fields: Dict[str, Any]) -> Optional[EarlyConversation]:
    from .conversations import is_visible_conversation

    if is_pre_pairing_quarantined(fields):
        return None
    created_at = fields.get('created_at')
    if not isinstance(created_at, datetime):
        return None
    structured = fields.get('structured')
    structured = structured if isinstance(structured, dict) else {}
    user_title = fields.get('user_title')
    title = user_title if isinstance(user_title, str) and user_title.strip() else structured.get('title')
    sections, action_items = structured.get('sections'), structured.get('action_items')
    completed_at = fields.get('summary_completed_at')
    completed_at = float(completed_at) if isinstance(completed_at, (int, float)) and completed_at > 0 else None
    source, status = fields.get('source'), fields.get('status')
    return EarlyConversation(
        id=doc_id,
        created_at=created_at,
        discarded=bool(fields.get('discarded')),
        hidden=not is_visible_conversation(fields, hide_home=True),
        locked=bool(fields.get('is_locked')),
        source=source if isinstance(source, str) else None,
        status=status if isinstance(status, str) else None,
        summary_completed_at=completed_at,
        summary_stored=completed_at is not None or bool(fields.get('v3_first_summary_stored')),
        title=title.strip() if isinstance(title, str) else '',
        topics=len(sections) if isinstance(sections, list) else 0,
        tasks=len(action_items) if isinstance(action_items, list) else 0,
        cover_released=bool(fields.get(_COVER_RELEASED)),
    )


def _recording_ids(fields: Dict[str, Any]) -> List[str]:
    ids = fields.get('v3_recording_ids')
    return [rid for rid in ids if isinstance(rid, str) and rid] if isinstance(ids, list) else []


def get_recent_signups(
    since: datetime, limit: int, *, firestore_client: Any = None
) -> List[Tuple[str, Dict[str, Any]]]:
    """Up to ``limit`` accounts whose first app sign-in (``signup_platform_at``) is at or after ``since``, newest first."""
    from google.cloud.firestore_v1.base_query import FieldFilter

    client = _client(firestore_client)
    query = (
        client.collection('users')
        .where(filter=FieldFilter('signup_platform_at', '>=', since))
        # Newest first: when the read is cut off, the accounts left out are the oldest signups.
        .order_by('signup_platform_at', direction='DESCENDING')
        .limit(limit)
        .select(_USER_FIELDS)
    )
    return [(str(doc.id), _fields(doc)) for doc in query.stream()]


def get_summary_ready_user(uid: str, *, firestore_client: Any = None) -> Optional[Dict[str, Any]]:
    """One account's fields as ``get_recent_signups`` reads them, fresh; None when it is gone."""
    client = _client(firestore_client)
    doc = client.collection('users').document(uid).get(field_paths=_USER_FIELDS)
    return _fields(doc) if doc.exists else None


def has_fresh_summary(uid: str, since: float, *, firestore_client: Any = None) -> bool:
    """Whether any of the account's conversations committed its first summary at or after ``since``.

    ``summary_completed_at`` is seconds since the epoch. One billed read, no fields transferred.
    """
    from google.cloud.firestore_v1.base_query import FieldFilter

    client = _client(firestore_client)
    query = (
        client.collection('users')
        .document(uid)
        .collection('conversations')
        .where(filter=FieldFilter('summary_completed_at', '>=', since))
        .limit(1)
        .select([])
    )
    return any(True for _ in query.stream())


def get_first_conversations(uid: str, limit: int, *, firestore_client: Any = None) -> List[EarlyConversation]:
    """The account's ``limit`` oldest conversations of any kind, oldest first."""
    client = _client(firestore_client)
    query = client.collection('users').document(uid).collection('conversations').order_by('created_at').limit(limit)
    stored = {str(doc.id): _fields(doc) for doc in query.stream()}
    released = {doc_id for doc_id, fields in stored.items() if fields.get(_COVER_RELEASED)}
    rows: List[EarlyConversation] = []
    for doc_id, fields in stored.items():
        row = _early_conversation(doc_id, fields)
        if row is not None:
            rows.append(
                row._replace(cover_released=doc_id in released or not released.isdisjoint(_recording_ids(fields)))
            )
    return rows


def get_early_conversation(
    uid: str, conversation_id: str, *, firestore_client: Any = None
) -> Optional[EarlyConversation]:
    """One conversation as ``get_first_conversations`` reads it, fresh; None when it is gone.

    A v3 card also costs one read for each recording it was made from.
    """
    client = _client(firestore_client)
    conversations = client.collection('users').document(uid).collection('conversations')
    doc = conversations.document(conversation_id).get()
    if not doc.exists:
        return None
    fields = _fields(doc)
    row = _early_conversation(conversation_id, fields)
    recordings = _recording_ids(fields)
    if row is None or row.cover_released or not recordings:
        return row
    refs = [conversations.document(rid) for rid in recordings]
    released = any(_fields(found).get(_COVER_RELEASED) for found in client.get_all(refs, field_paths=[_COVER_RELEASED]))
    return row._replace(cover_released=released)
