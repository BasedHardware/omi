import ast
import hashlib
import os
import threading
import uuid
from datetime import datetime, timezone
from typing import List, Optional

import redis

from models import TranscriptSegment
from redis_tls import redis_client

r = redis_client(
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
#                 Notion connections and Zapier authorization, which fail closed.
#               * when a mirror fails, the commit's recorded Redis digests keep
#                 the older Redis values subordinate to Firestore, while a later
#                 Redis-only write is still adopted;
#   fence     - rollback step: reads as `dual`, credential writes refused (503).
#   firestore - Firestore only, once no Redis-only writer remains and
#               scripts/backfill_plugin_credentials.py --apply has run.
# Rollback to `redis`: deploy `fence` and wait until no dual revision serves or
# has requests in flight; run backfill --repair-mirror until stale=0 diverged=0
# and --check-mirror exits 0; only then deploy `redis`. The fence keeps every
# dual write out between the clean check and Redis-only serving.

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
REDIS_BEFORE_FIELD = 'redis_before_digests'
REDIS_BEFORE_STAMP_FIELD = 'redis_before_stamp_rev'
_MODES = ('redis', 'dual', 'fence', 'firestore')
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


def _store_mode(*, strict: bool = False) -> str:
    mode = (os.getenv('PLUGIN_CREDENTIAL_STORE') or 'dual').strip().lower()
    if mode in _MODES:
        return mode
    if strict:
        raise CredentialStoreUnavailable('unknown credential store')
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


# Mirrors backend/database/account_deletion_policy.py. Any other marker blocks, a malformed one included.
DELETION_COLLECTION = 'account_deletions'
_DELETION_LIFTED = ('cancelled', 'billing_failed')
_DELETION_CANCELLABLE = ('pending_deletion', 'pending')


def _in_deletion(client, uid: str, transaction=None, removal: bool = False) -> bool:
    """Whether the account is in deletion; taking a credential away stays possible while the owner can cancel."""
    snapshot = client.collection(DELETION_COLLECTION).document(uid).get(transaction=transaction)
    if not snapshot.exists:
        return False
    status = (snapshot.to_dict() or {}).get('wipe_status')
    return status not in _DELETION_LIFTED + (_DELETION_CANCELLABLE if removal else ())


def _drop_mirror(uid: str) -> None:
    """Firestore keeps the values and refills Redis on a later read, unless the account was erased."""
    r.delete(*(f'{field}:{uid}' for field in LEGACY_KEY_PREFIXES), f'{MIRROR_REV_PREFIX}:{uid}')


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

    def digests(self) -> list:
        return [_field_digest(self.values[field]) for field in LEGACY_KEY_PREFIXES]

    def changed_fields(self, state: dict) -> list:
        """Fields a Redis-only (legacy) writer changed after Firestore's latest commit.

        Baseline: the mirror stamp when it covers Firestore's rev or advanced after
        the latest commit's Redis snapshot; otherwise the Redis digests that
        commit recorded (`redis_before_digests`), so the older
        Redis values a failed mirror left behind stay subordinate to Firestore
        while a later legacy write (an old revision draining) is still adopted.
        Never migrated (rev 0, no stamp): present values only, so a flushed Redis
        cannot erase Firestore. A missing scalar is never adopted: legacy code
        never deletes one, so a missing key is a lost mirror value (eviction, an
        incomplete copy) and Firestore restores it. Only the hook set can be
        emptied by a legacy writer (SREM of the last hook), and only while Redis
        still holds that user (a flush removes the stamp and every scalar too).
        """
        rev = int(state.get(REV_FIELD) or 0)
        before_stamp = int(state.get(REDIS_BEFORE_STAMP_FIELD) or 0)
        if self.stamp_digests is not None and (self.stamp_rev >= rev or self.stamp_rev > before_stamp):
            # The stamp covers Firestore's rev, or a dual mirror landed after the
            # latest commit took its Redis snapshot (an earlier rev mirroring
            # late). A mirror only lands when Redis still matched its base, so
            # the stamp describes Redis right after it; anything different was
            # written later by a Redis-only writer.
            baseline = self.stamp_digests
        elif rev > 0:
            baseline = state.get(REDIS_BEFORE_FIELD)
            if not (isinstance(baseline, list) and len(baseline) == len(LEGACY_KEY_PREFIXES)):
                return []
        else:
            baseline = None
        current = self.digests()
        # A legacy SREM empties the hook set only while the user still has Redis
        # state; with no stamp and no scalar left, Redis was flushed.
        redis_has_user = self.stamp_digests is not None or any(self.values[f] is not None for f in _SCALAR_FIELDS)
        changed = []
        for index, field in enumerate(LEGACY_KEY_PREFIXES):
            value = self.values[field]
            if field != _SET_FIELD and value is None:
                continue
            if field == _SET_FIELD and not value and not redis_has_user:
                continue
            if baseline is None:
                if field != _SET_FIELD or value:
                    changed.append(field)
            elif current[index] != baseline[index]:
                changed.append(field)
        return changed


def _redis_view(uid: str) -> _RedisView:
    keys = [f'{field}:{uid}' for field in _SCALAR_FIELDS] + [f'{MIRROR_REV_PREFIX}:{uid}']
    values = r.mget(*keys)
    members = sorted(_bytes(m) for m in (r.smembers(f'{_SET_FIELD}:{uid}') or ()))
    return _RedisView([_bytes(v) for v in values[:-1]], members, values[-1])


def _adopt(state: dict, view: _RedisView, fields: list) -> None:
    for field in fields:
        value = view.values[field]
        state[field] = sorted(_text(m) for m in value) if field == _SET_FIELD else _text(value)


def _state_value(state: dict, field: str):
    if field == _SET_FIELD:
        return sorted(_bytes(m) for m in (state.get(field) or []))
    return _bytes(state.get(field))


def _state_digests(state: dict) -> list:
    return [_field_digest(_state_value(state, field)) for field in LEGACY_KEY_PREFIXES]


def _mirror_drifted(view: _RedisView, state: dict) -> bool:
    """Redis differs from Firestore in a field nothing will adopt (e.g. an evicted value key)."""
    return view.digests() != _state_digests(state)


def _scalar_arg(value) -> bytes:
    return b'-' if value is None else b'+' + value


def _mirror(uid: str, rev: int, view: _RedisView, state: dict) -> int:
    new = {field: _state_value(state, field) for field in LEGACY_KEY_PREFIXES}
    stamp = f'{rev}:' + ','.join(_field_digest(new[f]) for f in LEGACY_KEY_PREFIXES)
    keys = [f'{field}:{uid}' for field in _SCALAR_FIELDS] + [f'{_SET_FIELD}:{uid}', f'{MIRROR_REV_PREFIX}:{uid}']
    args = [str(rev), stamp, str(len(view.values[_SET_FIELD]))]
    args += [_scalar_arg(view.values[f]) for f in _SCALAR_FIELDS] + list(view.values[_SET_FIELD])
    args += [_scalar_arg(new[f]) for f in _SCALAR_FIELDS] + list(new[_SET_FIELD])
    return int(r.register_script(_MIRROR_LUA)(keys=keys, args=args))


def _sync(client, uid: str, mutate=None, removal: bool = False, *, defer_mirror: bool = False) -> tuple[dict, bool]:
    """Reconcile one user across Firestore and Redis, optionally applying `mutate(state)` once.

    One Firestore transaction reads the doc, then reads Redis, adopts fields a
    Redis-only writer changed, applies the mutation, bumps `rev` and records the
    Redis digests it saw. Redis is read after Firestore inside the transaction,
    so a writer committing in between forces a retry with a fresh view: a view
    is never older than the state it is compared with. Then the Lua mirror runs;
    a conflict re-runs the reconciliation without re-applying a committed
    mutation. Returns (state, mutation result).

    An account in deletion is only read. The mirror lands after the commit, so
    the deletion is asked again behind it: a wipe that started in between has
    already cleared Redis, and the mirror must not stay there.
    """
    ref = _credential_doc(client, uid)
    result = True
    pending = mutate
    for attempt in range(_SYNC_ATTEMPTS):
        seen = {}
        mutation = pending

        def transaction_body(transaction):
            blocked = _in_deletion(client, uid, transaction, removal)
            if blocked and mutation is not None:
                raise CredentialStoreUnavailable('the account is in deletion')
            snapshot = ref.get(transaction=transaction)
            state = (snapshot.to_dict() or {}) if snapshot.exists else {}
            seen['blocked'] = blocked
            if blocked:
                return state, True
            view = _redis_view(uid)
            changed = view.changed_fields(state)
            _adopt(state, view, changed)
            dirty = bool(changed)
            outcome = True
            if mutation is not None:
                if mutation(state) is False:
                    outcome = False
                else:
                    dirty = True
            if not dirty and state and _mirror_drifted(view, state):
                # Same rev but Redis lost or changed a value Firestore keeps: bump
                # the rev so the Lua mirror (which refuses an equal rev) repairs it.
                dirty = True
            if dirty:
                state[REV_FIELD] = int(state.get(REV_FIELD) or 0) + 1
                state[REDIS_BEFORE_FIELD] = view.digests()
                state[REDIS_BEFORE_STAMP_FIELD] = view.stamp_rev
                transaction.set(ref, _stamp(state))
            seen.update(view=view, changed=changed)
            return state, outcome

        try:
            state, outcome = _run_transaction(client, transaction_body)
        except redis.exceptions.RedisError:
            # A retry only reconciles. The write already committed before the conflict.
            if defer_mirror and mutate is not None and mutation is None:
                _log('notion_mirror_deferred', 'redis_error')
                return state, result
            raise
        except Exception as e:
            _log('write_error', type(e).__name__)
            raise CredentialStoreUnavailable(f'firestore write failed: {type(e).__name__}') from None
        if mutation is not None:
            result = outcome
            pending = None  # committed (or refused); a retry only reconciles
        if seen['blocked']:
            return state, result
        if seen['changed']:
            _log('adopt', str(len(seen['changed'])))
        rev = int(state.get(REV_FIELD) or 0)
        view = seen['view']
        if rev > view.stamp_rev:
            # Notion has already committed the pair. Leave a failed copy for the
            # next read, including when Redis is still refusing mirror writes.
            try:
                conflict = _mirror(uid, rev, view, state) < 0
            except redis.exceptions.RedisError:
                if not defer_mirror:
                    raise
                _log('notion_mirror_deferred', 'redis_error')
            else:
                if conflict:
                    _log('mirror_conflict')
                    if not defer_mirror or attempt + 1 < _SYNC_ATTEMPTS:
                        continue
                    _log('notion_mirror_deferred', 'conflict')
            try:
                blocked = _in_deletion(client, uid, removal=removal)
            except Exception as e:
                _log('read_error', type(e).__name__)
                blocked = True
            if blocked:
                _drop_mirror(uid)
                raise CredentialStoreUnavailable('the account is in deletion, or its state is unreadable')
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
    if view.changed_fields(state):
        return 'diverged'
    if int(state.get(REV_FIELD) or 0) > view.stamp_rev or _mirror_drifted(view, state):
        return 'stale'
    return 'ok'


def _load_state(uid: str, fail_closed: bool = False, *, notion: bool = False) -> dict | None:
    """Firestore state for `uid`, or None when the caller must use the legacy Redis read.

    Notion connections and Zapier authorization fail closed on Firestore errors.
    A change may have committed to Firestore without its mirror.
    """
    mode = _store_mode(strict=notion)
    if mode == 'redis':
        return None
    try:
        client = _get_firestore()
        if client is None:
            if mode == 'firestore' or notion:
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
        if not view.changed_fields(state) and rev <= view.stamp_rev and not (state and _mirror_drifted(view, state)):
            return state  # in sync; also the no-credentials case, which writes nothing
        try:
            state, _ = _sync(client, uid, defer_mirror=notion)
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


def _write_state(uid: str, mutate, legacy_write, removal: bool = False, *, notion: bool = False) -> bool:
    """Apply `mutate(state)` (False aborts) to Firestore and mirror it, or run the legacy write."""
    mode = _store_mode(strict=notion)
    if mode == 'redis':
        return legacy_write()
    if mode == 'fence':
        _log('write_fenced')
        raise CredentialStoreUnavailable('credential writes are fenced for a rollback to redis')
    try:
        client = _get_firestore()
    except Exception as e:
        _log('write_error', type(e).__name__)
        raise CredentialStoreUnavailable(f'firestore client failed: {type(e).__name__}') from None
    if client is None:
        if mode == 'firestore' or notion:
            raise CredentialStoreUnavailable('firestore is not configured')
        return legacy_write()
    if mode == 'dual':
        _, result = _sync(client, uid, mutate, removal, defer_mirror=notion)
        return result
    ref = _credential_doc(client, uid)

    def transaction_body(transaction):
        if _in_deletion(client, uid, transaction, removal):
            raise CredentialStoreUnavailable('the account is in deletion')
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
        return _text(r.get(f'{field}:{uid}')) or None
    return _text(state.get(field)) or None


def _set_scalars(uid: str, **values: str) -> None:
    """Write the fields together: all of them are stored, or none is."""

    def mutate(state):
        state.update(values)

    def legacy():
        r.mset({f'{field}:{uid}': value for field, value in values.items()})
        return True

    _write_state(uid, mutate, legacy)


# **********************************************************
# ************ BASIC AUTH PLUGIN (NOTION) UTILS ************
# **********************************************************
def store_notion_crm_connection(uid: str, api_key: str, database_id: str):
    def mutate(state):
        # A fresh counter belongs to the committed connection, even if Redis
        # disappears immediately afterwards. A refused commit keeps the old stop.
        state.update(notion_crm_api_key=api_key, notion_database_id=database_id, notion_connection_id=uuid.uuid4().hex)

    def legacy():
        with r.pipeline() as pipe:
            pipe.mset({f'notion_crm_api_key:{uid}': api_key, f'notion_database_id:{uid}': database_id})
            pipe.delete(f'notion_crm_refused:{uid}', f'notion_crm_skipped:{uid}')
            pipe.execute()
        return True

    _write_state(uid, mutate, legacy, notion=True)


def get_notion_crm_connection(uid: str) -> tuple[str | None, str | None, str]:
    """Read both credentials and their refusal counter scope from one snapshot."""
    state = _load_state(uid, fail_closed=True, notion=True)
    if state is None:
        key, database = r.mget(f'notion_crm_api_key:{uid}', f'notion_database_id:{uid}')
        connection_id = ''
    else:
        key, database = state.get('notion_crm_api_key'), state.get('notion_database_id')
        connection_id = state.get('notion_connection_id', '')
    try:
        key, database = _text(key) or None, _text(database) or None
    except UnicodeDecodeError:
        raise CredentialStoreUnavailable('unreadable Notion connection') from None
    if bool(key) != bool(database):
        raise CredentialStoreUnavailable('incomplete Notion connection')
    return key, database, connection_id


# Servers from before the browser check read `notion_state_token:` and would accept a state
# without checking the browser or the setup link. A new prefix keeps the two apart.
NOTION_STATE_PREFIX = 'notion_setup_state'


def store_notion_state_token(state: str, signed_record: str, ttl: int):
    """Store a single-use Notion OAuth state record; it self-expires after ``ttl`` seconds."""
    r.setex(f'{NOTION_STATE_PREFIX}:{state}', ttl, signed_record)


def consume_notion_state_token(state: str) -> Optional[str]:
    """Consume a single-use Notion OAuth state, returning its record exactly once.

    A state is redeemable once, so the read and the removal must be one atomic
    operation: a separate GET then DELETE lets concurrent callbacks carrying the
    same state each read the value before either delete runs. GETDEL removes it
    atomically, so only the first callback receives the record; every later one
    sees None.
    """
    val = r.getdel(f'{NOTION_STATE_PREFIX}:{state}')
    return val.decode('utf-8') if val else None


DELIVERY_RECORD_TTL = 7 * 24 * 60 * 60


def _record(key: str, member: str) -> bool:
    """Add to a person's record of the last seven days: one key, so an account wipe can name it. True if new."""
    now = datetime.now(timezone.utc).timestamp()
    with r.pipeline() as pipe:
        pipe.zremrangebyscore(key, '-inf', now - DELIVERY_RECORD_TTL)
        pipe.zadd(key, {member: now}, nx=True)
        pipe.expire(key, DELIVERY_RECORD_TTL)
        return pipe.execute()[1] == 1


@try_catch_decorator
def notion_delivery_started(uid: str, delivery_key: str) -> Optional[datetime]:
    """When a save of this delivery was first tried, if it was."""
    started = r.zscore(f'notion_crm_deliveries:{uid}', f'started:{delivery_key}')
    return None if started is None else datetime.fromtimestamp(started, timezone.utc)


@try_catch_decorator
def is_notion_delivery_saved(uid: str, delivery_key: str) -> bool:
    return r.zscore(f'notion_crm_deliveries:{uid}', f'saved:{delivery_key}') is not None


@try_catch_decorator
def mark_notion_delivery(uid: str, delivery_key: str, state: str) -> None:
    """`state` is 'started' or 'saved'."""
    _record(f'notion_crm_deliveries:{uid}', f'{state}:{delivery_key}')


@try_catch_decorator
def forget_notion_delivery(uid: str, delivery_key: str) -> None:
    r.zrem(f'notion_crm_deliveries:{uid}', f'started:{delivery_key}')


@try_catch_decorator
def claim_notion_page(uid: str, page_id: str) -> bool:
    """Record that this page holds one conversation. False when it already holds another."""
    return _record(f'notion_crm_deliveries:{uid}', f'page:{page_id}')


# Different conversations refused in a row. One or two can be a short mistake (a page moved and
# moved back) or a hiccup at Notion, and stopping then would lose saves until the person
# reconnects; many more would only delay telling them.
NOTION_REFUSALS_BEFORE_STOP = 5
# This long after the last refusal, saving is tried afresh. Skips do not renew it, so a stop also ends
# by itself when a reconnect could not clear it.
NOTION_REFUSALS_TTL = 30 * 24 * 60 * 60


def _add_notion_conversation(key: str, conversation_id: str, connection_id: str = '') -> int:
    """Add to a set, so a conversation that is delivered again counts once. Returns its size."""
    with r.pipeline() as pipe:
        pipe.sadd(key, f'{connection_id}:{conversation_id}' if connection_id else conversation_id)
        pipe.expire(key, NOTION_REFUSALS_TTL)
        if connection_id:
            pipe.smembers(key)
            return _connection_refusals(pipe.execute()[-1], connection_id)
        pipe.scard(key)
        return pipe.execute()[-1]


@try_catch_decorator
def count_notion_refusal(uid: str, conversation_id: str, connection_id: str = '') -> int:
    """Refused conversations in a row, this one included."""
    return _add_notion_conversation(f'notion_crm_refused:{uid}', conversation_id, connection_id)


@try_catch_decorator
def record_notion_skip(uid: str, conversation_id: str) -> int:
    """Conversations not sent since the plugin stopped, this one included."""
    return _add_notion_conversation(f'notion_crm_skipped:{uid}', conversation_id)


def _connection_refusals(members, connection_id: str) -> int:
    # Keep the same per-account key for erasure. Older stops may linger until
    # the first successful save, but cannot stop this connection.
    prefix = f'{connection_id}:'.encode()
    return sum(member.startswith(prefix) for member in members)


@try_catch_decorator
def notion_saves_stopped(uid: str, connection_id: str = '') -> bool:
    key = f'notion_crm_refused:{uid}'
    count = _connection_refusals(r.smembers(key), connection_id) if connection_id else r.scard(key)
    return count >= NOTION_REFUSALS_BEFORE_STOP


@try_catch_decorator
def clear_notion_refusals(uid: str) -> None:
    r.delete(f'notion_crm_refused:{uid}', f'notion_crm_skipped:{uid}')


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

    _write_state(uid, mutate, legacy, removal=True)


@try_catch_decorator
def is_zapier_hook_delivered(uid: str, delivery_key: str, target_url: str) -> bool:
    return r.zscore(f'zapier_delivered:{uid}', f'{delivery_key}:{_field_digest(target_url)}') is not None


@try_catch_decorator
def mark_zapier_hook_delivered(uid: str, delivery_key: str, target_url: str) -> None:
    """Hook URLs are secrets, so only their digest is kept."""
    _record(f'zapier_delivered:{uid}', f'{delivery_key}:{_field_digest(target_url)}')


# **********************************************************
# ************ MULTION UTILS ************
# **********************************************************


def store_multion_user_id(uid: str, user_id: str):
    _set_scalars(uid, multion_user_id=user_id)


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
