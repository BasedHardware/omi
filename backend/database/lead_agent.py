"""The user's Lead Agent and each MCP API key's voice inbox configuration.

``users/{uid}.lead_agent_key_id`` names the MCP API key that receives pendant prompts, or a hosted agent
(``agent:chatgpt``, ``database/button_agents.py``). ``lead_agent_chosen`` is false when Omi picked it as that
agent was set up. A row without the field keeps the button like a choice, but it is no yes to chat requests.
``agent_requests_agreed`` lists the agents the person let Omi pass chat requests on to, the newest yes first.
``mcp_api_keys/{key_id}.voice_inbox`` holds how that agent listens. The webhook signing
secret is encrypted with the owner's key and never leaves this module through a summary.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Literal, NamedTuple, Optional, Sequence

from google.api_core.exceptions import NotFound
from google.cloud.firestore_v1 import FieldFilter

import database.button_agents as button_agents_db
from config.mcp_agents import button_agent_for_id, is_same_app_agent, key_supports_voice_inbox
from database._client import get_firestore_client
from database.live_account_writes import change_user_row, merge_user_row
from utils import encryption

logger = logging.getLogger(__name__)

LISTENING_WINDOW = timedelta(seconds=90)
# An agent may poll every few seconds, so its stamp is refreshed only when it is older than this.
SEEN_STAMP_INTERVAL = timedelta(seconds=30)
_CHOICE_FIELDS = ('lead_agent_key_id', 'lead_agent_chosen', 'lead_agent_set_at')
_POINTER_FIELDS = (*_CHOICE_FIELDS, 'agent_requests_agreed')


class StoredLeadAgent(NamedTuple):
    agent_id: Optional[str]
    works: bool
    chosen: bool


class RequestConsent(NamedTuple):
    """To whom Omi may pass a chat request on without asking first."""

    lead_chosen: bool
    agreed: List[str]
    # The person chose Omi itself for the button.
    chose_omi: bool
    # Which choice for the button this is. Choosing the same agent again is a new one.
    choice: str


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


def _read_pointer(uid: str, firestore_client: Any) -> Dict[str, Any]:
    snapshot = _user_ref(uid, firestore_client).get(list(_POINTER_FIELDS))
    return (snapshot.to_dict() or {}) if snapshot.exists else {}


def stored_lead_agent_id(uid: str, *, firestore_client: Any = None) -> Optional[str]:
    agent_id = _read_pointer(uid, firestore_client).get('lead_agent_key_id')
    return agent_id if isinstance(agent_id, str) and agent_id else None


def read_request_consent(uid: str, *, firestore_client: Any = None) -> RequestConsent:
    return _request_consent(_read_pointer(uid, firestore_client))


def _request_consent(row: Dict[str, Any]) -> RequestConsent:
    has_lead, chosen = bool(row.get('lead_agent_key_id')), row.get('lead_agent_chosen')
    chose_omi = 'lead_agent_key_id' in row and not has_lead and chosen is not False
    choice = '|'.join(str(row.get(field)) for field in _CHOICE_FIELDS)
    # Agents could take the button before the field existed, so a row without it does not name the person's choice.
    return RequestConsent(has_lead and chosen is True, row.get('agent_requests_agreed') or [], chose_omi, choice)


def _choose(key_id: Optional[str], chosen: bool) -> Dict[str, Any]:
    return {'lead_agent_key_id': key_id, 'lead_agent_chosen': chosen, 'lead_agent_set_at': datetime.now(timezone.utc)}


def agree_to_requests(uid: str, agent_id: str, *, choice: str, firestore_client: Any = None) -> bool:
    """Remember the person's yes for this agent. True when that gave it the button, which Omi had until now.

    ``choice`` is the choice for the button when they were asked. After any later one the yes changes nothing.
    """
    took_button, chosen = False, _choose(agent_id, True)

    def agree(row: Dict[str, Any]) -> Dict[str, Any]:
        nonlocal took_button
        consent = _request_consent(row)
        if took_button and row.get('lead_agent_set_at') == chosen['lead_agent_set_at']:
            return {}  # The first try was saved, although it looked like it failed.
        took_button = consent.chose_omi and consent.choice == choice
        if took_button:
            return chosen
        if consent.choice != choice or consent.agreed[:1] == [agent_id]:
            return {}
        return {'agent_requests_agreed': [agent_id, *(other for other in consent.agreed if other != agent_id)]}

    _save_agreed(uid, agree, firestore_client)
    return took_button


def withdraw_request_consent(
    uid: str, agent_id: str, *, button_to_omi: bool = False, firestore_client: Any = None
) -> None:
    """The person disconnected this agent: Omi asks again before it gets a chat request.

    ``button_to_omi`` also takes back the button that a yes gave it just now.
    """

    def withdraw(row: Dict[str, Any]) -> Dict[str, Any]:
        agreed = _request_consent(row).agreed
        patch: Dict[str, Any] = {}
        if agent_id in agreed:
            patch['agent_requests_agreed'] = [other for other in agreed if other != agent_id]
        if row.get('lead_agent_key_id') == agent_id:
            patch.update(_choose(None, True) if button_to_omi else {'lead_agent_chosen': False})
        return patch

    _save_agreed(uid, withdraw, firestore_client)


def _save_agreed(uid: str, change: Callable[[Dict[str, Any]], Dict[str, Any]], firestore_client: Any) -> None:
    change_user_row(uid, change, client=firestore_client or get_firestore_client())


def get_listening_key(uid: str, key_id: str, *, firestore_client: Any = None) -> Optional[Dict[str, Any]]:
    """The user's key document with its ``id``, or None when that key's agent cannot receive prompts."""
    key_data = get_owned_key(uid, key_id, firestore_client=firestore_client)
    if key_data is None or not key_supports_voice_inbox(key_data.get('name')):
        return None
    return {**key_data, 'id': key_id}


def find_listening_keys(uid: str, *, firestore_client: Any = None) -> List[Dict[str, Any]]:
    """The keys whose agent has a webhook or asked for prompts just now, newest first."""
    client = firestore_client or get_firestore_client()
    rows = client.collection('mcp_api_keys').where(filter=FieldFilter('user_id', '==', uid)).stream()
    keys = [{**(row.to_dict() or {}), 'id': row.id} for row in rows]
    listening = [
        key
        for key in keys
        if key_supports_voice_inbox(key.get('name')) and (voice_inbox_summary(key) or {}).get('listening')
    ]
    return sorted(listening, key=lambda key: key['created_at'], reverse=True)


def list_event_keys(uid: str, event: str, *, firestore_client: Any = None) -> List[Dict[str, Any]]:
    """The user's keys, with their ``id``, whose agents asked for ``event`` and have a way to get it."""
    client = firestore_client or get_firestore_client()
    rows = client.collection('mcp_api_keys').where(filter=FieldFilter('user_id', '==', uid)).stream()
    keys = [{**(row.to_dict() or {}), 'id': row.id} for row in rows]
    return [key for key in keys if event in event_names(key) and voice_inbox_config(key).get('mode')]


