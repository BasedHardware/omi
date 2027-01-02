"""Erase and verify one account's Redis keys and its fields in shared speech sums.

The account owns each whole key except for reverse lookups, which must still point to it.
For shared hashes, remove only the field written by sync_record_wait_cache for this owner.
"""

from typing import Any, Iterable

from database import redis_db, waiting_uploads
from database._client import get_firestore_client
from database.apps import APP_SUBSCRIPTION_IDS_FIELD
from database.stuck_people import owner_key
from database.sync_record_wait_cache import SPEECH_GENERATION, SPEECH_SUMS
from models.users import WebhookType

_LOOKUP_CHUNK = 500


def _account_keys(uid: str) -> list[str]:
    # Routers pass the enum, which an f-string writes as ``WebhookType.<name>``; other callers pass its value.
    webhooks = [name for kind in WebhookType for name in (str(kind), kind.value)]
    return [
        f'users:{uid}:enabled_plugins',
        f'users:{uid}:geolocation',
        f'users:{uid}:app_grants',
        f'users:{uid}:speech_profile_duration',
        f'user:{uid}:preferred_app',
        f'user:{uid}:data_protection_level',
        f'uid:{uid}:usernames',
        f'dev_webhook_dlq:{uid}',
        waiting_uploads.key_of(uid),
        *(f'users:{uid}:developer:webhook:{name}' for name in webhooks),
        *(f'users:{uid}:developer:webhook_status:{name}' for name in webhooks),
    ]


def _customer_id_keys(uid: str, app_ids: Iterable[str]) -> list[str]:
    return [f'users:{uid}:app_subs:{app_id}:customer_id' for app_id in app_ids]


def _lookups_to(uid: str, keys: list[str]) -> list[str]:
    owner = uid.encode()
    found: list[str] = []
    for start in range(0, len(keys), _LOOKUP_CHUNK):
        chunk = keys[start : start + _LOOKUP_CHUNK]
        found += [key for key, value in zip(chunk, redis_db.r.mget(chunk)) if value == owner]
    return found


def _remaining_speech_sums(uid: str, *, erase: bool) -> list[str]:
    field = owner_key(uid)
    try:
        with redis_db.r.pipeline(transaction=True) as pipe:
            if erase:
                pipe.delete(SPEECH_GENERATION)
                for key in SPEECH_SUMS:
                    pipe.hdel(key, field)
            for key in SPEECH_SUMS:
                pipe.hexists(key, field)
            found = pipe.execute()[-len(SPEECH_SUMS) :]
    except Exception:
        # Redis pipeline errors can contain the arguments, including the owner hash.
        raise RuntimeError('refused speech erasure could not be verified') from None
    return [key for key, present in zip(SPEECH_SUMS, found) if present]


def delete_account_keys(uid: str, *, bought_app_ids: Iterable[str] = (), firestore_client: Any = None) -> None:
    """Erase them. Runs before the Firestore wipe, which removes the recap and purchase ids read here.

    ``bought_app_ids`` comes from Stripe: a purchase before 2026-11-30 has no receipt, and its app may be gone.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user = client.collection('users').document(uid)
    purchases = (user.get(field_paths=[APP_SUBSCRIPTION_IDS_FIELD]).to_dict() or {}).get(APP_SUBSCRIPTION_IDS_FIELD)
    app_ids = {*redis_db.get_enabled_apps(uid), *(purchases or {}), *bought_app_ids}
    usernames = [name.decode() for name in redis_db.r.smembers(f'uid:{uid}:usernames')]
    lookups = [f'username:{name}:uid' for name in usernames]
    lookups += [f'daily-summary:{recap.id}' for recap in user.collection('daily_summaries').list_documents()]
    redis_db.r.delete(
        *_account_keys(uid),
        *_customer_id_keys(uid, app_ids),
        *_lookups_to(uid, lookups),
    )
    if _remaining_speech_sums(uid, erase=True):
        raise RuntimeError('refused speech sums remain after erasure')


def remaining_account_keys(uid: str, *, bought_app_ids: Iterable[str] = ()) -> list[str]:
    """Report remaining keys or shared hashes containing this owner without exposing the account."""
    keys = [*_account_keys(uid), *_customer_id_keys(uid, bought_app_ids)]
    pipe = redis_db.r.pipeline(transaction=False)
    for key in keys:
        pipe.exists(key)
    found = zip(keys, pipe.execute())
    names = (key.replace(uid, '{uid}').replace(owner_key(uid), '{owner_key}') for key, exists in found if exists)
    return sorted([*names, *_remaining_speech_sums(uid, erase=False)])
