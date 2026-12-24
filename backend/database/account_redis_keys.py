"""One account's Redis keys that have no expiry: the account wipe erases them and its recheck looks for them.

Their writers are in ``redis_db.py``. Keys with an expiry are left to it. Every key here is either named
after the account or, for the two lookups named after something else, holds the account id as its value and
is erased only while it still does.
"""

from typing import Any

from database import redis_db
from database._client import get_firestore_client
from database.apps import APP_SUBSCRIPTION_IDS_FIELD, get_public_approved_apps_cached_db
from models.users import WebhookType

_LOOKUP_CHUNK = 500


def _account_keys(uid: str) -> list[str]:
    # Routers pass the enum, which an f-string writes as ``WebhookType.<name>``; other callers pass its value.
    webhooks = [name for kind in WebhookType for name in (str(kind), kind.value)]
    return [
        f'users:{uid}:enabled_plugins',
        f'users:{uid}:speech_profile_duration',
        f'user:{uid}:preferred_app',
        f'user:{uid}:data_protection_level',
        f'uid:{uid}:usernames',
        *(f'users:{uid}:developer:webhook:{name}' for name in webhooks),
        *(f'users:{uid}:developer:webhook_status:{name}' for name in webhooks),
    ]


def _lookups_to(uid: str, keys: list[str]) -> list[str]:
    owner = uid.encode()
    found: list[str] = []
    for start in range(0, len(keys), _LOOKUP_CHUNK):
        chunk = keys[start : start + _LOOKUP_CHUNK]
        found += [key for key, value in zip(chunk, redis_db.r.mget(chunk)) if value == owner]
    return found


def delete_account_keys(uid: str, *, firestore_client: Any = None) -> None:
    """Erase them. Runs before the Firestore wipe, which removes the recap and purchase ids read here."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user = client.collection('users').document(uid)
    purchases = (user.get(field_paths=[APP_SUBSCRIPTION_IDS_FIELD]).to_dict() or {}).get(APP_SUBSCRIPTION_IDS_FIELD)
    # Purchases before 2026-11-30 have no receipt, so ask for every app the account could have bought.
    app_ids = {*redis_db.get_enabled_apps(uid), *(purchases or {})}
    app_ids.update(app['id'] for app in get_public_approved_apps_cached_db() if app.get('id'))
    usernames = [name.decode() for name in redis_db.r.smembers(f'uid:{uid}:usernames')]
    lookups = [f'username:{name}:uid' for name in usernames]
    lookups += [f'daily-summary:{recap.id}' for recap in user.collection('daily_summaries').list_documents()]
    redis_db.r.delete(
        *_account_keys(uid),
        *(f'users:{uid}:app_subs:{app_id}:customer_id' for app_id in app_ids),
        *_lookups_to(uid, lookups),
    )


def remaining_account_keys(uid: str) -> list[str]:
    """The keys named after the account alone that exist, with the account id left out of the names."""
    keys = _account_keys(uid)
    pipe = redis_db.r.pipeline(transaction=False)
    for key in keys:
        pipe.exists(key)
    return sorted(key.replace(uid, '{uid}') for key, exists in zip(keys, pipe.execute()) if exists)
