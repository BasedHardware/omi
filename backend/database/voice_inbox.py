"""Pendant prompts routed to one agent key, stored as ordinary ``users/{uid}/messages`` rows."""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

import database.chat as chat_db
from database._client import get_firestore_client

# Routed rows share the collection with regular chat, so a page is a bounded newest-first scan
# filtered in Python. Both the range and the order use created_at: no composite index.
SCAN_LIMIT = 100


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
