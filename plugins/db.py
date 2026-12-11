import ast
import hashlib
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
#   dual      - default. Firestore is authoritative and Redis is a mirror kept
#               reconcilable in both directions:
#               * every Firestore change bumps the doc's `rev`; the Redis mirror
#                 is written by one Lua script that refuses an older rev
#                 (reversed mirror completion) and refuses if Redis changed
#                 since the writer read it (a racing legacy write);
#               * the mirror stamps `plugin_credential_rev:{uid}` with the rev
#                 and a digest per field, so a Redis-only write made after it
#                 (an old revision draining, or a `redis` kill-switch window)
#                 is detected field by field and adopted into Firestore on the
#                 next read or write, Zapier revokes included;
#               * a Firestore error falls back to Redis for reads, except
#                 Zapier authorization, which fails closed.
#   firestore - Firestore only, once no Redis-only writer remains and
#               scripts/backfill_plugin_credentials.py --apply has run.
# Switching to `redis` needs a clean mirror first:
#   backfill_plugin_credentials.py --repair-mirror, then --check-mirror == 0 stale.

CREDENTIAL_COLLECTION = 'plugin_user_state'
REV_FIELD = 'rev'
MIRROR_REV_PREFIX = 'plugin_credential_rev'
_SCALAR_FIELDS = (
    'notion_crm_api_key',
    'notion_database_id',
    'zapier_user_status',
    'zapier_connection_id',
    'multion_user_id',
)
_SET_FIELD = 'zapier_subscribes'
LEGACY_KEY_PREFIXES = _SCALAR_FIELDS + (_SET_FIELD,)
_FIELDS = LEGACY_KEY_PREFIXES
_MODES = ('redis', 'dual', 'firestore')
_SYNC_ATTEMPTS = 3

# Mirror Firestore state into Redis atomically.
# KEYS: 5 scalar keys, the hook set key, the rev stamp key.
# ARGV: rev, stamp, base hook count, 5 base scalars, base hooks..., 5 new scalars, new hooks...
# Scalars are '+<value>' or '-' (absent). Returns 1 written, 0 already newer, -1 Redis changed since read.
_MIRROR_LUA = """
local n = 5
local rev = tonumber(ARGV[1])
local cur = redis.call('GET', KEYS[n + 2])
if cur then
  local sep = string.find(cur, ':', 1, true)
  if sep and tonumber(string.sub(cur, 1, sep - 1)) >= rev then
    return 0
  end
end
local i = 4
for k = 1, n do
  local v = redis.call('GET', KEYS[k])
  local have = '-'
  if v then
    have = '+' .. v
  end
  if have ~= ARGV[i] then
    return -1
  end
  i = i + 1
end
local nbase = tonumber(ARGV[3])
local members = redis.call('SMEMBERS', KEYS[n + 1])
if #members ~= nbase then
  return -1
end
local present = {}
for _, m in ipairs(members) do
  present[m] = true
end
for k = 1, nbase do
  if not present[ARGV[i]] then
    return -1
  end
  i = i + 1
end
for k = 1, n do
  local v = ARGV[i]
  if v == '-' then
    redis.call('DEL', KEYS[k])
  else
    redis.call('SET', KEYS[k], string.sub(v, 2))
  end
  i = i + 1
end
redis.call('DEL', KEYS[n + 1])
while i <= #ARGV do
  redis.call('SADD', KEYS[n + 1], ARGV[i])
  i = i + 1
end
redis.call('SET', KEYS[n + 2], ARGV[2])
return 1
"""


class CredentialStoreUnavailable(redis.exceptions.RedisError):
    """The durable credential store failed; callers already map RedisError to 503."""


def _log(event: str, detail: str = '') -> None:
    # One stable line per event for log-based READBACK counts; never logs uids or values.
    print(f'plugin_credential_store event={event}' + (f' detail={detail}' if detail else ''), flush=True)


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


def _bytes(value) -> bytes | None:
    if value is None:
        return None
    return value if isinstance(value, bytes) else str(value).encode('utf-8')


def _field_digest(value) -> str:
    """Digest of one field's canonical bytes: b'-' absent, b'+'+value scalar, sorted hooks."""
    if isinstance(value, list):
        raw = b'\x1f'.join([b'*'] + sorted(_bytes(m) for m in value))
    else:
        raw = b'-' if value is None else b'+' + _bytes(value)
    return hashlib.sha1(raw).hexdigest()[:16]


