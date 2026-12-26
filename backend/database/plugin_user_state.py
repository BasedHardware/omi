"""Plugins-service user credentials: account erasure and portability export.

The Cloud Run ``plugins`` service (``plugins/db.py``) keeps Notion CRM, Zapier
and Multion state per user. It used to live only in Redis under
``{field}:{uid}``; SCA-8460 makes Firestore ``plugin_user_state/{uid}`` the
durable owner and keeps Redis as a mirror stamped by
``plugin_credential_rev:{uid}``. Both copies sit outside ``users/{uid}``, so
account deletion and DSAR export name them here. The plugins service shares
the backend's Redis (the same ``REDIS_DB_HOST`` secret) and, in production,
its Firestore database.
"""

from typing import Any

from database import redis_db
from database._client import get_data_plane_firestore_client

COLLECTION = 'plugin_user_state'
SCALAR_FIELDS = (
    'notion_crm_api_key',
    'notion_database_id',
    'zapier_user_status',
    'zapier_connection_id',
    'multion_user_id',
)
SET_FIELD = 'zapier_subscribes'
# What the plugins service remembers about deliveries, in Redis only.
DELIVERY_RECORDS = ('notion_crm_refused', 'notion_crm_skipped', 'notion_crm_deliveries', 'zapier_delivered')
MIRROR_REV_PREFIX = 'plugin_credential_rev'
# Values that authorize a third party on the user's behalf: exported as present, never in clear.
_SECRET_FIELDS = frozenset({'notion_crm_api_key', SET_FIELD})
REDACTED = '[redacted credential]'


def legacy_redis_keys(uid: str) -> list[str]:
    return [f'{field}:{uid}' for field in (*SCALAR_FIELDS, SET_FIELD, MIRROR_REV_PREFIX)]


def purge_plugin_user_state(uid: str, data_plane: Any) -> None:
    """Erase both copies. Errors propagate so the account wipe retries."""
    # Redis first: in dual mode the plugins service adopts Redis-only values
    # into a missing Firestore doc, which would resurrect it.
    # Each disable atomically settles a counted install and removes its retry key
    # from enabled_plugins. Never bulk-delete that index ahead of settlement.
    for app_id in redis_db.get_enabled_apps(uid):
        redis_db.disable_app(uid, app_id)
    redis_db.r.delete(*legacy_redis_keys(uid), *(f'{record}:{uid}' for record in DELIVERY_RECORDS))
    data_plane.collection(COLLECTION).document(uid).delete()


def _text(value: bytes | str) -> str:
    return value.decode('utf-8') if isinstance(value, bytes) else value


def _redis_state(uid: str) -> dict:
    # Portability exports may run outside an HTTP request (notably operator
    # DSAR exports), so select the bounded client explicitly in both paths.
    with redis_db.bounded_redis():
        client = redis_db.request_deadline_redis_client()
        values = client.mget([f'{field}:{uid}' for field in SCALAR_FIELDS])
        hooks = client.smembers(f'{SET_FIELD}:{uid}')
    state: dict[str, Any] = {field: _text(value) for field, value in zip(SCALAR_FIELDS, values) if value is not None}
    if hooks:
        state[SET_FIELD] = sorted(_text(hook) for hook in hooks)
    return state


def export_plugin_user_state(uid: str, data_plane: Any = None) -> dict:
    """The user's plugin connections; Firestore wins per field, Redis fills pre-backfill gaps."""
    data_plane = data_plane if data_plane is not None else get_data_plane_firestore_client()
    snapshot = data_plane.collection(COLLECTION).document(uid).get()
    stored = (snapshot.to_dict() or {}) if snapshot.exists else {}
    state = _redis_state(uid)
    for field in (*SCALAR_FIELDS, SET_FIELD):
        if stored.get(field) is not None:
            state[field] = stored[field]
    exported = {}
    for field in (*SCALAR_FIELDS, SET_FIELD):
        value = state.get(field)
        if value is None or (field == SET_FIELD and not value):
            continue
        if field in _SECRET_FIELDS:
            exported[field] = [REDACTED] * len(value) if field == SET_FIELD else REDACTED
        else:
            exported[field] = value
    return exported
