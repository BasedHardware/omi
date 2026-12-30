"""Pendant prompts routed to one agent key, stored as ordinary ``users/{uid}/messages`` rows."""

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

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
from config.agent_handoff import DECLINED, INCLUDED, UNCONFIRMED
from config.mcp_agents import button_agent_for_id
from database._client import get_firestore_client

# Routed rows share the collection with regular chat, so a page is a bounded newest-first scan
# filtered in Python. Both the range and the order use created_at: no composite index.
SCAN_LIMIT = 100
# A hand-over covers one hour of chat, which can be busier than one page.
REASSIGN_SCAN_LIMIT = 500
# For a whole day of chat.
DAY_SCAN_LIMIT = 500


class DeliveryState(NamedTuple):
    """``status`` is ``pending`` or ``delivered``. ``error`` says why a pending prompt stays undelivered."""

    status: Optional[str]
    error: Optional[str]


class RecentChat(NamedTuple):
    """``complete`` is False when there may be older rows that did not fit on the page."""

    rows: List[Dict[str, Any]]
    complete: bool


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


def list_recent_chat(
    uid: str,
    until: datetime,
    *,
    window: timedelta = timedelta(minutes=15),
    limit: int = SCAN_LIMIT,
    firestore_client: Any = None,
) -> RecentChat:
    """The person's chat with Omi itself up to ``until``, newest first, decrypted."""
    query = (
        _messages(uid, firestore_client)
        .where(filter=FieldFilter('created_at', '>', until - window))
        .where(filter=FieldFilter('created_at', '<=', until))
        .order_by('created_at', direction=firestore.Query.DESCENDING)
        .limit(limit)
    )
    page = [snapshot.to_dict() or {} for snapshot in query.stream()]
    rows = [
        chat_db.decrypt_message_payload(row, uid)
        for row in page
        if not row.get('plugin_id') and not row.get('from_external_integration') and not row.get('reported')
    ]
    return RecentChat(rows, len(page) < limit)


def route_message(
    uid: str,
    message_id: str,
    key_id: str,
    agent_name: str,
    *,
    is_follow_up: bool,
    named: bool = False,
    firestore_client: Any = None,
) -> None:
    """Give a message that is already in the chat to an agent. Raises NotFound when it was deleted.

    ``named``: the person asked for this agent by name, so a retry does not give the message to another one.
    """
    _messages(uid, firestore_client).document(message_id).update(
        {
            'routed_to_agent_key_id': key_id,
            'routed_to_agent_name': agent_name,
            'delivery_status': 'pending',
            'routed_as_follow_up': is_follow_up,
            'asked_for_agent_by_name': named,
        }
    )


def leave_for_next_agent(uid: str, message_id: str, *, is_follow_up: bool, firestore_client: Any = None) -> None:
    """Remember a request that no agent could take yet. Raises NotFound when it was deleted."""
    _messages(uid, firestore_client).document(message_id).update(
        {'waits_for_agent': True, 'routed_as_follow_up': is_follow_up}
    )


def ask_before_sending(
    uid: str,
    message_id: str,
    key_id: str,
    *,
    is_follow_up: bool,
    agent_version: str,
    button_choice: str,
    named: bool = False,
    firestore_client: Any = None,
) -> None:
    """Remember what the person was asked. Raises NotFound when the message was deleted.

    ``agent_version`` and ``button_choice`` are what the card was about. A yes sends nothing once the first has changed,
    and it is remembered only while both hold.
    """
    _messages(uid, firestore_client).document(message_id).update(
        {
            'asked_about_agent': key_id,
            'asked_agent_version': agent_version,
            'asked_button_choice': button_choice,
            'routed_as_follow_up': is_follow_up,
            'asked_for_agent_by_name': named,
        }
    )


def asked_about(uid: str, message_id: str, *, firestore_client: Any = None) -> Tuple[Optional[str], Optional[str]]:
    """The agent version and the choice for the button that the question was about."""
    fields = ['asked_agent_version', 'asked_button_choice']
    snapshot = _messages(uid, firestore_client).document(message_id).get(fields)
    row = (snapshot.to_dict() or {}) if snapshot.exists else {}
    return row.get(fields[0]), row.get(fields[1])


def decline(uid: str, message_id: str, *, firestore_client: Any = None) -> bool:
    """The person said no. False when they were not asked, or when the message already went out."""
    client = firestore_client or get_firestore_client()
    ref = _messages(uid, client).document(message_id)
    snapshot = ref.get()
    row = (snapshot.to_dict() or {}) if snapshot.exists else {}
    if not row.get('asked_about_agent') or row.get('routed_to_agent_key_id') or row.get('delivery_error') == INCLUDED:
        return False
    try:
        ref.update({'delivery_error': DECLINED}, option=client.write_option(last_update_time=snapshot.update_time))
    except (FailedPrecondition, NotFound):
        return False
    return True


