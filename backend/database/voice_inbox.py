"""Pendant prompts routed to one agent key, stored as ordinary ``users/{uid}/messages`` rows."""

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

try:
    from google.api_core.exceptions import FailedPrecondition, NotFound  # type: ignore[reportAssignmentType]
except Exception:  # pragma: no cover - lightweight unit tests stub google.api_core.exceptions

    class FailedPrecondition(Exception):
        pass

    class NotFound(Exception):
        pass


from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

import database.chat as chat_db
import database.lead_agent as lead_agent_db
from database._client import get_firestore_client

# Routed rows share the collection with regular chat, so a page is a bounded newest-first scan
# filtered in Python. Both the range and the order use created_at: no composite index.
SCAN_LIMIT = 100
# A hand-over covers one hour of chat, which can be busier than one page.
REASSIGN_SCAN_LIMIT = 500


def _messages(uid: str, firestore_client: Any) -> Any:
    return (firestore_client or get_firestore_client()).collection('users').document(uid).collection('messages')


def list_routed_messages(
    uid: str,
    key_id: str,
    *,
    status: str = 'pending',
    limit: int = SCAN_LIMIT,
    created_after: Optional[datetime] = None,
    firestore_client: Any = None,
) -> List[Dict[str, Any]]:
    """Newest-first prompts routed to ``key_id``, decrypted."""
    query: Any = _messages(uid, firestore_client)
    if created_after is not None:
        query = query.where(filter=FieldFilter('created_at', '>', created_after))
    query = query.order_by('created_at', direction=firestore.Query.DESCENDING).limit(SCAN_LIMIT)
    items: List[Dict[str, Any]] = []
    for snapshot in query.stream():
        message = snapshot.to_dict() or {}
        if message.get('routed_to_agent_key_id') != key_id:
            continue
        if status != 'all' and message.get('delivery_status') != status:
            continue
        items.append(chat_db.decrypt_message_payload(message, uid))
        if len(items) == limit:
            break
    return items


def mark_delivered(uid: str, key_id: str, message_id: str, *, firestore_client: Any = None) -> bool:
    """Idempotently mark a prompt delivered. False when it is not this key's prompt."""
    ref = _messages(uid, firestore_client).document(message_id)
    snapshot = ref.get()
    message = (snapshot.to_dict() or {}) if snapshot.exists else {}
    if message.get('routed_to_agent_key_id') != key_id:
        return False
    if message.get('delivery_status') != 'delivered':
        ref.update({'delivery_status': 'delivered', 'delivered_at': datetime.now(timezone.utc)})
    return True


def reassign_recent_pending(
    uid: str,
    old_key_id: str,
    new_key_id: str,
    new_agent_name: str,
    *,
    window: timedelta = timedelta(hours=1),
    firestore_client: Any = None,
) -> List[Dict[str, Any]]:
    """Move recent prompts still pending for ``old_key_id`` to another key. Returns them decrypted, oldest first."""
    client = firestore_client or get_firestore_client()
    messages = _messages(uid, client)
    query = (
        messages.where(filter=FieldFilter('created_at', '>', datetime.now(timezone.utc) - window))
        .order_by('created_at', direction=firestore.Query.DESCENDING)
        .limit(REASSIGN_SCAN_LIMIT)
    )
    moved: List[Dict[str, Any]] = []
    for snapshot in query.stream():
        if lead_agent_db.read_stored_lead_agent(uid, firestore_client=client)[0] != new_key_id:
            break
        message = snapshot.to_dict() or {}
        if message.get('routed_to_agent_key_id') != old_key_id or message.get('delivery_status') != 'pending':
            continue
        try:
            messages.document(snapshot.id).update(
                {'routed_to_agent_key_id': new_key_id, 'routed_to_agent_name': new_agent_name},
                option=client.write_option(last_update_time=snapshot.update_time),
            )
        except (FailedPrecondition, NotFound):
            continue  # Delivered, moved or deleted since the read.
        moved.append(chat_db.decrypt_message_payload(message, uid))
    return moved[::-1]