def event_names(key_data: Dict[str, Any]) -> List[str]:
    names = voice_inbox_config(key_data).get('events')
    return [name for name in names if isinstance(name, str)] if isinstance(names, list) else []


def save_event_names(key_id: str, events: Sequence[str], *, firestore_client: Any = None) -> None:
    """Raises NotFound when the key is gone."""
    _key_ref(key_id, firestore_client).update({'voice_inbox.events': list(events)})


def set_lead_agent_key_id(
    uid: str, key_id: Optional[str], *, chosen: bool = True, firestore_client: Any = None
) -> None:
    client = firestore_client if firestore_client is not None else get_firestore_client()
    row = _choose(key_id, chosen)
    if key_id is None:
        row['agent_requests_agreed'] = []  # The person wants Omi to answer, so an earlier yes ends.
    merge_user_row(uid, row, client=client)


def rotate_lead_agent_key(
    uid: str,
    old_key_id: str,
    new_key_id: str,
    *,
    firestore_client: Any = None,
) -> bool:
    """Atomically move ``lead_agent_key_id`` from ``old_key_id`` to ``new_key_id``.

    Returns True only when the stored pointer still named ``old_key_id`` and
    ``new_key_id`` still exists for ``uid``. Preserves ``lead_agent_chosen``
    verbatim: a legacy row without the field stays without it instead of
    promoting non-consent into explicit consent.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    if get_owned_key(uid, new_key_id, firestore_client=client) is None:
        return False
    moved = False

    def rotate(row: Dict[str, Any]) -> Dict[str, Any]:
        nonlocal moved
        moved = False
        if row.get('lead_agent_key_id') != old_key_id:
            return {}
        if get_owned_key(uid, new_key_id, firestore_client=client) is None:
            return {}
        patch: Dict[str, Any] = {
            'lead_agent_key_id': new_key_id,
            'lead_agent_set_at': datetime.now(timezone.utc),
        }
        if 'lead_agent_chosen' in row:
            patch['lead_agent_chosen'] = row['lead_agent_chosen']
        moved = True
        return patch

    _save_agreed(uid, rotate, client)
    return moved


def read_stored_lead_agent(uid: str, *, firestore_client: Any = None) -> StoredLeadAgent:
    """The stored Lead Agent, whether it is set up to receive prompts, and whether the person chose it.

    The id is returned even when its key was deleted: deleting a key leaves the pointer, so the
    next Lead Agent can take over the prompts still pending for it.
    """
    pointer = _read_pointer(uid, firestore_client)
    agent_id = pointer.get('lead_agent_key_id')
    if not isinstance(agent_id, str) or not agent_id:
        return StoredLeadAgent(None, False, False)
    hosted = button_agent_for_id(agent_id)
    if hosted:
        works = button_agents_db.find_receiver(uid, hosted, firestore_client=firestore_client) is not None
    else:
        key_data = get_listening_key(uid, agent_id, firestore_client=firestore_client)
        works = voice_inbox_config(key_data or {}).get('mode') in ('webhook', 'long_poll')
    return StoredLeadAgent(agent_id, works, pointer.get('lead_agent_chosen') is not False)


def _is_replacement_key(uid: str, old_id: str, new_id: str, firestore_client: Any) -> bool:
    """Whether ``new_id`` is a newer key that the app made for the agent holding ``old_id``."""
    old = get_owned_key(uid, old_id, firestore_client=firestore_client)
    new = get_owned_key(uid, new_id, firestore_client=firestore_client)
    if not old or not new or not is_same_app_agent(old.get('name'), new.get('name')):
        return False
    old_made, new_made = old.get('created_at'), new.get('created_at')
    return isinstance(old_made, datetime) and isinstance(new_made, datetime) and new_made > old_made


def switch_lead_agent(
    uid: str, agent_id: str, *, keep: Optional[Literal['working', 'chosen']] = None, firestore_client: Any = None
) -> Optional[str]:
    """Make ``agent_id`` the Lead Agent. Without ``keep`` this is the person's own choice.

    ``keep='chosen'`` leaves a different working one that the person chose, ``keep='working'`` any working one.
    Either way a newer key of the same agent takes over from its old key, and the person's choice stays theirs.
    Returns the replaced agent when its pending prompts must move: it could not receive them, or this is its new key.
    """
    old = read_stored_lead_agent(uid, firestore_client=firestore_client)
    if keep and old.agent_id == agent_id:
        return None
    rotated = bool(
        keep and old.agent_id and old.works and _is_replacement_key(uid, old.agent_id, agent_id, firestore_client)
    )
    if keep and old.works and not rotated and (keep == 'working' or old.chosen):
        return None
    chosen = old.chosen if rotated else keep is None
    set_lead_agent_key_id(uid, agent_id, chosen=chosen, firestore_client=firestore_client)
    if old.agent_id == agent_id or (old.works and not rotated):
        return None
    return old.agent_id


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
    now = datetime.now(timezone.utc)
    patch: Dict[str, Any] = {'voice_inbox.last_seen_at': now}
    if adopt_long_poll:
        snapshot = ref.get()
        config = voice_inbox_config(snapshot.to_dict() or {}) if snapshot.exists else {}
        seen_at = config.get('last_seen_at')
        if config.get('mode') and isinstance(seen_at, datetime) and now - seen_at < SEEN_STAMP_INTERVAL:
            return
        if snapshot.exists and not config.get('mode'):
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