class _RedisView:
    """One user's legacy Redis values plus the stamp the last dual mirror left."""

    def __init__(self, scalars: list, members: list, stamp):
        self.values = dict(zip(_SCALAR_FIELDS, scalars))
        self.values[_SET_FIELD] = members
        self.stamp_rev = 0
        self.stamp_digests = None
        stamp = _text(stamp)
        if stamp:
            rev, _, digests = stamp.partition(':')
            self.stamp_rev = int(rev)
            self.stamp_digests = digests.split(',')

    @property
    def has_values(self) -> bool:
        return any(self.values[f] is not None for f in _SCALAR_FIELDS) or bool(self.values[_SET_FIELD])

    def changed_fields(self, firestore_rev: int = 0, since: '_RedisView | None' = None) -> list:
        """Fields a Redis-only (legacy) writer changed after the last mirror.

        `since` is the view this process read before a mirror conflict: anything
        that differs from it was written after that read, so it is newer.
        """
        if self.stamp_digests is None:
            if firestore_rev > 0:
                # Firestore was written but its first mirror never landed: Redis
                # holds older, pre-migration values (a failed revoke mirror must
                # not be undone), so Firestore wins and the mirror is repaired,
                # except for fields changed after our own last read.
                if since is None:
                    return []
                return [f for f in _FIELDS if _field_digest(self.values[f]) != _field_digest(since.values[f])]
            # Never migrated: copy what is present only, so a flushed Redis can
            # never erase Firestore.
            present = [f for f in _SCALAR_FIELDS if self.values[f] is not None]
            return present + ([_SET_FIELD] if self.values[_SET_FIELD] else [])
        return [
            field
            for field, digest in zip(_FIELDS, self.stamp_digests)
            if _field_digest(self.values[field]) != digest
        ]


def _redis_view(uid: str) -> _RedisView:
    keys = [f'{field}:{uid}' for field in _SCALAR_FIELDS] + [f'{MIRROR_REV_PREFIX}:{uid}']
    values = r.mget(*keys)
    members = sorted(_bytes(m) for m in (r.smembers(f'{_SET_FIELD}:{uid}') or ()))
    return _RedisView([_bytes(v) for v in values[:-1]], members, values[-1])


def _adopt(state: dict, view: _RedisView, fields: list) -> None:
    for field in fields:
        value = view.values[field]
        if field == _SET_FIELD:
            state[field] = sorted(_text(m) for m in value)
        elif value is None:
            state.pop(field, None)
        else:
            state[field] = _text(value)


def _state_value(state: dict, field: str):
    if field == _SET_FIELD:
        return sorted(_bytes(m) for m in (state.get(field) or []))
    return _bytes(state.get(field))


def _scalar_arg(value) -> bytes:
    return b'-' if value is None else b'+' + value


def _mirror(uid: str, rev: int, view: _RedisView, state: dict) -> int:
    new = {field: _state_value(state, field) for field in _FIELDS}
    stamp = f'{rev}:' + ','.join(_field_digest(new[f]) for f in _FIELDS)
    keys = [f'{field}:{uid}' for field in _SCALAR_FIELDS] + [f'{_SET_FIELD}:{uid}', f'{MIRROR_REV_PREFIX}:{uid}']
    args = [str(rev), stamp, str(len(view.values[_SET_FIELD]))]
    args += [_scalar_arg(view.values[f]) for f in _SCALAR_FIELDS] + list(view.values[_SET_FIELD])
    args += [_scalar_arg(new[f]) for f in _SCALAR_FIELDS] + list(new[_SET_FIELD])
    return int(r.register_script(_MIRROR_LUA)(keys=keys, args=args))


def _sync(client, uid: str, mutate=None) -> tuple[dict, bool]:
    """Reconcile one user across Firestore and Redis, optionally applying `mutate(state)` once.

    Order: read Redis, then in one Firestore transaction adopt fields a Redis-only
    writer changed and apply the mutation, bumping `rev`; then mirror with the
    Lua compare-and-set. A mirror conflict re-reads both stores; the mutation is
    never re-applied once committed. Returns (state, mutation result).
    """
    ref = _credential_doc(client, uid)
    result = True
    previous = None
    for _ in range(_SYNC_ATTEMPTS):
        view = _redis_view(uid)
        since = previous
        changed = []
        pending = mutate

        def transaction_body(transaction):
            snapshot = ref.get(transaction=transaction)
            state = (snapshot.to_dict() or {}) if snapshot.exists else {}
            changed[:] = view.changed_fields(int(state.get(REV_FIELD) or 0), since)
            dirty = bool(changed)
            _adopt(state, view, changed)
            outcome = True
            if pending is not None:
                if pending(state) is False:
                    outcome = False
                else:
                    dirty = True
            if dirty:
                state[REV_FIELD] = int(state.get(REV_FIELD) or 0) + 1
                transaction.set(ref, _stamp(state))
            return state, outcome

        try:
            state, outcome = _run_transaction(client, transaction_body)
        except redis.exceptions.RedisError:
            raise
        except Exception as e:
            _log('write_error', type(e).__name__)
            raise CredentialStoreUnavailable(f'firestore write failed: {type(e).__name__}') from None
        if pending is not None:
            result = outcome
            mutate = None  # committed (or refused); a retry only reconciles
        if changed:
            _log('adopt', str(len(changed)))
        rev = int(state.get(REV_FIELD) or 0)
        if rev > view.stamp_rev and _mirror(uid, rev, view, state) < 0:
            _log('mirror_conflict')
            previous = view
            continue
        return state, result
    raise CredentialStoreUnavailable('redis mirror kept changing')


