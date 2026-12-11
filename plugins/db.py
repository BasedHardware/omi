import ast
import os
import threading
from datetime import datetime, timezone
from typing import List

import redis

from models import TranscriptSegment

r = redis.Redis(
    host=os.getenv('REDIS_DB_HOST'),
    port=int(os.getenv('REDIS_DB_PORT')) if os.getenv('REDIS_DB_PORT') is not None else 6379,
    username=(os.getenv('REDIS_DB_USERNAME') or '').strip() or 'default',
    password=os.getenv('REDIS_DB_PASSWORD'),
    health_check_interval=30,
)


def try_catch_decorator(func):
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except Exception as e:
            print(f'Error calling {func.__name__}', e)
            return None

    return wrapper


# **********************************************************
# ************ USER CREDENTIAL STORE ************
# **********************************************************
# Notion CRM, Zapier and Multion user credentials used to live only in Redis
# with no TTL, so a Redis flush disconnected every user. Firestore
# `plugin_user_state/{uid}` now owns them (Redis Phase 2 prerequisite,
# SCA-8460). PLUGIN_CREDENTIAL_STORE picks the path on every call:
#   redis     - kill switch: the legacy Redis-only path, unchanged.
#   dual      - default. Writes go to Firestore (transaction) then Redis, and
#               either failure fails the write, so Redis stays a complete
#               rollback copy. Reads come from Firestore; a user whose doc is
#               below PLUGIN_CREDENTIAL_STORE_EPOCH is first copied from Redis
#               inside a transaction (lazy backfill). A Firestore error falls
#               back to the Redis read.
#   firestore - Firestore only; use after scripts/backfill_plugin_credentials.py.
# Returning from `redis` to `dual` must bump PLUGIN_CREDENTIAL_STORE_EPOCH so
# every user re-copies the values written to Redis while Firestore was off.



def _log(event: str, detail: str = '') -> None:
    # One stable line per event for log-based READBACK counts; never logs uids or values.
    print(f'plugin_credential_store event={event}' + (f' detail={detail}' if detail else ''), flush=True)

CREDENTIAL_COLLECTION = 'plugin_user_state'
EPOCH_FIELD = 'redis_migration_epoch'
_SCALAR_FIELDS = (
    'notion_crm_api_key',
    'notion_database_id',
    'zapier_user_status',
    'zapier_connection_id',
    'multion_user_id',
)
_SET_FIELD = 'zapier_subscribes'
LEGACY_KEY_PREFIXES = _SCALAR_FIELDS + (_SET_FIELD,)
_MODES = ('redis', 'dual', 'firestore')


class CredentialStoreUnavailable(redis.exceptions.RedisError):
    """The durable credential store failed; callers already map RedisError to 503."""


# Mirrors backend/utils/staging_fence.py (PROD_FIRESTORE_PROJECT, PROD_NAMED_DATABASES):
# production data lives in the named `omi-uc1` database, and `(default)` is fenced.
PROD_FIRESTORE_PROJECT = 'based-hardware'
PROD_FIRESTORE_DATABASES = frozenset({'omi-uc1'})
PROD_DEFAULT_DATABASE = 'omi-uc1'

_firestore_client = None
_firestore_missing = False
_firestore_lock = threading.Lock()


def _store_mode() -> str:
    mode = (os.getenv('PLUGIN_CREDENTIAL_STORE') or 'dual').strip().lower()
    if mode in _MODES:
        return mode
    _log('unknown_mode', 'using redis')
    return 'redis'


def _store_epoch() -> int:
    try:
        return max(1, int(os.getenv('PLUGIN_CREDENTIAL_STORE_EPOCH') or 1))
    except ValueError:
        _log('invalid_epoch', 'using 1')
        return 1