def include_in_later_request(
    uid: str, message_id: str, key_id: str, *, later_id: str, firestore_client: Any = None
) -> bool:
    """Close a request without an answer, because its words go to this agent with ``later_id``.

    False when it must not go along: they said no meanwhile, or it went out by itself.
    """
    client = firestore_client or get_firestore_client()
    ref = _messages(uid, client).document(message_id)
    snapshot = ref.get()
    row = (snapshot.to_dict() or {}) if snapshot.exists else {}
    if not row or row.get('routed_to_agent_key_id') or row.get('delivery_error'):
        return False
    patch = {'delivery_error': INCLUDED, 'included_for_agent': key_id, 'included_in': later_id}
    try:
        ref.update(patch, option=client.write_option(last_update_time=snapshot.update_time))
    except Exception as error:
        # The row may be closed although the answer was lost. Then its words have to go along.
        if (ref.get().to_dict() or {}).get('included_in') == later_id:
            return True
        if isinstance(error, (FailedPrecondition, NotFound)):
            return False
        raise
    return True


def routed_agent_id(uid: str, message_id: str, *, firestore_client: Any = None) -> Tuple[Optional[str], bool]:
    """The agent this message was for, and whether the person asked for it by name."""
    fields = ['routed_to_agent_key_id', 'asked_for_agent_by_name']
    snapshot = _messages(uid, firestore_client).document(message_id).get(fields)
    row = (snapshot.to_dict() or {}) if snapshot.exists else {}
    return row.get(fields[0]), row.get(fields[1]) is True


def delivery_state(uid: str, message_id: str, *, firestore_client: Any = None) -> DeliveryState:
    snapshot = _messages(uid, firestore_client).document(message_id).get(['delivery_status', 'delivery_error'])
    row = (snapshot.to_dict() or {}) if snapshot.exists else {}
    return DeliveryState(row.get('delivery_status'), row.get('delivery_error'))


def mark_failed(uid: str, key_id: str, message_id: str, reason: str, *, firestore_client: Any = None) -> None:
    """Remember why a prompt that nothing picks up later was not taken. A deleted message stays deleted."""
    ref = _messages(uid, firestore_client).document(message_id)
    row = ref.get().to_dict() or {}
    if row.get('routed_to_agent_key_id') == key_id and row.get('delivery_status') == 'pending':
        ref.update({'delivery_error': reason})


def claim_unsent(
    uid: str,
    message_id: str,
    key_id: str,
    agent_name: str,
    *,
    agreed_version: Optional[str] = None,
    firestore_client: Any = None,
) -> Optional[Dict[str, Any]]:
    """Give this agent a message that no agent got, and return it decrypted. None when there is none.

    That is a prompt ChatGPT or Claude did not take, or with ``agreed_version`` a request the person was asked about,
    for the agent as the question showed it: not after it was renamed, moved or connected again. Of two callers at once only one gets it.
    """
    client = firestore_client or get_firestore_client()
    ref = _messages(uid, client).document(message_id)
    snapshot = ref.get()
    row = (snapshot.to_dict() or {}) if snapshot.exists else {}
    was_routed = bool(row.get('routed_to_agent_key_id'))
    if row.get('sender') != 'human' or row.get('delivery_error') in (DECLINED, INCLUDED, UNCONFIRMED):
        return None
    if agreed_version is not None:
        shown = (row.get('asked_about_agent'), row.get('asked_agent_version'))
        unsent = not was_routed and shown == (key_id, agreed_version)
    else:
        unsent = was_routed and bool(row.get('delivery_error'))
    if not unsent:
        return None
    patch = {
        'routed_to_agent_key_id': key_id,
        'routed_to_agent_name': agent_name,
        'delivery_status': 'pending',
        'delivery_error': None,
    }
    try:
        ref.update(patch, option=client.write_option(last_update_time=snapshot.update_time))
    except (FailedPrecondition, NotFound):
        return None
    return chat_db.decrypt_message_payload({**row, **patch}, uid)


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
    """Move recent presses still pending for ``old_key_id`` to another key. Returns them decrypted, oldest first.

    A chat request stays: the person let Omi pass it on to the old agent, not to this one. So does a press that ChatGPT
    or Claude may have, or that is on its way to them now.
    """
    client = firestore_client or get_firestore_client()
    messages = _messages(uid, client)
    query = (
        messages.where(filter=FieldFilter('created_at', '>', datetime.now(timezone.utc) - window))
        .order_by('created_at', direction=firestore.Query.DESCENDING)
        .limit(REASSIGN_SCAN_LIMIT)
    )
    moved: List[Dict[str, Any]] = []
    for snapshot in query.stream():
        if lead_agent_db.stored_lead_agent_id(uid, firestore_client=client) != new_key_id:
            break
        message = snapshot.to_dict() or {}
        if message.get('routed_to_agent_key_id') != old_key_id or message.get('delivery_status') != 'pending':
            continue
        if button_agent_for_id(old_key_id) and message.get('delivery_error') in (None, UNCONFIRMED):
            continue
        if 'routed_as_follow_up' in message:  # Every chat request has this field, a press never does.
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
