"""The user's Lead Agent and each MCP API key's voice inbox configuration.

``users/{uid}.lead_agent_key_id`` names the MCP API key that receives pendant prompts.
``mcp_api_keys/{key_id}.voice_inbox`` holds how that agent listens. The webhook signing
secret is encrypted with the owner's key and never leaves this module through a summary.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

from google.api_core.exceptions import NotFound

from config.mcp_agents import key_supports_voice_inbox
from database._client import get_firestore_client
from database.live_account_writes import merge_user_row
from utils import encryption

logger = logging.getLogger(__name__)

LISTENING_WINDOW = timedelta(seconds=90)


def _key_ref(key_id: str, firestore_client: Any) -> Any:
    return (firestore_client or get_firestore_client()).collection('mcp_api_keys').document(key_id)


def _user_ref(uid: str, firestore_client: Any) -> Any:
    return (firestore_client or get_firestore_client()).collection('users').document(uid)


def voice_inbox_config(key_data: Dict[str, Any]) -> Dict[str, Any]:
    config = key_data.get('voice_inbox')
    return config if isinstance(config, dict) else {}


def voice_inbox_summary(key_data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Client-safe status of a key's voice inbox; None when the agent never set one up."""
    config = voice_inbox_config(key_data)
    if not config:
        return None
    mode = config.get('mode') if config.get('mode') in ('webhook', 'long_poll') else None
    last_seen_at = config.get('last_seen_at')
    if not isinstance(last_seen_at, datetime):
        last_seen_at = None
    has_webhook = mode == 'webhook' and bool(config.get('webhook_url'))
    seen_recently = last_seen_at is not None and datetime.now(timezone.utc) - last_seen_at <= LISTENING_WINDOW
    return {
        'mode': mode,
        'ready': has_webhook or (mode == 'long_poll' and last_seen_at is not None),
        'listening': has_webhook or seen_recently,
        'last_seen_at': last_seen_at,
    }


def get_owned_key(uid: str, key_id: str, *, firestore_client: Any = None) -> Optional[Dict[str, Any]]:
    """The MCP API key document, or None when it is missing or belongs to someone else."""
    snapshot = _key_ref(key_id, firestore_client).get()
    data = (snapshot.to_dict() or {}) if snapshot.exists else {}
    return data if data.get('user_id') == uid else None


def _stored_lead_agent_key_id(uid: str, firestore_client: Any) -> Optional[str]:
    snapshot = _user_ref(uid, firestore_client).get(['lead_agent_key_id'])
    key_id = (snapshot.to_dict() or {}).get('lead_agent_key_id') if snapshot.exists else None
    return key_id if isinstance(key_id, str) and key_id else None


def get_lead_agent_key(uid: str, *, firestore_client: Any = None) -> Optional[Dict[str, Any]]:
    """The Lead Agent's key document with its ``id``.

    None when unset, since deleted, or held by an agent that cannot receive prompts (chosen before
    that was refused), so Omi answers instead of queuing prompts nobody reads.
    """
    key_id = _stored_lead_agent_key_id(uid, firestore_client)
    if key_id is None:
        return None
    key_data = get_owned_key(uid, key_id, firestore_client=firestore_client)
    if key_data is None or not key_supports_voice_inbox(key_data.get('name')):
        return None
    return {**key_data, 'id': key_id}


def set_lead_agent_key_id(uid: str, key_id: Optional[str], *, firestore_client: Any = None) -> None:
    client = firestore_client if firestore_client is not None else get_firestore_client()
    merge_user_row(uid, {'lead_agent_key_id': key_id}, client=client)


def read_stored_lead_agent(uid: str, *, firestore_client: Any = None) -> Tuple[Optional[str], bool]:
    """The stored Lead Agent key id, and whether that key is set up to receive prompts.

    The id is returned even when its key was deleted: deleting a key leaves the pointer, so the
    next Lead Agent can take over the prompts still pending for it.
    """
    key_id = _stored_lead_agent_key_id(uid, firestore_client)
    if key_id is None:
        return None, False
    key_data = get_owned_key(uid, key_id, firestore_client=firestore_client)
    configured = (
        key_data is not None
        and key_supports_voice_inbox(key_data.get('name'))
        and voice_inbox_config(key_data).get('mode') in ('webhook', 'long_poll')
    )
    return key_id, configured


def switch_lead_agent(
    uid: str, key_id: str, *, keep_configured: bool = False, firestore_client: Any = None
) -> Optional[str]:
    """Make ``key_id`` the Lead Agent; ``keep_configured`` leaves a different working one in place.

    Returns the replaced key when it could not receive prompts, because its pending ones must move.
    """
    old_key_id, configured = read_stored_lead_agent(uid, firestore_client=firestore_client)
    if old_key_id == key_id or (configured and keep_configured):
        return None
    set_lead_agent_key_id(uid, key_id, firestore_client=firestore_client)
    return None if configured else old_key_id


def save_voice_inbox_config(
    uid: str,
    key_id: str,
    mode: str,
    *,
    webhook_url: Optional[str] = None,
    webhook_secret: Optional[str] = None,
    firestore_client: Any = None,
) -> None:
    _key_ref(key_id, firestore_client).update(
        {
            'voice_inbox.mode': mode,
            'voice_inbox.webhook_url': webhook_url,
            'voice_inbox.webhook_secret': encryption.encrypt(webhook_secret, uid) if webhook_secret else None,
            'voice_inbox.last_delivery_error': None,
            'voice_inbox.updated_at': datetime.now(timezone.utc),
        }
    )


def webhook_secret(uid: str, key_data: Dict[str, Any]) -> Optional[str]:
    stored = voice_inbox_config(key_data).get('webhook_secret')
    secret = encryption.decrypt(stored, uid) if isinstance(stored, str) else None
    # decrypt() hands back its input when it fails; never sign with ciphertext.
    return secret if secret and secret.startswith('whsec_') else None


def record_agent_seen(key_id: str, *, adopt_long_poll: bool = False, firestore_client: Any = None) -> None:
    """Stamp a pull request from the agent; a first wait also selects long-poll mode."""
    ref = _key_ref(key_id, firestore_client)
    patch: Dict[str, Any] = {'voice_inbox.last_seen_at': datetime.now(timezone.utc)}
    if adopt_long_poll:
        snapshot = ref.get()
        if snapshot.exists and not voice_inbox_config(snapshot.to_dict() or {}).get('mode'):
            patch['voice_inbox.mode'] = 'long_poll'
    _update_if_present(ref, patch)


def record_delivery_error(key_id: str, error: Optional[str], *, firestore_client: Any = None) -> None:
    _update_if_present(_key_ref(key_id, firestore_client), {'voice_inbox.last_delivery_error': error})


def _update_if_present(ref: Any, patch: Dict[str, Any]) -> None:
    try:
        ref.update(patch)
    except NotFound:
        # The key was revoked after this request authenticated.
        logger.info('voice inbox key no longer exists')