def firestore_database(project: str | None) -> str:
    """The Firestore database for `project`, chosen the way backend operator clients choose it."""
    database = (os.getenv('FIRESTORE_DATABASE_ID') or '').strip()
    if project != PROD_FIRESTORE_PROJECT or os.getenv('FIRESTORE_EMULATOR_HOST'):
        return database or '(default)'
    selected = database or PROD_DEFAULT_DATABASE
    if selected not in PROD_FIRESTORE_DATABASES:
        raise ValueError(f'FIRESTORE_DATABASE_ID must be one of {sorted(PROD_FIRESTORE_DATABASES)} in {project}')
    return selected


def _get_firestore():
    """Return the process Firestore client, or None when this host has no Google credentials."""
    global _firestore_client, _firestore_missing
    if _firestore_client is not None or _firestore_missing:
        return _firestore_client
    with _firestore_lock:
        if _firestore_client is None and not _firestore_missing:
            try:
                import google.auth
                from google.auth.exceptions import DefaultCredentialsError
                from google.cloud import firestore
            except ImportError:
                _firestore_missing = True
                _log('degraded', 'firestore library missing')
                return None
            try:
                credentials, project = google.auth.default()
            except DefaultCredentialsError as e:
                # Local development without ADC; production always has it.
                _firestore_missing = True
                _log('degraded', f'no firestore credentials {type(e).__name__}')
                return None
            # A bad database selector raises (not cached): reads fall back, writes fail closed.
            database = firestore_database(project)
            _firestore_client = firestore.Client(project=project, credentials=credentials, database=database)
    return _firestore_client


def _run_transaction(client, fn):
    from google.cloud import firestore

    return firestore.transactional(fn)(client.transaction())


def _credential_doc(client, uid: str):
    return client.collection(CREDENTIAL_COLLECTION).document(uid)


def _text(value) -> str | None:
    if value is None:
        return None
    return value.decode('utf-8') if isinstance(value, bytes) else str(value)


def _redis_snapshot(uid: str) -> dict:
    """Every legacy Redis value for this user. Absent keys are left out."""
    values = r.mget(*[f'{field}:{uid}' for field in _SCALAR_FIELDS])
    snapshot = {field: _text(value) for field, value in zip(_SCALAR_FIELDS, values) if value is not None}
    members = r.smembers(f'{_SET_FIELD}:{uid}')
    # SREM of the last hook deletes the key, so an empty set is indistinguishable
    # from a flush by itself. While Redis still holds any credential for this user
    # it is complete (dual writes mirror every change), so its set is taken as-is,
    # including empty; with no credential at all (a flush) Firestore keeps its list.
    if members or snapshot:
        snapshot[_SET_FIELD] = sorted(_text(member) for member in members)
    return snapshot


def _migrated_state(transaction, ref, uid: str) -> tuple[dict, bool]:
    """Read the doc in `transaction`; below the epoch, copy present Redis values over it.

    A missing Redis key never clears a Firestore field, so a flushed Redis cannot
    erase Firestore. Writers call this inside their own transaction, so a racing
    lazy migration retries and sees the stamped epoch instead of overwriting.
    """
    snapshot = ref.get(transaction=transaction)
    state = (snapshot.to_dict() or {}) if snapshot.exists else {}
    epoch = _store_epoch()
    if int(state.get(EPOCH_FIELD) or 0) >= epoch:
        return state, False
    state.update(_redis_snapshot(uid))
    state[EPOCH_FIELD] = epoch
    return state, True


def _stamp(state: dict) -> dict:
    state['updated_at'] = datetime.now(timezone.utc)
    return state


def migrate_user_credentials(uid: str) -> bool:
    """Copy one user's Redis credentials into Firestore if below the epoch. True when it wrote."""
    client = _get_firestore()
    if client is None:
        raise CredentialStoreUnavailable('firestore is not configured')
    ref = _credential_doc(client, uid)

    def migrate(transaction):
        state, changed = _migrated_state(transaction, ref, uid)
        if changed:
            transaction.set(ref, _stamp(state))
        return changed

    try:
        return _run_transaction(client, migrate)
    except redis.exceptions.RedisError:
        raise
    except Exception as e:
        raise CredentialStoreUnavailable(f'firestore migration failed: {type(e).__name__}') from None