def _stamp(state: dict) -> dict:
    state['updated_at'] = datetime.now(timezone.utc)
    return state


def sync_user_credentials(uid: str) -> dict:
    """Reconcile one user regardless of mode (backfill and mirror repair)."""
    client = _get_firestore()
    if client is None:
        raise CredentialStoreUnavailable('firestore is not configured')
    state, _ = _sync(client, uid)
    return state


def mirror_status(uid: str, state: dict) -> str:
    """'ok', 'stale' (Redis behind Firestore) or 'diverged' (a Redis-only change not adopted yet)."""
    view = _redis_view(uid)
    rev = int(state.get(REV_FIELD) or 0)
    if view.changed_fields(rev):
        return 'diverged'
    if rev > view.stamp_rev:
        return 'stale'
    return 'ok'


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
        if mode == 'firestore':
            return state
        try:
            view = _redis_view(uid)
        except redis.exceptions.RedisError:
            # Firestore stays authoritative while the mirror is unreachable.
            _log('mirror_unreachable')
            return state
        rev = int(state.get(REV_FIELD) or 0)
        if not view.changed_fields(rev) and rev <= view.stamp_rev:
            return state  # in sync; also the no-credentials case, which writes nothing
        try:
            state, _ = _sync(client, uid)
        except redis.exceptions.RedisError as e:
            if fail_closed:
                raise
            # Redis holds every change not yet adopted, so it is the safer read here.
            _log('fallback_read', type(e).__name__)
            return None
        return state
    except redis.exceptions.RedisError:
        raise
    except Exception as e:
        if mode == 'firestore' or fail_closed:
            _log('read_error', type(e).__name__)
            raise CredentialStoreUnavailable(f'firestore read failed: {type(e).__name__}') from None
        _log('fallback_read', type(e).__name__)
        return None


def _write_state(uid: str, mutate, legacy_write) -> bool:
    """Apply `mutate(state)` (False aborts) to Firestore and mirror it, or run the legacy write."""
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
    if mode == 'dual':
        _, result = _sync(client, uid, mutate)
        return result
    ref = _credential_doc(client, uid)

    def transaction_body(transaction):
        snapshot = ref.get(transaction=transaction)
        state = (snapshot.to_dict() or {}) if snapshot.exists else {}
        if mutate(state) is False:
            return False
        state[REV_FIELD] = int(state.get(REV_FIELD) or 0) + 1
        transaction.set(ref, _stamp(state))
        return True

    try:
        return _run_transaction(client, transaction_body)
    except Exception as e:
        _log('write_error', type(e).__name__)
        raise CredentialStoreUnavailable(f'firestore write failed: {type(e).__name__}') from None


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

    _write_state(uid, mutate, legacy)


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
def get_zapier_connection(uid: str) -> tuple[bytes | None, bytes | None]:
    state = _load_state(uid, fail_closed=True)
    if state is None:
        status, slot = r.mget(f'zapier_user_status:{uid}', f'zapier_connection_id:{uid}')
        return status, slot
    return _bytes(state.get('zapier_user_status')), _bytes(state.get('zapier_connection_id'))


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
    expected = tuple(_bytes(value) for value in expected)

    def mutate(state):
        current = (_bytes(state.get('zapier_user_status')), _bytes(state.get('zapier_connection_id')))
        if current != expected:
            return False
        state['zapier_user_status'] = status
        state['zapier_connection_id'] = slot

    return _write_state(uid, mutate, lambda: _store_zapier_connection_redis(uid, status, slot, expected))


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
        state[_SET_FIELD] = sorted(members)

    def legacy():
        r.sadd(f'zapier_subscribes:{uid}', target_url)
        return True

    _write_state(uid, mutate, legacy)


def remove_zapier_subscribes(uid: str, target_url: str):
    def mutate(state):
        state[_SET_FIELD] = [member for member in (state.get(_SET_FIELD) or []) if member != target_url]

    def legacy():
        r.srem(f'zapier_subscribes:{uid}', target_url)
        return True

    _write_state(uid, mutate, legacy)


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
