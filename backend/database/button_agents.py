"""How ChatGPT and Claude take pendant prompts: ``users/{uid}/button_agents/{receiver_id}``, one row per way in.

ChatGPT adds an MCP Events subscription (``sub_...``) for every chat that listens. Claude has one routine
trigger (``claude``). The signing secret or routine token is encrypted with the owner's key and leaves this
module only through ``receiver_secret``.

ChatGPT renews its subscriptions by itself, so a chat that Omi stopped using keeps a row with ``ended_at`` and
without its address. Otherwise the next renewal would look like a new chat and take the button back.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from google.api_core.exceptions import NotFound
from google.cloud import firestore

import database.mcp_oauth as mcp_oauth_db
from database._client import get_firestore_client
from database.live_account_writes import set_for_account
from utils import encryption

logger = logging.getLogger(__name__)

CLAUDE_RECEIVER_ID = 'claude'
MAX_SUBSCRIPTIONS = 10
# How long an ended or expired subscription is still recognised when ChatGPT renews it.
REMEMBERED = timedelta(days=30)
_SECRET_PREFIXES = {'chatgpt': 'whsec_', 'claude': 'sk-ant-'}


def _receivers(uid: str, firestore_client: Any) -> Any:
    client = firestore_client or get_firestore_client()
    return client.collection('users').document(uid).collection('button_agents')


def _rows(uid: str, firestore_client: Any) -> List[Dict[str, Any]]:
    rows = [{**(row.to_dict() or {}), 'id': row.id} for row in _receivers(uid, firestore_client).stream()]
    return sorted(rows, key=lambda row: row['created_at'], reverse=True)


def list_receivers(uid: str, *, firestore_client: Any = None) -> List[Dict[str, Any]]:
    """Every receiver Omi may still use, with its ``id``, newest first."""
    return [row for row in _rows(uid, firestore_client) if not row.get('ended_at')]


def is_live(receiver: Dict[str, Any]) -> bool:
    """A subscription works until it expires and while the person keeps that ChatGPT connection."""
    if receiver['agent'] == 'claude':
        return True
    return receiver['expires_at'] > datetime.now(timezone.utc) and (
        mcp_oauth_db.get_active_grant(receiver['grant_id']) is not None
    )


def find_receiver(uid: str, agent: str, *, firestore_client: Any = None) -> Optional[Dict[str, Any]]:
    """The newest live way to reach ``agent``. One prompt goes to one chat."""
    receivers = list_receivers(uid, firestore_client=firestore_client)
    return next((row for row in receivers if row['agent'] == agent and is_live(row)), None)


def receiver_secret(uid: str, receiver: Dict[str, Any]) -> Optional[str]:
    secret = encryption.decrypt(receiver['secret'], uid)
    # decrypt() hands back its input when it fails; never send ciphertext.
    return secret if secret.startswith(_SECRET_PREFIXES[receiver['agent']]) else None


def get_receiver(uid: str, receiver_id: str, *, firestore_client: Any = None) -> Optional[Dict[str, Any]]:
    """One row by id, also an ended one."""
    snapshot = _receivers(uid, firestore_client).document(receiver_id).get()
    return {**(snapshot.to_dict() or {}), 'id': receiver_id} if snapshot.exists else None


def save_subscription(
    uid: str,
    subscription_id: str,
    *,
    agent: str,
    url: str,
    secret: str,
    grant_id: str,
    expires_at: datetime,
    firestore_client: Any = None,
) -> None:
    """Store a new subscription or extend the same one, keeping when it was first made."""
    client = firestore_client or get_firestore_client()
    now = datetime.now(timezone.utc)
    fields = {
        'agent': agent,
        'url': url,
        'secret': encryption.encrypt(secret, uid),
        'grant_id': grant_id,
        'expires_at': expires_at,
        'updated_at': now,
    }
    ref = _receivers(uid, client).document(subscription_id)
    set_for_account(uid, ref, fields, client=client, merge=True, first_write={'created_at': now})
    others = [row for row in _rows(uid, client) if row['agent'] == agent and row['id'] != subscription_id]
    in_use = 1
    for row in others:
        if (row.get('ended_at') or row['expires_at']) < now - REMEMBERED:
            delete_receiver(uid, row['id'], firestore_client=client)
        elif not row.get('ended_at'):
            in_use += 1
            if in_use > MAX_SUBSCRIPTIONS:
                _end_subscription(uid, row['id'], client)


def save_routine(uid: str, routine_id: str, token: str, *, firestore_client: Any = None) -> None:
    client = firestore_client or get_firestore_client()
    now = datetime.now(timezone.utc)
    fields = {
        'agent': 'claude',
        'routine_id': routine_id,
        'secret': encryption.encrypt(token, uid),
        'created_at': now,
        'updated_at': now,
    }
    set_for_account(uid, _receivers(uid, client).document(CLAUDE_RECEIVER_ID), fields, client=client)


def delete_receiver(uid: str, receiver_id: str, *, firestore_client: Any = None) -> None:
    _receivers(uid, firestore_client).document(receiver_id).delete()


def _end_subscription(uid: str, subscription_id: str, firestore_client: Any) -> None:
    ended = {'ended_at': datetime.now(timezone.utc), 'url': None, 'secret': None}
    try:
        _receivers(uid, firestore_client).document(subscription_id).update(ended)
    except NotFound:
        logger.info('button receiver no longer exists')


def disconnect_agent(uid: str, agent: str, *, firestore_client: Any = None) -> None:
    """Stop using every way to reach ``agent``, until the person sets one up again."""
    for row in list_receivers(uid, firestore_client=firestore_client):
        if row['agent'] == agent == 'claude':
            delete_receiver(uid, row['id'], firestore_client=firestore_client)
        elif row['agent'] == agent:
            _end_subscription(uid, row['id'], firestore_client)


def record_delivery(uid: str, receiver_id: str, error: Optional[str], *, firestore_client: Any = None) -> None:
    patch: Dict[str, Any] = {'last_delivery_error': error}
    if error is None:
        patch.update(last_delivered_at=datetime.now(timezone.utc), delivered_count=firestore.Increment(1))
    else:
        patch['failed_count'] = firestore.Increment(1)
    try:
        _receivers(uid, firestore_client).document(receiver_id).update(patch)
    except NotFound:
        # Unsubscribed or disconnected during the delivery.
        logger.info('button receiver no longer exists')