def _load_state(uid: str, fail_closed: bool = False) -> dict | None:
    """Firestore state for `uid`, or None when the caller must use the legacy Redis read.

    `fail_closed` callers (Zapier authorization) never fall back to Redis on a
    Firestore error: a revoke may have committed to Firestore without its mirror.
    """
    mode = _store_mode()
    if mode == 'redis':
        return None
    try:
        client = _get_firestore()
        if client is None:
            if mode == 'firestore':
                raise CredentialStoreUnavailable('firestore is not configured')
            return None
        ref = _credential_doc(client, uid)
        snapshot = ref.get()
        state = (snapshot.to_dict() or {}) if snapshot.exists else {}
        if mode == 'firestore' or int(state.get(EPOCH_FIELD) or 0) >= _store_epoch():
            return state

        def migrate(transaction):
            fresh, changed = _migrated_state(transaction, ref, uid)
            if changed:
                transaction.set(ref, _stamp(fresh))
            return fresh

        state = _run_transaction(client, migrate)
        _log('migrate')
        return state
    except redis.exceptions.RedisError:
        raise
    except Exception as e:
        if mode == 'firestore' or fail_closed:
            _log('read_error', type(e).__name__)
            raise CredentialStoreUnavailable(f'firestore read failed: {type(e).__name__}') from None
        _log('fallback_read', type(e).__name__)
        return None


def _write_state(uid: str, mutate, legacy_write, mirror) -> bool:
    """Apply `mutate(state)` (False aborts) in a Firestore transaction, then `mirror()` to Redis in dual mode."""
    mode = _store_mode()
    if mode == 'redis':
        return legacy_write()
    try:
        client = _get_firestore()
    except Exception as e:
        _log('write_error', type(e).__name__)
        raise CredentialStoreUnavailable(f'firestore client failed: {type(e).__name__}') from None
    if client is None:
        if mode == 'firestore':
            raise CredentialStoreUnavailable('firestore is not configured')
        return legacy_write()
    ref = _credential_doc(client, uid)

    def write(transaction):
        if mode == 'dual':
            state, _ = _migrated_state(transaction, ref, uid)
        else:
            snapshot = ref.get(transaction=transaction)
            state = (snapshot.to_dict() or {}) if snapshot.exists else {}
        if mutate(state) is False:
            return False
        transaction.set(ref, _stamp(state))
        return True

    try:
        written = _run_transaction(client, write)
    except redis.exceptions.RedisError:
        raise
    except Exception as e:
        _log('write_error', type(e).__name__)
        raise CredentialStoreUnavailable(f'firestore write failed: {type(e).__name__}') from None
    if written and mode == 'dual':
        mirror()
    return written


def _get_scalar(uid: str, field: str, fail_closed: bool = False) -> str | None:
    state = _load_state(uid, fail_closed)
    if state is None:
        return _text(r.get(f'{field}:{uid}'))
    return _text(state.get(field))


def _set_scalar(uid: str, field: str, value: str) -> None:
    def mutate(state):
        state[field] = value

    def legacy():
        r.set(f'{field}:{uid}', value)
        return True

    _write_state(uid, mutate, legacy, legacy)


# **********************************************************
# ************ BASIC AUTH PLUGIN (NOTION) UTILS ************
# **********************************************************
def store_notion_crm_api_key(uid: str, api_key: str):
    _set_scalar(uid, 'notion_crm_api_key', api_key)


def store_notion_database_id(uid: str, database_id: str):
    _set_scalar(uid, 'notion_database_id', database_id)


def get_notion_crm_api_key(uid: str) -> str:
    return _get_scalar(uid, 'notion_crm_api_key')


def get_notion_database_id(uid: str) -> str:
    return _get_scalar(uid, 'notion_database_id')


# **********************************************************
# ************ ZAPIER UTILS ************
# **********************************************************
def _encoded(value) -> bytes | None:
    if value is None:
        return None
    return value if isinstance(value, bytes) else str(value).encode('utf-8')


def get_zapier_connection(uid: str) -> tuple[bytes | None, bytes | None]:
    state = _load_state(uid, fail_closed=True)
    if state is None:
        status, slot = r.mget(f'zapier_user_status:{uid}', f'zapier_connection_id:{uid}')
        return status, slot
    return _encoded(state.get('zapier_user_status')), _encoded(state.get('zapier_connection_id'))


def _store_zapier_connection_redis(uid: str, status: str, slot: str, expected: tuple) -> bool:
    keys = (f'zapier_user_status:{uid}', f'zapier_connection_id:{uid}')
    with r.pipeline() as transaction:
        try:
            transaction.watch(*keys)
            if tuple(transaction.mget(*keys)) != expected:
                return False
            transaction.multi()
            transaction.mset(dict(zip(keys, (status, slot))))
            transaction.execute()
            return True
        except redis.WatchError:
            return False


def store_zapier_connection(uid: str, status: str, slot: str, expected: tuple) -> bool:
    """Replace the status and credential together if the setup exchange is still current."""
    expected = tuple(_encoded(value) for value in expected)

    def mutate(state):
        current = (_encoded(state.get('zapier_user_status')), _encoded(state.get('zapier_connection_id')))
        if current != expected:
            return False
        state['zapier_user_status'] = status
        state['zapier_connection_id'] = slot

    def mirror():
        r.mset({f'zapier_user_status:{uid}': status, f'zapier_connection_id:{uid}': slot})

    return _write_state(uid, mutate, lambda: _store_zapier_connection_redis(uid, status, slot, expected), mirror)


def get_zapier_user_status(uid: str) -> str | None:
    return _get_scalar(uid, 'zapier_user_status', fail_closed=True)


def get_zapier_subscribes(uid: str):
    state = _load_state(uid)
    if state is None:
        return r.smembers(f'zapier_subscribes:{uid}')
    return set(state.get(_SET_FIELD) or [])


def store_zapier_subscribes(uid: str, target_url: str):
    def mutate(state):
        members = list(state.get(_SET_FIELD) or [])
        if target_url not in members:
            members.append(target_url)
        state[_SET_FIELD] = members

    def legacy():
        r.sadd(f'zapier_subscribes:{uid}', target_url)
        return True

    _write_state(uid, mutate, legacy, legacy)


def remove_zapier_subscribes(uid: str, target_url: str):
    def mutate(state):
        state[_SET_FIELD] = [member for member in (state.get(_SET_FIELD) or []) if member != target_url]

    def legacy():
        r.srem(f'zapier_subscribes:{uid}', target_url)
        return True

    _write_state(uid, mutate, legacy, legacy)


# **********************************************************
# ************ MULTION UTILS ************
# **********************************************************


def store_multion_user_id(uid: str, user_id: str):
    _set_scalar(uid, 'multion_user_id', user_id)


def get_multion_user_id(uid: str) -> str:
    return _get_scalar(uid, 'multion_user_id')


# *******************************************************
# ************ MENTOR PLUGIN UTILS ***********
# *******************************************************


def get_upsert_segment_to_transcript_plugin(
    plugin_id: str, session_id: str, new_segments: list[TranscriptSegment]
) -> List[dict]:
    key = f'plugin:{plugin_id}:session:{session_id}:transcript_segments'
    raw = r.get(key)
    if not raw:
        segments = []
    else:
        if isinstance(raw, bytes):
            raw = raw.decode('utf-8')
        try:
            parsed = ast.literal_eval(raw)
            if isinstance(parsed, list):
                segments = [
                    elem for elem in parsed
                    if isinstance(elem, dict) and all(k in elem for k in ('text', 'speaker', 'is_user', 'start', 'end'))
                ]
            else:
                segments = []
        except (ValueError, SyntaxError):
            segments = []

    segments.extend([segment.dict() for segment in new_segments])

    # keep 1000
    if len(segments) > 1000:
        segments = segments[-1000:]

    r.set(key, str(segments))

    # expire 5m
    r.expire(key, 60 * 5)

    valid_result = []
    for segment in segments:
        try:
            valid_result.append(TranscriptSegment(**segment))
        except Exception:
            continue
    return valid_result
