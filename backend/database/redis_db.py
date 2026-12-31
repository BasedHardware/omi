import ast
import base64
import json
import secrets
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Callable, Dict, Iterator, List, Optional, TypeVar, Union, cast
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import redis
from database import marketplace_installs as installs
import logging

from database import api_key_cache
from database.api_key_metadata import (
    DEV_API_KEY_AUTH_CONTEXT_VERSION,
    MCP_API_KEY_AUTH_CONTEXT_VERSION,
    ApiKeyCacheReadMode,
    ApiKeyCacheReadResult,
)

logger = logging.getLogger(__name__)


from database.redis_connection import (
    redis_connection_kwargs as _redis_connection_kwargs,
    create_async_redis_client,
    create_bounded_redis_client as create_bounded_redis_client,
    create_shared_redis_client,
)
from database.redis_claims import claim_key, claim_member
from utils.other.request_deadline import request_deadline_remaining_seconds

r: Any = create_shared_redis_client(**_redis_connection_kwargs())
# Deadline-bound request dependencies use bounded connect/read waits so an
# abandoned executor future cannot strand a worker on Redis.
_REQUEST_DEADLINE_REDIS_CLIENT: Any = create_bounded_redis_client(1.0)


_BOUNDED_REDIS = ContextVar('bounded_redis', default=False)


@contextmanager
def bounded_redis() -> Iterator[None]:
    token = _BOUNDED_REDIS.set(True)
    try:
        yield
    finally:
        _BOUNDED_REDIS.reset(token)


def request_deadline_redis_client() -> Any:
    """Return a bounded Redis client for a deadline or an explicit bounded scope."""
    if _BOUNDED_REDIS.get() or request_deadline_remaining_seconds() is not None:
        return _REQUEST_DEADLINE_REDIS_CLIENT
    return r


# Longer than the 10-minute max approval TTL (contract §5) plus clock-skew
# slack, so a jti cannot become reusable while its approval could still be
# considered valid by a verifier with a slow clock.
APPROVAL_JTI_CONSUME_TTL_SECONDS = 900


T = TypeVar("T")


def _decode_redis_value(raw: Union[bytes, str]) -> str:
    return raw.decode('utf-8') if isinstance(raw, bytes) else raw


_MAX_LEGACY_LITERAL_CHARS = 64 * 1024


def _fail_open_raw_text(text: str, reason: str) -> str:
    try:
        from utils.observability.fallback import record_fallback

        record_fallback(
            component='redis_cache',
            from_mode='json',
            to_mode='raw_text',
            reason=reason,
            outcome='degraded',
            log=logger,
        )
    except Exception:
        logger.warning('redis cache deserialize fail-open reason=%s', reason)
    return text


def _deserialize_cache_value(raw: Union[bytes, str, None]) -> Any:
    """Deserialize a Redis cache value using JSON, with safe fallback for legacy Python literals."""
    if raw is None:
        return None
    text = _decode_redis_value(raw)
    try:
        return json.loads(text)
    except (TypeError, ValueError, json.JSONDecodeError):
        if len(text) > _MAX_LEGACY_LITERAL_CHARS:
            return _fail_open_raw_text(text, 'oversized')
        try:

            class _SafeLiteralVisitor(ast.NodeVisitor):
                def generic_visit(self, node: ast.AST) -> Any:
                    raise ValueError('unsupported ast node')

                def visit_Expression(self, node: ast.Expression) -> Any:
                    return self.visit(node.body)

                def visit_Dict(self, node: ast.Dict) -> dict[Any, Any]:
                    out: dict[Any, Any] = {}
                    for key_node, value_node in zip(node.keys, node.values):
                        if key_node is None:
                            raise ValueError('dict unpacking is not a literal')
                        out[self.visit(key_node)] = self.visit(value_node)
                    return out

                def visit_List(self, node: ast.List) -> list[Any]:
                    return [self.visit(elt) for elt in node.elts]

                def visit_Tuple(self, node: ast.Tuple) -> tuple[Any, ...]:
                    return tuple(self.visit(elt) for elt in node.elts)

                def visit_Set(self, node: ast.Set) -> set[Any]:
                    return {self.visit(elt) for elt in node.elts}

                def visit_Constant(self, node: ast.Constant) -> Any:
                    return node.value

                def visit_UnaryOp(self, node: ast.UnaryOp) -> Any:
                    if type(node.op) not in (ast.UAdd, ast.USub):
                        raise ValueError('unsupported unary op')
                    operand = self.visit(node.operand)
                    if type(operand) not in (int, float):
                        raise ValueError('unsupported unary operand')
                    return operand if type(node.op) is ast.UAdd else -operand

            return _SafeLiteralVisitor().visit(ast.parse(text, mode='eval'))
        except Exception:
            return _fail_open_raw_text(text, 'parse_error')


def _serialize_cache_value(value: Any) -> str:
    return json.dumps(value, default=str)


def try_catch_decorator(func: Callable[..., T]) -> Callable[..., Optional[T]]:
    """Wrap func so any exception is logged and returns None (fail-open).

    The wrapped callable returns Optional[T] because a failure yields None even
    when the underlying function's declared return type is T. Callers must narrow
    away None before treating the result as T.
    """

    def wrapper(*args: Any, **kwargs: Any) -> Optional[T]:
        try:
            return func(*args, **kwargs)
        except Exception as e:
            logger.error(f'Error calling {func.__name__} {e}')
            return None

    return wrapper


def _generic_cache_key(path: str) -> str:
    return 'cache:' + base64.b64encode(path.encode('utf-8')).decode('utf-8')


@try_catch_decorator
def get_generic_cache(path: str) -> Any:
    data = request_deadline_redis_client().get(_generic_cache_key(path))
    return json.loads(data) if data else None


@try_catch_decorator
def set_generic_cache(path: str, data: object, ttl: int) -> None:
    """Write a generic cache entry with an explicitly selected TTL."""
    payload = json.dumps(data, default=str)
    _cache_set_fail_open(_generic_cache_key(path), payload, ttl)


@try_catch_decorator
def delete_generic_cache(path: str) -> None:
    r.delete(_generic_cache_key(path))


@try_catch_decorator
def release_generic_cache(path: str, data: object) -> None:
    """Delete the entry only while it still holds what the caller wrote."""
    release_token_lock(_generic_cache_key(path), json.dumps(data, default=str))


_PUBLISH_BETA_POINTER_CACHE = r.register_script("""
local generation, pending = tonumber(ARGV[1]), cjson.decode(ARGV[2]).pending
local newer = nil
for _, key in ipairs(KEYS) do
    local raw = redis.call('GET', key)
    if raw then
        local ok, item = pcall(cjson.decode, raw)
        if ok and type(item) == 'table' and type(item.pointer) == 'table' then
            local current = tonumber(item.pointer.generation)
            if current and (current > generation or (current == generation and pending and not item.pending)) then
                generation = current
                newer = raw
            end
        end
    end
end
if newer then return newer end
redis.call('SET', KEYS[1], ARGV[2], 'EX', ARGV[3])
redis.call('SET', KEYS[2], ARGV[2], 'EX', ARGV[4])
return ARGV[2]
""")


@try_catch_decorator
def publish_beta_pointer_cache(
    live: str, lkg: str, release: dict[str, Any], *, live_ttl: int, lkg_ttl: int
) -> dict[str, Any] | None:
    """Publish both cache projections, or return the newer cached generation."""
    result = _PUBLISH_BETA_POINTER_CACHE(
        keys=[_generic_cache_key(live), _generic_cache_key(lkg)],
        args=[release['pointer']['generation'], json.dumps(release, default=str), live_ttl, lkg_ttl],
        client=request_deadline_redis_client(),
    )
    return json.loads(result)


# ******************************************************
# ********************* APP BY ID **********************
# ******************************************************


# Readers and invalidators share these keys. Version 2 skips unprojected app records.
PUBLIC_APPROVED_APPS_CACHE_KEY = 'get_public_approved_apps_data:v2'
POPULAR_APPS_CACHE_KEY = 'get_popular_apps_data:v2'
_APP_PROJECTION_CACHE_PREFIX = 'apps:projection:v2:'


def set_app_cache_by_id(app_id: str, app: Dict[str, Any]) -> None:
    _cache_set_fail_open(f'{_APP_PROJECTION_CACHE_PREFIX}{app_id}', json.dumps(app, default=str), 60 * 10)


def get_app_cache_by_id(app_id: str) -> Optional[Dict[str, Any]]:
    raw = r.get(f'{_APP_PROJECTION_CACHE_PREFIX}{app_id}')
    if not raw:
        return None
    loaded: object = json.loads(raw)
    return cast(Dict[str, Any], loaded) if isinstance(loaded, dict) else None


def delete_app_cache_by_id(app_id: str) -> None:
    r.delete(f'{_APP_PROJECTION_CACHE_PREFIX}{app_id}')


# ******************************************************
# ********************** PERSONA ***********************
# ******************************************************


def is_username_taken(username: str) -> bool:
    """Check if username is taken by checking if it exists in the username:uid mapping"""
    value = r.exists(f'username:{username}:uid')
    if value == 0:
        return False
    return True


def get_uid_by_username(username: str) -> Optional[str]:
    """Get the UID that owns this username"""
    uid = r.get(f'username:{username}:uid')
    return uid.decode() if uid else None


# username:{name}:uid is a 24h latch in front of the persona docs that own each name: it
# serializes two accounts claiming one name, and a missing key never means "free".
USERNAME_LATCH_TTL_SECONDS = 24 * 60 * 60

_CLAIM_USERNAME_LUA = r.register_script("""
local current = redis.call('GET', KEYS[1])
if current and current ~= ARGV[1] then
    return 0
end
redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[2])
redis.call('SADD', KEYS[2], ARGV[3])
return 1
""")


def claim_username_latch(username: str, uid: str) -> bool:
    """Point the latch at uid unless another uid holds it; record the name in the owner's set."""
    keys = [f'username:{username}:uid', f'uid:{uid}:usernames']
    return bool(_CLAIM_USERNAME_LUA(keys=keys, args=[uid, USERNAME_LATCH_TTL_SECONDS, username]))


def refill_username_latch(username: str, uid: str) -> None:
    r.set(f'username:{username}:uid', uid, ex=USERNAME_LATCH_TTL_SECONDS, nx=True)


# ******************************************************
# *********************** APPS *************************
# ******************************************************


def set_app_usage_count_cache(app_id: str, count: int) -> None:
    _cache_set_fail_open(f'apps:{app_id}:usage_count', _serialize_cache_value(count), 60 * 15)  # 15 minutes


def get_app_usage_count_cache(app_id: str) -> Optional[int]:
    count = r.get(f'apps:{app_id}:usage_count')
    if not count:
        return None
    loaded = _deserialize_cache_value(count)
    if isinstance(loaded, bool):
        return None
    if isinstance(loaded, int):
        return loaded
    if isinstance(loaded, float):
        return int(loaded)
    return None


def set_app_money_made_amount_cache(app_id: str, amount: float) -> None:
    _cache_set_fail_open(f'apps:{app_id}:money_made', _serialize_cache_value(amount), 60 * 15)  # 15 minutes


def get_app_money_made_amount_cache(app_id: str) -> Optional[float]:
    amount = r.get(f'apps:{app_id}:money_made')
    if not amount:
        return None
    loaded = _deserialize_cache_value(amount)
    if isinstance(loaded, bool):
        return None
    if isinstance(loaded, (int, float)):
        return float(loaded)
    return None


def set_app_usage_history_cache(app_id: str, usage: List[Dict[str, Any]]) -> None:
    _cache_set_fail_open(f'apps:{app_id}:usage', json.dumps(usage, default=str), 60 * 10)  # 10 minutes


def get_app_usage_history_cache(app_id: str) -> List[Dict[str, Any]]:
    raw = r.get(f'apps:{app_id}:usage')
    if raw is None:
        return []
    loaded: object = json.loads(raw)
    if not loaded:
        return []
    return cast(List[Dict[str, Any]], loaded)


def get_app_money_made_cache(app_id: str) -> Dict[str, Any]:
    raw = r.get(f'apps:{app_id}:money')
    if raw is None:
        return {}
    loaded: object = json.loads(raw)
    if not loaded:
        return {}
    return cast(Dict[str, Any], loaded)


def set_app_money_made_cache(app_id: str, money: Dict[str, Any]) -> None:
    _cache_set_fail_open(f'apps:{app_id}:money', json.dumps(money, default=str), 60 * 10)  # 10 minutes


# Two reviewers of the same app race on this one key: a plain GET-modify-SET lets
# a write that lands between another writer's GET and SET vanish, silently
# dropping that reviewer from everything the product reads. Do the read-modify-
# write as a single atomic script instead, mirroring the rate-limit scripts
# below. A legacy (pre-JSON) value that cjson can't parse is treated as empty
# rather than raising, matching the fail-open behavior of the Python reader.
#
# The key is a TTL'd copy of plugins_data/{app_id}/reviews. A missing key is
# never created here: a blob holding only this reviewer would read as the whole
# set and hide every other review. The caller rebuilds it from Firestore.
APP_REVIEWS_TTL_SECONDS = 6 * 60 * 60

_SET_APP_REVIEW_CACHE_LUA = r.register_script("""
local raw = redis.call('GET', KEYS[1])
if not raw then
    return 0
end
local reviews = {}
local ok, decoded = pcall(cjson.decode, raw)
if ok and type(decoded) == 'table' then
    reviews = decoded
end
reviews[ARGV[1]] = cjson.decode(ARGV[2])
redis.call('SET', KEYS[1], cjson.encode(reviews), 'EX', ARGV[3])
return 1
""")

# A wipe fences rebuilds of the app's review set for this long: a reader that read Firestore
# before the wipe deleted a review must not cache that snapshot after it. A rebuild is one
# read and one SET, so the fence only needs to outlast that.
APP_REVIEWS_ERASURE_FENCE_SECONDS = 10 * 60

# Account erasure: drop one reviewer and fence rebuilds. A missing key stays missing; an
# emptied map is deleted.
_REMOVE_APP_REVIEW_UID_LUA = r.register_script("""
redis.call('SET', KEYS[2], '1', 'EX', ARGV[3])
local raw = redis.call('GET', KEYS[1])
if not raw then
    return 0
end
local ok, reviews = pcall(cjson.decode, raw)
if not ok or type(reviews) ~= 'table' then
    redis.call('DEL', KEYS[1])
    return 1
end
reviews[ARGV[1]] = nil
if next(reviews) == nil then
    redis.call('DEL', KEYS[1])
else
    redis.call('SET', KEYS[1], cjson.encode(reviews), 'EX', ARGV[2])
end
return 1
""")


# A rebuild stores a Firestore snapshot only while no wipe fence is up and no writer got there first.
_FILL_APP_REVIEWS_LUA = r.register_script("""
if redis.call('EXISTS', KEYS[2]) == 1 then
    return 0
end
if redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[2], 'NX') then
    return 1
end
return 0
""")


def _app_reviews_key(app_id: str) -> str:
    return f'plugins:{app_id}:reviews'


def _app_reviews_fence_key(app_id: str) -> str:
    return f'plugins:{app_id}:reviews:erasing'


def set_app_review_cache(app_id: str, uid: str, data: Dict[str, Any]) -> int:
    """Merge one review into the cached set. Returns 0, writing nothing, when the key is missing.

    Strict by design: a skipped merge into a present key would drop a review
    until the key expires, so errors propagate.
    """
    return int(
        _SET_APP_REVIEW_CACHE_LUA(
            keys=[_app_reviews_key(app_id)], args=[uid, _serialize_cache_value(data), APP_REVIEWS_TTL_SECONDS]
        )
    )


def fill_app_reviews_cache(app_id: str, reviews: Dict[str, Any]) -> bool:
    """Store a full Firestore snapshot unless a writer got there first or a wipe fence is up. True when stored."""
    keys = [_app_reviews_key(app_id), _app_reviews_fence_key(app_id)]
    return bool(_FILL_APP_REVIEWS_LUA(keys=keys, args=[_serialize_cache_value(reviews), APP_REVIEWS_TTL_SECONDS]))


def remove_app_review_uid(app_id: str, uid: str) -> None:
    keys = [_app_reviews_key(app_id), _app_reviews_fence_key(app_id)]
    _REMOVE_APP_REVIEW_UID_LUA(keys=keys, args=[uid, APP_REVIEWS_TTL_SECONDS, APP_REVIEWS_ERASURE_FENCE_SECONDS])


def get_app_reviews_or_none(app_id: str) -> Optional[Dict[str, Any]]:
    """The cached review set, or None when the key is missing (unknown, not empty)."""
    raw = r.get(_app_reviews_key(app_id))
    if raw is None:
        return None
    loaded = _deserialize_cache_value(raw)
    return cast(Dict[str, Any], loaded) if isinstance(loaded, dict) else {}


def get_apps_reviews_or_none(app_ids: List[str]) -> Dict[str, Optional[Dict[str, Any]]]:
    """Like get_apps_reviews, but a missing key maps to None."""
    if not app_ids:
        return {}
    values = r.mget([_app_reviews_key(app_id) for app_id in app_ids]) or [None] * len(app_ids)
    result: Dict[str, Optional[Dict[str, Any]]] = {}
    for app_id, raw in zip(app_ids, values):
        if raw is None:
            result[app_id] = None
            continue
        loaded = _deserialize_cache_value(raw)
        result[app_id] = cast(Dict[str, Any], loaded) if isinstance(loaded, dict) else {}
    return result


def get_specific_user_review(app_id: str, uid: str) -> Dict[str, Any]:
    raw = r.get(f'plugins:{app_id}:reviews')
    if not raw:
        return {}
    loaded = _deserialize_cache_value(raw)
    if not isinstance(loaded, dict):
        return {}
    return cast(Dict[str, Any], loaded.get(uid, {}))


def set_user_paid_app(app_id: str, uid: str, ttl: int) -> None:
    r.set(f'users:{uid}:paid_apps:{app_id}', app_id, ex=ttl)


def get_user_paid_app(app_id: str, uid: str) -> Optional[str]:
    val = r.get(f'users:{uid}:paid_apps:{app_id}')
    if not val:
        return None
    return val.decode()


def set_user_app_subscription_customer_id(app_id: str, uid: str, customer_id: str) -> None:
    """Store the Stripe customer ID for a user's app subscription"""
    r.set(f'users:{uid}:app_subs:{app_id}:customer_id', customer_id)


def get_user_app_subscription_customer_id(app_id: str, uid: str) -> Optional[str]:
    """Get the Stripe customer ID for a user's app subscription"""
    val = r.get(f'users:{uid}:app_subs:{app_id}:customer_id')
    if not val:
        return None
    return val.decode()


def get_app_grants(uid: str, ids: list[str]) -> dict[str, set[str]]:
    if not ids:
        return {}
    values = r.hmget(installs.grants_key(uid), ids)
    return {key: set(json.loads(raw)) for key, raw in zip(ids, values) if raw is not None}


def enable_app(
    uid: str, app_id: str, counted: bool = False, access: set[str] | None = None, renew: bool = False
) -> bool:
    return bool(
        r.eval(
            installs.ENABLE,
            4,
            *installs.keys(uid, app_id),
            app_id,
            uid,
            int(counted),
            'renew' if renew else 'install',
            json.dumps(sorted(access or set())),
        )
    )


def disable_app(uid: str, app_id: str) -> bool:
    return bool(r.eval(installs.DISABLE, 4, *installs.keys(uid, app_id), app_id, uid))


def is_app_enabled(uid: str, app_id: str) -> bool:
    return r.sismember(f'users:{uid}:enabled_plugins', app_id)


def get_enabled_apps(uid: str) -> List[str]:
    val = r.smembers(f'users:{uid}:enabled_plugins')
    if not val:
        return []
    return [x.decode() for x in val]


def get_app_reviews(app_id: str) -> Dict[str, Any]:
    raw = r.get(f'plugins:{app_id}:reviews')
    if not raw:
        return {}
    loaded = _deserialize_cache_value(raw)
    return cast(Dict[str, Any], loaded) if isinstance(loaded, dict) else {}


def get_apps_reviews(app_ids: List[str]) -> Dict[str, Any]:
    if not app_ids:
        return {}

    keys = [f'plugins:{app_id}:reviews' for app_id in app_ids]
    reviews = r.mget(keys)
    if reviews is None:
        return {}
    result: Dict[str, Any] = {}
    for app_id, review in zip(app_ids, reviews):
        if not review:
            result[app_id] = {}
            continue
        loaded = _deserialize_cache_value(review)
        result[app_id] = cast(Dict[str, Any], loaded) if isinstance(loaded, dict) else {}
    return result


def set_app_installs_count(app_id: str, count: int) -> None:
    r.set(f'plugins:{app_id}:installs', count)


def get_apps_installs_count(app_ids: List[str]) -> Dict[str, int]:
    if not app_ids:
        return {}

    keys = [f'plugins:{app_id}:installs' for app_id in app_ids]
    counts = r.mget(keys)
    if counts is None:
        return {}
    # Clamp to >= 0: the install counter is a plain INCR/DECR with no floor, so drift (a disable with no
    # matching enable, or a DECR on an evicted key) can leave a negative value. A negative install count
    # would later hit math.log(1 + installs) in compute_app_score and 500 the whole marketplace sort.
    return {app_id: max(0, int(count)) if count else 0 for app_id, count in zip(app_ids, counts)}


# Most specific first. AuthenticationError subclasses ConnectionError, and some
# redis-py versions also subclass TimeoutError from ConnectionError. A later
# parent match would collapse those into connection_error.
_CACHE_WRITE_FAIL_OPEN: tuple[tuple[str, str], ...] = (
    ('OutOfMemoryError', 'capacity_full'),
    ('AuthenticationError', 'auth_error'),
    ('TimeoutError', 'timeout'),
    ('ConnectionError', 'connection_error'),
)


def _cache_write_fail_open_reason(exc: BaseException) -> Optional[str]:
    """Bounded fail-open reason, or None when the caller must raise.

    Match the redis-py class when it can be resolved. Fall back to the class
    name only when that class is absent (redis-py typing drift). A same-named
    exception from another module, including the builtin ``TimeoutError``, still
    raises. ConnectionError subclasses other than the more specific rows above,
    such as BusyLoadingError, map to connection_error.
    """
    exceptions = getattr(redis, 'exceptions', None)
    name = type(exc).__name__
    for class_name, reason in _CACHE_WRITE_FAIL_OPEN:
        cls = getattr(exceptions, class_name, None) if exceptions is not None else None
        if cls is not None and isinstance(exc, cls):
            return reason
        if cls is None and name == class_name:
            return reason
    return None


def _cache_set_fail_open(key: str, value: Any, ttl: Optional[int]) -> None:
    """Best-effort cache write. Redis maxmemory and connection-class faults must not 500 product requests."""
    try:
        request_deadline_redis_client().set(key, value, ex=ttl)
    except Exception as exc:
        reason = _cache_write_fail_open_reason(exc)
        if reason is None:
            raise
        _record_cache_write_skipped(key, reason)


def _record_cache_write_skipped(key: str, reason: str) -> None:
    prefix = key.split(':', 1)[0]
    logger.warning('redis cache write skipped reason=%s prefix=%s', reason, prefix)
    try:
        from utils.observability.fallback import record_fallback

        record_fallback(
            component='other',
            from_mode='cache_write',
            to_mode='skip',
            reason=reason,
            outcome='degraded',
            log=logger,
        )
    except Exception:
        pass


def cache_user_name(uid: str, name: str, ttl: int = 60 * 60 * 24 * 7) -> None:
    _cache_set_fail_open(f'users:{uid}:name', name, ttl)


def cache_signed_url(blob_path: str, signed_url: str, ttl: int = 60 * 60) -> None:
    _cache_set_fail_open(f'urls:{blob_path}', signed_url, ttl - 1)


def get_cached_signed_url(blob_path: str) -> str:
    signed_url = r.get(f'urls:{blob_path}')
    if not signed_url:
        return ''
    return signed_url.decode()


def get_cached_signed_url_ttl(blob_path: str) -> int:
    """Seconds the cached signed URL has left (0 when absent); the cache entry expires just before the signature."""
    ttl = r.ttl(f'urls:{blob_path}')
    return ttl if isinstance(ttl, int) and ttl > 0 else 0


def delete_cached_signed_url(blob_path: str) -> None:
    """Evict a cached signed URL. Callers deleting the underlying blob must call
    this too — a delete that leaves a still-live cached signed URL handing out
    reads of a (now 404ing, or worse, since-overwritten) object is a bug."""
    r.delete(f'urls:{blob_path}')


_GEOLOCATION_TTL_SECONDS = 30 * 60


def refresh_user_geolocation_ttl(uid: str) -> None:
    """Keep the original capture intact, even if renewal fails."""
    key = f'users:{uid}:geolocation'
    try:
        request_deadline_redis_client().expire(key, _GEOLOCATION_TTL_SECONDS)
    except Exception as exc:
        _record_cache_write_skipped(key, _cache_write_fail_open_reason(exc) or 'unknown')


def cache_user_geolocation(uid: str, geolocation: Dict[str, Any]) -> None:
    # Unset optional fields are dropped rather than serialized as JSON ``null``.
    # This key is written by the API tier and read by pusher, which deploys on its
    # own cadence; a reader still on the pre-JSON ``eval()`` reader raises
    # ``NameError: name 'null' is not defined`` and discards the conversation it
    # was finalizing. Every reader rebuilds ``Geolocation`` from this dict, whose
    # optional fields already default to ``None`` when absent.
    present_fields = {key: value for key, value in geolocation.items() if value is not None}
    # 30m: conversation/tool place tagging does not need second-level freshness;
    # clients re-upload on significant moves and at recording start. Keeps the
    # last-known coords available without inventing a tighter freshness policy.
    _cache_set_fail_open(
        f'users:{uid}:geolocation',
        _serialize_cache_value(present_fields),
        _GEOLOCATION_TTL_SECONDS,
    )


def get_cached_user_geolocation(uid: str) -> Optional[Dict[str, Any]]:
    raw = r.get(f'users:{uid}:geolocation')
    if not raw:
        return None
    loaded = _deserialize_cache_value(raw)
    return cast(Dict[str, Any], loaded) if isinstance(loaded, dict) else None


def delete_cached_user_geolocation(uid: str) -> None:
    r.delete(f'users:{uid}:geolocation')


# DAILY SUMMARY UID LOOKUP
def store_daily_summary_to_uid(summary_id: str, uid: str) -> None:
    r.set(f'daily-summary:{summary_id}', uid)


def remove_daily_summary_to_uid(summary_id: str) -> None:
    r.delete(f'daily-summary:{summary_id}')


# VISIIBILTIY OF CONVERSATIONS
def store_conversation_to_uid(conversation_id: str, uid: str) -> None:
    r.set(f'memories-visibility:{conversation_id}', uid, ex=86400)


def remove_conversation_to_uid(conversation_id: str) -> None:
    with r.pipeline(transaction=True) as pipe:
        pipe.delete(f'memories-visibility:{conversation_id}')
        pipe.srem('public-memories', conversation_id)
        pipe.execute()


def get_conversation_uid(conversation_id: str) -> str:
    """Redis is a hint only; Firestore must authorize every public read."""
    from database.conversations import discover_public_conversation_owner
    from fastapi import HTTPException

    try:
        cached = r.get(f'memories-visibility:{conversation_id}')
    except redis.exceptions.RedisError:  # type: ignore[attr-defined]
        from utils.observability.fallback import record_fallback

        record_fallback(
            component='other',
            from_mode='cache_read',
            to_mode='firestore',
            reason='other',
            outcome='recovered',
            log=logger,
        )
        cached = None
    cached_uid = cached.decode() if isinstance(cached, bytes) else (cached or '')
    try:
        uid = discover_public_conversation_owner(conversation_id, cached_uid)
    except Exception as exc:
        raise HTTPException(status_code=503, detail='Shared conversation unavailable') from exc
    if uid:
        try:
            store_conversation_to_uid(conversation_id, uid)
        except redis.exceptions.RedisError:  # type: ignore[attr-defined]
            _record_cache_write_skipped(f'memories-visibility:{conversation_id}', 'other')
    return uid


def add_public_conversation(conversation_id: str) -> None:
    r.sadd('public-memories', conversation_id)


def remove_public_conversation(conversation_id: str) -> None:
    r.srem('public-memories', conversation_id)


def set_in_progress_conversation_id(uid: str, conversation_id: str, ttl: int = 300) -> None:
    # Best-effort pointer written AFTER the authoritative Firestore create of the
    # in-progress conversation. Every reader falls back to Firestore
    # (retrieve_in_progress_conversation, get_in_progress_conversation) when the
    # key is absent, so a Redis capacity or connection-class failure must skip
    # the write instead of raising: under prod maxmemory the raise crashed the
    # listen `lifecycle` lifetime task and tore down live sessions (supervisor
    # `crash`), and the same raise inside prepare() surfaced as the ASGI
    # WebSocket traceback. AuthenticationError did the same to every listen
    # accept during the 2026-10-08 dev credential drift.
    _cache_set_fail_open(f'users:{uid}:in_progress_memory_id', conversation_id, ttl)


def remove_in_progress_conversation_id(uid: str) -> None:
    r.delete(f'users:{uid}:in_progress_memory_id')


def get_in_progress_conversation_id(uid: str) -> str:
    conversation_id = r.get(f'users:{uid}:in_progress_memory_id')
    if not conversation_id:
        return ''
    return conversation_id.decode()


def set_conversation_meeting_id(conversation_id: str, meeting_id: str, ttl: int = 86400) -> None:
    """Store the meeting_id for a conversation. TTL defaults to 24 hours."""
    # Same best-effort contract as set_in_progress_conversation_id: the mapping
    # is an enrichment pointer (meeting-context attribution during processing,
    # utils/conversations/process_conversation.py), written after the durable
    # conversation create. Its absence degrades enrichment to the calendar
    # overlap path, so a Redis capacity or connection-class failure skips the
    # write rather than raising out of the listen session bootstrap.
    _cache_set_fail_open(f'conversation:{conversation_id}:meeting_id', meeting_id, ttl)


def get_conversation_meeting_id(conversation_id: str) -> Optional[str]:
    """Retrieve the meeting_id associated with a conversation."""
    meeting_id = r.get(f'conversation:{conversation_id}:meeting_id')
    if not meeting_id:
        return None
    return meeting_id.decode()


def set_user_webhook_db(uid: str, wtype: str, url: str) -> None:
    r.set(f'users:{uid}:developer:webhook:{wtype}', url)


def set_user_webhook_url_only_db(uid: str, wtype: str, url: str) -> None:
    # Seed a missing switch before publishing the URL, without overwriting an existing choice.
    with r.pipeline(transaction=True) as pipe:
        pipe.set(f'users:{uid}:developer:webhook_status:{wtype}', 'false', nx=True)
        pipe.set(f'users:{uid}:developer:webhook:{wtype}', url)
        pipe.execute()


def initialize_user_webhook_status_db(uid: str, wtype: str, enabled: bool) -> bool:
    # A stale legacy initializer must not overwrite a concurrent explicit save or switch.
    r.set(f'users:{uid}:developer:webhook_status:{wtype}', str(enabled).lower(), nx=True)
    return user_webhook_status_db(uid, wtype) is True


def disable_user_webhook_db(uid: str, wtype: str) -> None:
    r.set(f'users:{uid}:developer:webhook_status:{wtype}', str(False).lower())


def enable_user_webhook_db(uid: str, wtype: str) -> None:
    r.set(f'users:{uid}:developer:webhook_status:{wtype}', str(True).lower())


def user_webhook_status_db(uid: str, wtype: str) -> Optional[bool]:
    status = r.get(f'users:{uid}:developer:webhook_status:{wtype}')
    if status is None:
        return None
    return status.decode() == str(True).lower()


def get_user_webhook_db(uid: str, wtype: str) -> str:
    url = r.get(f'users:{uid}:developer:webhook:{wtype}')
    if not url:
        return ''
    return url.decode()


def save_migrated_retrieval_conversation_id(conversation_id: str) -> None:
    r.sadd('migrated_retrieval_memory_ids', conversation_id)
    r.expire('migrated_retrieval_memory_ids', 60 * 60 * 24 * 7)


def set_proactive_noti_sent_at(uid: str, *, app_id: str, ts: int, ttl: int = 30) -> None:
    r.set(f'{uid}:{app_id}:proactive_noti_sent_at', ts, ex=ttl)


def get_proactive_noti_sent_at(uid: str, app_id: str) -> Optional[int]:
    val = r.get(f'{uid}:{app_id}:proactive_noti_sent_at')
    if not val:
        return None
    return int(val)


def get_proactive_noti_sent_at_ttl(uid: str, app_id: str) -> int:
    return r.ttl(f'{uid}:{app_id}:proactive_noti_sent_at')


PROACTIVE_MESSAGE_CHANNEL = 'proactive_message:listen'


@try_catch_decorator
def publish_proactive_message(
    uid: str, app_id: str, title: str, message: str, conversation_id: Optional[str] = None
) -> None:
    payload = {
        'uid': uid,
        'app_id': app_id,
        'title': title,
        'message': message,
        'conversation_id': conversation_id,
    }
    r.publish(PROACTIVE_MESSAGE_CHANNEL, json.dumps(payload))


_async_redis_client: Optional[Any] = None


async def get_async_redis_client() -> Any:
    global _async_redis_client
    if _async_redis_client is None:
        # Keep the async client's historical health-check default (disabled)
        # while sharing the same endpoint and credentials as the sync client.
        _async_redis_client = create_async_redis_client(
            **_redis_connection_kwargs(health_check_interval=0),
            decode_responses=True,
        )
    return _async_redis_client


def _daily_notification_key(uid: str, tz: Optional[Any] = None) -> str:
    """Bucket the count by the user's own calendar day, not UTC's.

    A UTC bucket rolls over mid-afternoon west of UTC, which hands the user a
    second full allotment inside one of their days.
    """
    from datetime import datetime, timezone

    return f'{uid}:daily_noti_count:{datetime.now(tz or timezone.utc).strftime("%Y-%m-%d")}'


@try_catch_decorator
def incr_daily_notification_count(uid: str, tz: Optional[Any] = None) -> int:
    """Atomically increment the daily proactive-notification count for a user (mentor + third-party apps). Returns new count."""
    key = _daily_notification_key(uid, tz)
    count = r.incr(key)
    r.expire(key, 172800)  # 48 hours TTL: a local day can start up to 14 hours before the UTC one
    return count


@try_catch_decorator
def get_daily_notification_count(uid: str, tz: Optional[Any] = None) -> int:
    """Get the current daily proactive-notification count for a user (mentor + third-party apps)."""
    key = _daily_notification_key(uid, tz)
    val = r.get(key)
    if not val:
        return 0
    return int(val)


def set_user_preferred_app(uid: str, app_id: str) -> None:
    """Stores the user's preferred app ID."""
    key = f'user:{uid}:preferred_app'
    r.set(key, app_id)


def get_user_preferred_app(uid: str) -> Optional[str]:
    """Retrieves the user's preferred app ID, if set."""
    key = f'user:{uid}:preferred_app'
    app_id = r.get(key)
    return app_id.decode() if app_id else None


def clear_user_preferred_app(uid: str) -> None:
    """Removes the user's preferred app, so automatic processing runs Omi's own summary."""
    key = f'user:{uid}:preferred_app'
    r.delete(key)


@try_catch_decorator
def set_user_data_protection_level(uid: str, level: str) -> None:
    """Caches the user's data protection level."""
    key = f'user:{uid}:data_protection_level'
    _cache_set_fail_open(key, level, None)


@try_catch_decorator
def get_user_data_protection_level(uid: str) -> Optional[str]:
    """Retrieves the user's cached data protection level."""
    key = f'user:{uid}:data_protection_level'
    level = r.get(key)
    return level.decode() if level else None


# ******************************************************
# ******************* MCP API KEYS *********************
# ******************************************************


@try_catch_decorator
def cache_mcp_api_key(hashed_key: str, user_id: str, ttl: int = 3600) -> None:
    api_key_cache.fill_if_active(r, "mcp", hashed_key, [(f'mcp_api_key:{hashed_key}', user_id)], ttl)


@try_catch_decorator
def mark_app_delivery_settled(delivery_key: str, app_id: str, ttl: int = 7 * 24 * 60 * 60) -> None:
    """Remember that this app answered this delivery, so a retry owed to another app skips it."""
    r.set(f'app_delivery_settled:{delivery_key}:{app_id}', '1', ex=ttl)


@try_catch_decorator
def is_app_delivery_settled(delivery_key: str, app_id: str) -> bool:
    """Whether this app already answered this delivery. A Redis error delivers again rather than never."""
    return r.exists(f'app_delivery_settled:{delivery_key}:{app_id}') == 1


def claim_mcp_key_first_use(key_id: str, ttl: int = 7 * 24 * 60 * 60) -> bool:
    """True for the first caller to report this MCP key's first use (telemetry only).

    Concurrent first requests on a new key all read an empty ``last_used_at``;
    this keeps ``MCP Key First Used`` to one row. Fails open: a Redis error
    reports the use rather than losing it.
    """
    try:
        return bool(r.set(f'mcp:key:first_use:{key_id}', '1', ex=ttl, nx=True))
    except Exception as exc:  # noqa: BLE001 - telemetry dedupe must never fail auth
        logger.warning('mcp key first-use claim failed error=%s', type(exc).__name__)
        return True


@try_catch_decorator
def cache_mcp_api_key_auth_context(
    hashed_key: str,
    user_id: str,
    scopes: Optional[List[str]] = None,
    key_id: Optional[str] = None,
    app_id: Optional[str] = None,
    memory_grant_seeded: bool = True,
    auth_context_version: int = MCP_API_KEY_AUTH_CONTEXT_VERSION,
    ttl: int = 3600,
    agent: Optional[str] = None,
) -> bool:
    """Caches the user_id, key identity, and scopes for a given MCP API key.

    ``agent`` is a telemetry label (config.mcp_agents); it never affects auth.
    """
    cache_data = {
        "user_id": user_id,
        "scopes": scopes,
        "key_id": key_id,
        "app_id": app_id,
        "memory_grant_seeded": memory_grant_seeded,
        "auth_context_version": auth_context_version,
    }
    if agent:
        cache_data["agent"] = agent
    return api_key_cache.fill_if_active(
        r,
        "mcp",
        hashed_key,
        [(f'mcp_api_key_auth:{hashed_key}', json.dumps(cache_data)), (f'mcp_api_key:{hashed_key}', user_id)],
        ttl,
    )


@try_catch_decorator
def get_cached_mcp_api_key_user_id(hashed_key: str) -> Optional[str]:
    """Retrieves the user_id for a given hashed MCP API key from cache."""
    auth_context = get_cached_mcp_api_key_auth_context(hashed_key)
    return auth_context.get("user_id") if auth_context else None


def read_cached_mcp_api_key_auth_context(hashed_key: str) -> ApiKeyCacheReadResult:
    """Read auth context while distinguishing cache absence from failure."""
    return api_key_cache.read_context(r, "mcp", hashed_key)


def get_cached_mcp_api_key_auth_context(hashed_key: str) -> Optional[Dict[str, Any]]:
    """Compatibility adapter returning data only for a successful cache hit."""
    result = read_cached_mcp_api_key_auth_context(hashed_key)
    return result.data if result.mode == ApiKeyCacheReadMode.HIT else None


def delete_cached_mcp_api_key_strict(hashed_key: str) -> bool:
    """Confirm the revocation fence, then purge both MCP positive cache keys."""
    api_key_cache.mark_revoked(r, "mcp", hashed_key)
    r.delete(f'mcp_api_key:{hashed_key}', f'mcp_api_key_auth:{hashed_key}')
    return True


# ******************************************************
# ****************** DEV API KEYS **********************
# ******************************************************


@try_catch_decorator
def cache_dev_api_key(
    hashed_key: str,
    user_id: str,
    scopes: Optional[List[str]] = None,
    ttl: int = 3600,
    key_id: Optional[str] = None,
    app_id: Optional[str] = None,
    auth_context_version: int = DEV_API_KEY_AUTH_CONTEXT_VERSION,
) -> bool:
    """Caches Developer API key auth context for uid-only and memory app/key authorization."""
    cache_data = {
        "user_id": user_id,
        "scopes": scopes,
        "key_id": key_id,
        "app_id": app_id,
        "auth_context_version": auth_context_version,
    }
    return api_key_cache.fill_if_active(
        r, "dev", hashed_key, [(f'dev_api_key:{hashed_key}', json.dumps(cache_data))], ttl
    )


def read_cached_dev_api_key_data(hashed_key: str) -> ApiKeyCacheReadResult:
    """Read auth context while distinguishing cache absence from failure."""
    return api_key_cache.read_context(r, "dev", hashed_key)


def get_cached_dev_api_key_data(hashed_key: str) -> Optional[Dict[str, Any]]:
    """Compatibility adapter returning data only for a successful cache hit."""
    result = read_cached_dev_api_key_data(hashed_key)
    return result.data if result.mode == ApiKeyCacheReadMode.HIT else None


def delete_cached_dev_api_key_strict(hashed_key: str) -> bool:
    """Confirm the revocation fence, then purge the Developer positive cache."""
    api_key_cache.mark_revoked(r, "dev", hashed_key)
    r.delete(f'dev_api_key:{hashed_key}')
    return True


# ******************************************************
# **************** DATA MIGRATION STATUS ***************
# ******************************************************


def set_migration_status(
    uid: str,
    status: str,
    processed: Optional[int] = None,
    total: Optional[int] = None,
    error: Optional[str] = None,
) -> None:
    key = f"migration_status:{uid}"
    data: Dict[str, Any] = {"status": status}
    if processed is not None:
        data["processed"] = processed
    if total is not None:
        data["total"] = total
    if error is not None:
        data["error"] = error

    r.set(key, json.dumps(data), ex=3600)  # Expire after 1 hour


# ******************************************************
# ******************* AUTH SESSION *********************
# ******************************************************


@try_catch_decorator
def set_auth_session(session_id: str, session_data: Dict[str, Any], ttl: int = 600) -> None:
    """Store auth session data with expiration (default 10 minutes)"""
    r.set(f'auth_session:{session_id}', json.dumps(session_data), ex=ttl)


@try_catch_decorator
def consume_auth_session(session_id: str) -> Optional[Dict[str, Any]]:
    """Take an auth session once, even across concurrent callbacks."""
    data = r.getdel(f'auth_session:{session_id}')
    if not data:
        return None
    loaded: object = json.loads(data.decode('utf-8'))
    return cast(Dict[str, Any], loaded) if isinstance(loaded, dict) else None


@try_catch_decorator
def set_auth_code(auth_code: str, firebase_token: str, ttl: int = 300) -> None:
    """Store auth code with Firebase token (default 5 minutes)"""
    r.set(f'auth_code:{auth_code}', firebase_token, ex=ttl)


@try_catch_decorator
def consume_auth_code(auth_code: str) -> Optional[str]:
    """Consume a single-use auth code, returning its data exactly once.

    Redeeming must be one atomic operation: a separate GET then DELETE lets two
    concurrent exchanges of the same code each read the value before either
    delete runs. GETDEL removes it atomically, so a later exchange sees None.
    """
    token = r.getdel(f'auth_code:{auth_code}')
    return token.decode('utf-8') if token else None


# ******************************************************
# ************** CREDIT LIMIT NOTIFICATIONS ************
# ******************************************************


def set_credit_limit_notification_sent(uid: str, ttl: int = 60 * 60 * 24) -> None:
    """Cache that credit limit notification was sent to user (24 hours TTL by default)"""
    r.set(f'users:{uid}:credit_limit_notification_sent', '1', ex=ttl)


def has_credit_limit_notification_been_sent(uid: str) -> bool:
    """Check if credit limit notification was already sent to user recently"""
    return r.exists(f'users:{uid}:credit_limit_notification_sent')


def set_silent_user_notification_sent(uid: str, ttl: int = 60 * 60 * 24) -> None:
    """Cache that silent user notification was sent to user (24 hours TTL by default)"""
    r.set(f'users:{uid}:silent_notification_sent', '1', ex=ttl)


def has_silent_user_notification_been_sent(uid: str) -> bool:
    """Check if silent user notification was already sent to user recently"""
    return r.exists(f'users:{uid}:silent_notification_sent')


def try_acquire_byok_llm_error_notification_lock(uid: str, provider: str, reason: str, ttl: int = 60 * 60 * 24) -> bool:
    """Return True once per BYOK provider/error reason per TTL window."""
    return bool(r.set(f'users:{uid}:byok_llm_error:{provider}:{reason}', '1', ex=ttl, nx=True))


def release_byok_llm_error_notification_lock(uid: str, provider: str, reason: str) -> None:
    """Release the dedupe lock so a failed notification can be retried."""
    r.delete(f'users:{uid}:byok_llm_error:{provider}:{reason}')


PAYMENT_RECOVERY_NOTIFICATION_TTL_SECONDS = 90 * 24 * 60 * 60


def claim_payment_recovery_notification(uid: str, invoice_id: str) -> bool:
    """Atomically claim one recovery push per owner and current Stripe invoice.

    The 90-day bound comfortably covers Stripe webhook retries and dunning while
    allowing a distinct later invoice its own notification. Unlike the optional
    webhook event ledger, this marker also dedupes different event IDs for the
    same invoice. Redis errors deliberately propagate so the webhook remains
    retryable and cannot send without a confirmed claim.
    """
    key = f'users:{uid}:payment_recovery_notification:{invoice_id}'
    return claim_key(r, key, PAYMENT_RECOVERY_NOTIFICATION_TTL_SECONDS)


def payment_recovery_notification_claimed(uid: str, invoice_id: str) -> bool:
    """Read-only twin of ``claim_payment_recovery_notification``. Errors propagate."""
    return bool(r.exists(f'users:{uid}:payment_recovery_notification:{invoice_id}'))


TRIAL_ENDING_NOTIFICATION_TTL_SECONDS = 60 * 24 * 60 * 60
TRIAL_ENDING_NOTIFICATION_PENDING_TTL_SECONDS = 5 * 60
_CLAIM_TRIAL_ENDING_NOTIFICATION = """
if redis.call('EXISTS', KEYS[1]) == 1 then return 2 end
local current = redis.call('GET', KEYS[2])
if current == ARGV[1] then return 1 end
if current then return 0 end
redis.call('SET', KEYS[2], ARGV[1], 'EX', ARGV[2])
return 1
"""


def _trial_ending_notification_key(uid: str, subscription_id: str, trial_end: int) -> str:
    return f'users:{uid}:trial_ending_notification:{subscription_id}:{trial_end}'


def claim_trial_ending_notification(uid: str, subscription_id: str, trial_end: int) -> tuple[str, Optional[str]]:
    """Atomically claim one trial-ending reminder per subscription and trial end.

    Returns ``('claimed', token)``, ``('pending', None)`` for another in-flight send, or
    ``('sent', None)`` for a completed/legacy claim. The short pending TTL recovers even
    when a failed delivery cannot release its lock; successful delivery gets the longer
    sent TTL. An extended trial earns its own key. Retrying the same atomic claim with the
    same token makes a lost Redis reply distinguishable from another worker's claim.
    """
    key = _trial_ending_notification_key(uid, subscription_id, trial_end)
    token = secrets.token_hex(16)
    args = (
        _CLAIM_TRIAL_ENDING_NOTIFICATION,
        2,
        key,
        f'{key}:pending',
        token,
        TRIAL_ENDING_NOTIFICATION_PENDING_TTL_SECONDS,
    )
    try:
        outcome = r.eval(*args)
    except Exception as error:
        try:
            outcome = r.eval(*args)
        except Exception:
            raise error from None
    if outcome == 2:
        return 'sent', None
    if outcome == 1:
        return 'claimed', token
    return 'pending', None


def release_trial_ending_notification_claim(uid: str, subscription_id: str, trial_end: int, token: str) -> bool:
    """Release a failed delivery's claim without deleting another worker's claim."""
    key = f'{_trial_ending_notification_key(uid, subscription_id, trial_end)}:pending'
    return bool(
        r.eval(
            "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) else return 0 end",
            1,
            key,
            token,
        )
    )


def complete_trial_ending_notification_claim(uid: str, subscription_id: str, trial_end: int, token: str) -> bool:
    """Replace this worker's pending claim with the durable sent marker atomically."""
    pending_key = f'{_trial_ending_notification_key(uid, subscription_id, trial_end)}:pending'
    sent_key = _trial_ending_notification_key(uid, subscription_id, trial_end)
    return bool(
        r.eval(
            "if redis.call('GET', KEYS[1]) == ARGV[1] then "
            "redis.call('SET', KEYS[2], '1', 'EX', ARGV[2]); "
            "redis.call('DEL', KEYS[1]); return 1; else return 0; end",
            2,
            pending_key,
            sent_key,
            token,
            TRIAL_ENDING_NOTIFICATION_TTL_SECONDS,
        )
    )


# ******************************************************
# ******** CONVERSATION SUMMARY APP IDS ****************
# ******************************************************

CONVERSATION_SUMMARY_APPS_KEY = 'conversation_summary_app_ids'


@try_catch_decorator
def get_conversation_summary_app_ids() -> List[str]:
    """Get list of conversation summary app IDs from Redis"""
    app_ids = r.smembers(CONVERSATION_SUMMARY_APPS_KEY)
    return [app_id.decode('utf-8') if isinstance(app_id, bytes) else app_id for app_id in app_ids] if app_ids else []


@try_catch_decorator
def add_conversation_summary_app_id(app_id: str) -> bool:
    """Add an app ID to the conversation summary apps set"""
    result = r.sadd(CONVERSATION_SUMMARY_APPS_KEY, app_id)
    return result > 0


@try_catch_decorator
def remove_conversation_summary_app_id(app_id: str) -> bool:
    """Remove an app ID from the conversation summary apps set"""
    result = r.srem(CONVERSATION_SUMMARY_APPS_KEY, app_id)
    return result > 0


# ******************************************************
# *************** RATE LIMITING ************************
# ******************************************************

# Lua script: atomic increment + TTL in a single round-trip.
# Returns [current_count, ttl_remaining].  Sets TTL on first hit
# and self-heals any key that lost its TTL (prevents permanent buckets).
_RATE_LIMIT_LUA = r.register_script("""
local key = KEYS[1]
local window = tonumber(ARGV[1])
local current = redis.call('INCR', key)
if current == 1 then
    redis.call('EXPIRE', key, window)
end
local ttl = redis.call('TTL', key)
if ttl < 0 then
    redis.call('EXPIRE', key, window)
    ttl = window
end
return {current, ttl}
""")

# Proactive LLM calls need a reversible reservation: provider/schema failures
# must not consume a user's successful-completion allowance. Unlike the legacy
# increment-first limiter, a rejected reservation does not inflate the counter,
# so releasing one admitted request remains exact under concurrency.
_RATE_LIMIT_RESERVE_LUA = r.register_script("""
local key = KEYS[1]
local window = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local current = tonumber(redis.call('GET', key) or '0')
local ttl = redis.call('TTL', key)
if current >= limit then
    if ttl < 0 then
        redis.call('EXPIRE', key, window)
        ttl = window
    end
    return {0, current, ttl}
end
current = redis.call('INCR', key)
if current == 1 or ttl < 0 then
    redis.call('EXPIRE', key, window)
    ttl = window
end
if ARGV[3] then
    local now = redis.call('TIME')
    local expires_at = now[1] * 1000 + math.floor(now[2] / 1000) + redis.call('PTTL', key)
    return {1, current, ttl, expires_at}
end
return {1, current, ttl}
""")

_RATE_LIMIT_RELEASE_LUA_SOURCE = """
local key = KEYS[1]
if ARGV[1] then
    local ttl = redis.call('PTTL', key)
    local now = redis.call('TIME')
    if ttl < 0 or now[1] * 1000 + math.floor(now[2] / 1000) + ttl ~= tonumber(ARGV[1]) then
        return 0
    end
end
local current = tonumber(redis.call('GET', key) or '0') or 0
if current <= 1 then
    redis.call('DEL', key)
    return 0
end
local remaining = tonumber(redis.call('DECR', key) or '0') or 0
if remaining <= 0 then
    redis.call('DEL', key)
    return 0
end
return remaining
"""
_RATE_LIMIT_RELEASE_LUA = r.register_script(_RATE_LIMIT_RELEASE_LUA_SOURCE)


def check_rate_limit(key: str, policy: str, max_requests: int, window: int) -> tuple[bool, int, int]:
    """Check per-key rate limit using a single atomic Lua call.

    Args:
        key: Rate limit subject (uid, ip, app_id:uid).
        policy: Policy name (used in Redis key namespace).
        max_requests: Maximum requests allowed in the window (after boost).
        window: Window size in seconds.

    Returns:
        (allowed, remaining, retry_after_seconds)
    """
    redis_key = f'rl:{policy}:{key}'
    redis_client = request_deadline_redis_client()
    if redis_client is r:
        current, ttl = _RATE_LIMIT_LUA(keys=[redis_key], args=[window])
    else:
        current, ttl = _RATE_LIMIT_LUA(keys=[redis_key], args=[window], client=redis_client)
    remaining = max(0, max_requests - current)
    allowed = current <= max_requests
    retry_after = max(0, ttl) if not allowed else 0
    return allowed, remaining, retry_after


def reserve_rate_limit(
    key: str, policy: str, max_requests: int, window: int, *, redis_client: Any = None
) -> tuple[bool, int, int]:
    """Atomically reserve one reversible slot without counting denied attempts.

    Returns (allowed, remaining, reset_seconds); denied attempts never increment.
    """
    redis_key = f'rl:{policy}:{key}'
    admitted, current, ttl = _RATE_LIMIT_RESERVE_LUA(keys=[redis_key], args=[window, max_requests], client=redis_client)
    allowed = bool(admitted)
    remaining = max(0, max_requests - current)
    reset_seconds = max(0, int(ttl))
    return allowed, remaining, reset_seconds


def reserve_rate_limit_slot(key: str, policy: str, max_requests: int, window: int) -> tuple[bool, int, int | None]:
    """Reserve a slot and capture its bucket expiry for a guarded refund."""
    result = _RATE_LIMIT_RESERVE_LUA(
        keys=[f'rl:{policy}:{key}'], args=[window, max_requests, 1], client=request_deadline_redis_client()
    )
    return bool(result[0]), max(0, int(result[2])), int(result[3]) if result[0] else None


def release_rate_limit(key: str, policy: str, *, expires_at_ms: int | None = None) -> None:
    """Release one previously admitted reversible rate-limit slot."""
    redis_key = f'rl:{policy}:{key}'
    if expires_at_ms is None:
        _RATE_LIMIT_RELEASE_LUA(keys=[redis_key], args=[])
    else:
        _RATE_LIMIT_RELEASE_LUA(keys=[redis_key], args=[expires_at_ms], client=request_deadline_redis_client())


# Atomic TTS rate-limit: burst (sliding-window ZSET) + daily char counter.
# Returns [status, retry_after_seconds]:
#   0 = allow, 1 = burst exceeded, 2 = daily char limit exceeded.
# Burst uses a sorted set keyed by timestamp-ms for sliding-window accuracy,
# trimmed on every call (O(log n)). Daily char counter auto-expires at midnight
# UTC (caller passes seconds_until_midnight_utc as the TTL).
_TTS_RATE_LIMIT_LUA = r.register_script("""
local burst_key = KEYS[1]
local daily_key = KEYS[2]
local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local burst_limit = tonumber(ARGV[3])
local char_count = tonumber(ARGV[4])
local daily_limit = tonumber(ARGV[5])
local daily_ttl = tonumber(ARGV[6])

redis.call('ZREMRANGEBYSCORE', burst_key, 0, now_ms - window_ms)
local burst_current = redis.call('ZCARD', burst_key)
if burst_current >= burst_limit then
    return {1, math.floor(window_ms / 1000)}
end

local daily_current = tonumber(redis.call('GET', daily_key) or '0')
if daily_current + char_count > daily_limit then
    return {2, daily_ttl}
end

redis.call('ZADD', burst_key, now_ms, now_ms .. ':' .. math.random())
redis.call('PEXPIRE', burst_key, window_ms)
local new_daily = redis.call('INCRBY', daily_key, char_count)
if new_daily == char_count then
    redis.call('EXPIRE', daily_key, daily_ttl)
end
return {0, 0}
""")


def _seconds_until_next_midnight(tz: Optional[Any]) -> int:
    now = datetime.now(tz or timezone.utc)
    tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(1, int((tomorrow - now).total_seconds()))


def check_tts_rate_limit(
    uid: str,
    char_count: int,
    burst_limit: int = 50,
    burst_window_secs: int = 60,
    daily_char_limit: int = 10_000,
    tz: Optional[Any] = None,
) -> tuple[int, int]:
    """Atomic per-user TTS rate limit check.

    Returns (status, retry_after_seconds) where status is:
        0  — allow
        1  — burst window exceeded
        2  — daily character limit exceeded
       -1  — Redis error (paid TTS must refuse the request)
    """
    try:
        burst_key = f'tts:burst:{uid}'
        today = datetime.now(tz or timezone.utc).strftime('%Y%m%d')
        daily_key = f'tts:chars:{uid}:{today}'
        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        window_ms = burst_window_secs * 1000
        daily_ttl = _seconds_until_next_midnight(tz)
        result = _TTS_RATE_LIMIT_LUA(
            keys=[burst_key, daily_key],
            args=[now_ms, window_ms, burst_limit, char_count, daily_char_limit, daily_ttl],
        )
        return int(result[0]), int(result[1])
    except Exception as e:
        logger.error(f'check_tts_rate_limit: redis error uid={uid}: {e}')
        return -1, 0


def check_tts_rate_limit_for_user(
    uid: str,
    char_count: int,
    burst_limit: int = 50,
    burst_window_secs: int = 60,
    daily_char_limit: int = 10_000,
) -> tuple[int, int]:
    """check_tts_rate_limit with the user's own day resolved here.

    resolve_user_timezone reads Firestore, so it must run inside the executor
    this is handed to, never on the event loop of an async route.
    """
    from zoneinfo import ZoneInfo
    from database.notifications import resolve_user_timezone

    try:
        tz = ZoneInfo(resolve_user_timezone(uid))
    except Exception:
        tz = timezone.utc
    return check_tts_rate_limit(
        uid,
        char_count,
        burst_limit=burst_limit,
        burst_window_secs=burst_window_secs,
        daily_char_limit=daily_char_limit,
        tz=tz,
    )


def try_acquire_listen_lock(uid: str, ttl: int = 7) -> bool:
    """Atomically try to acquire listen rate limit lock. Returns True if acquired (not rate limited), False if already rate limited."""
    result = r.set(f'users:{uid}:listen_rate_limit', '1', ex=ttl, nx=True)
    return result is not None


def try_acquire_client_device_write_lock(uid: str, client_device_id: str, ttl: int = 600) -> bool:
    """Throttle client_devices registry upserts to once per (uid, device) every `ttl` seconds."""
    try:
        result = request_deadline_redis_client().set(
            f'users:{uid}:client_device_write:{client_device_id}', '1', ex=ttl, nx=True
        )
        return result is not None
    except Exception:
        return True


def try_acquire_user_platform_write_lock(uid: str, platform: str, ttl: int = 600) -> bool:
    """Return True once every `ttl` seconds per (uid, platform) to throttle
    `last_active_platform` writes on chatty endpoints. The platform is part of
    the key so switching platforms bypasses the throttle and records the
    change immediately.
    """
    try:
        result = request_deadline_redis_client().set(f'users:{uid}:platform_write:{platform}', '1', ex=ttl, nx=True)
        return result is not None
    except Exception:
        # Fail-open: if Redis is down, let the caller write through. Firestore
        # merge is idempotent, so worst case we write more often than intended.
        return True


def set_persona_update_timestamp(uid: str, tz: Optional[Any] = None) -> Optional[str]:
    """Mark that user has updated personas (expires at the user's next midnight). Returns the mark.

    None: there is one already, for example of a refresh that started at the same moment.

    A UTC expiry frees the gate mid-afternoon west of UTC, which hands the user a
    second persona regeneration inside one of their days.
    """
    from datetime import time as _time

    zone = tz or timezone.utc
    now = datetime.now(zone)
    tomorrow = datetime.combine(now.date() + timedelta(days=1), _time.min, tzinfo=zone)
    ttl = max(1, int((tomorrow - now).total_seconds()))
    mark = uuid4().hex
    return mark if r.set(f'users:{uid}:persona_updated', mark, ex=ttl, nx=True) else None


def clear_persona_update_timestamp(uid: str, mark: Optional[str] = None) -> None:
    """Let the next persona refresh run today. With ``mark``, only while no other refresh has set its own."""
    if mark is None:
        r.delete(f'users:{uid}:persona_updated')
    else:
        release_token_lock(f'users:{uid}:persona_updated', mark)


def can_update_persona(uid: str) -> bool:
    """Check if user can update personas (not updated since their last midnight)"""
    return not r.exists(f'users:{uid}:persona_updated')


# ******************************************************
# *************** SPEECH PROFILE CACHE *****************
# ******************************************************


@try_catch_decorator
def set_speech_profile_duration(uid: str, duration: float) -> None:
    """Cache speech profile duration (write-ahead on upload)"""
    _cache_set_fail_open(f'users:{uid}:speech_profile_duration', str(duration), None)


def delete_speech_profile_duration(uid: str) -> None:
    """Erase the cached duration; account wipe must retry a failed delete."""
    r.delete(f'users:{uid}:speech_profile_duration')


@try_catch_decorator
def get_speech_profile_duration(uid: str) -> Optional[float]:
    """Read the cached speech profile duration in seconds (0.0 if unset; None if
    the read itself fails, per try_catch_decorator's fail-open contract)."""
    val = r.get(f'users:{uid}:speech_profile_duration')
    if not val:
        return 0.0
    return float(val.decode() if isinstance(val, bytes) else val)


# ******************************************************
# ************ DAILY SUMMARY NOTIFICATIONS *************
# ******************************************************


# ******************************************************
# *************** TASK SHARING TOKENS ******************
# ******************************************************

TASK_SHARE_TTL = 60 * 60 * 24 * 30  # 30 days


@try_catch_decorator
def store_task_share(token: str, uid: str, display_name: str, task_ids: List[str]) -> None:
    """Store a task share token in Redis with 30-day TTL."""
    data = json.dumps({"uid": uid, "display_name": display_name, "task_ids": task_ids})
    return r.set(f'task_share:{token}', data, ex=TASK_SHARE_TTL)


@try_catch_decorator
def get_task_share(token: str) -> Optional[Dict[str, Any]]:
    """Get task share data by token. Returns None if expired or not found."""
    data = r.get(f'task_share:{token}')
    if data:
        loaded: object = json.loads(data)
        return cast(Dict[str, Any], loaded) if isinstance(loaded, dict) else None
    return None


@try_catch_decorator
def try_accept_task_share(token: str, uid: str) -> bool:
    """Atomically mark a task share as accepted. Returns True on first acceptance, False if already accepted."""
    return claim_member(r, f'task_share:{token}:accepted', uid, TASK_SHARE_TTL)


def undo_accept_task_share(token: str, uid: str) -> None:
    """Rollback a task share acceptance (best-effort). Used when post-claim validation fails."""
    key = f'task_share:{token}:accepted'
    r.srem(key, uid)


CHAT_SHARE_TTL = 60 * 60 * 24 * 30  # 30 days


def store_chat_share(token: str, uid: str, display_name: str, message_ids: List[str]) -> None:
    """Store a chat share token in Redis with 30-day TTL."""
    data = json.dumps({"uid": uid, "display_name": display_name, "message_ids": message_ids})
    return r.set(f'chat_share:{token}', data, ex=CHAT_SHARE_TTL)


@try_catch_decorator
def get_chat_share(token: str) -> Optional[Dict[str, Any]]:
    """Get chat share data by token. Returns None if expired or not found."""
    data = r.get(f'chat_share:{token}')
    if data:
        loaded: object = json.loads(data)
        return cast(Dict[str, Any], loaded) if isinstance(loaded, dict) else None
    return None


def try_acquire_daily_summary_lock(uid: str, date: str, ttl: int = 60 * 60 * 2) -> bool:
    """Atomically acquire lock BEFORE expensive LLM work. Returns True if acquired, False if another job instance already holds it."""
    return claim_key(r, f'users:{uid}:daily_summary_lock:{date}', ttl)


def try_acquire_ai_profile_refresh_lock(uid: str, ttl: int = 10 * 60) -> bool:
    """Exclusive in-progress AI-profile refresh for one owner; released when the run ends."""
    return claim_key(r, f'users:{uid}:ai_profile_refresh_lock', ttl)


# The cooldown value also records independent demand while a conversation
# attempt is active. One key keeps admission and handoff atomic across pods.
_AI_PROFILE_ADMIT = """
if redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[2], 'NX') then
    return 1
end
local owner = redis.call('GET', KEYS[1])
if ARGV[1] == '1' and owner and string.match(owner, '^conversation:[0-9a-f]+$') then
    redis.call('SET', KEYS[1], owner .. ':pending', 'KEEPTTL')
end
return 0
"""

_AI_PROFILE_SETTLE = """
local owner = redis.call('GET', KEYS[1])
local pending = owner == ARGV[1] .. ':pending'
if owner ~= ARGV[1] and not pending then
    return 0
end
if ARGV[2] == 'source_fenced' then
    if pending then
        redis.call('SET', KEYS[1], ARGV[1] .. ':independent', 'KEEPTTL')
        return 1
    end
    redis.call('DEL', KEYS[1])
elseif ARGV[2] == 'clear' then
    redis.call('DEL', KEYS[1])
else
    redis.call('SET', KEYS[1], '1', 'KEEPTTL')
end
return 0
"""


def try_acquire_ai_profile_auto_cooldown(uid: str, ttl: int = 60 * 60, *, token: str | None = None) -> bool:
    """Admit an automatic attempt or record independent demand on an active conversation attempt."""
    owner = '1' if token is None else f'conversation:{token}'
    return bool(r.eval(_AI_PROFILE_ADMIT, 1, f'users:{uid}:ai_profile_auto_cooldown', owner, ttl))


def settle_ai_profile_auto_cooldown(uid: str, token: str, *, source_fenced: bool) -> bool:
    """Settle only our attempt and reserve the cooldown for any owed independent retry."""
    outcome = 'source_fenced' if source_fenced else 'settled'
    return bool(
        r.eval(_AI_PROFILE_SETTLE, 1, f'users:{uid}:ai_profile_auto_cooldown', f'conversation:{token}', outcome)
    )


def finish_ai_profile_auto_retry(uid: str, token: str, *, clear: bool) -> None:
    """Release or settle the handoff only while it still owns the cooldown."""
    outcome = 'clear' if clear else 'settled'
    r.eval(_AI_PROFILE_SETTLE, 1, f'users:{uid}:ai_profile_auto_cooldown', f'conversation:{token}:independent', outcome)


def release_ai_profile_refresh_lock(uid: str) -> None:
    r.delete(f'users:{uid}:ai_profile_refresh_lock')


def try_acquire_daily_wear_lock(uid: str, date: str, ttl: int = 60 * 60 * 24) -> bool:
    """At most one wear FCM per uid per UTC day. True iff this caller may send."""
    result = r.set(f'users:{uid}:daily_wear_lock:{date}', '1', ex=ttl, nx=True)
    return result is not None


def try_mark_capture_day(uid: str, day: str, ttl: int = 8 * 24 * 60 * 60) -> bool:
    """First completed conversation for this uid and captured UTC day. True iff this caller is first.

    Runs on the conversation persist path, so it uses the client with bounded waits.
    """
    result = _REQUEST_DEADLINE_REDIS_CLIENT.set(f'users:{uid}:capture_day:{day}', '1', ex=ttl, nx=True)
    return result is not None


def release_capture_day(uid: str, day: str) -> None:
    """Give the day back when its mark was not accepted, so a later conversation sends it."""
    _REQUEST_DEADLINE_REDIS_CLIENT.delete(f'users:{uid}:capture_day:{day}')


def release_daily_summary_lock(uid: str, date: str) -> None:
    """Release a day lock this process took but did not spend on generation.

    The 2h TTL exists to stop two workers doing the same LLM work, not to bar the day.
    A holder that declines before the LLM call (no conversations yet, nothing transcribed)
    has done nothing worth protecting, and keeping the key would block every later attempt
    — including the on-demand button and the cron tick that would have caught the day once
    it had content.
    """
    try:
        r.delete(f'users:{uid}:daily_summary_lock:{date}')
    except Exception as error:
        logger.warning('Failed to release daily summary lock uid=%s date=%s: %s', uid, date, error)


_NOTIFICATIONS_JOB_RUN_LOCK_KEY = 'notifications_job:run_lock'
# Compare-and-delete: a late release from a timed-out execution must not drop a
# newer run's lock. Same Lua shape as the rate-limit scripts above.
_RELEASE_NOTIFICATIONS_JOB_RUN_LOCK_LUA = r.register_script("""
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
else
    return 0
end
""")


def release_token_lock(key: str, token: str) -> None:
    """Release a shared Redis lease only while the caller's token owns it."""
    client = request_deadline_redis_client()
    if client is r:
        _RELEASE_NOTIFICATIONS_JOB_RUN_LOCK_LUA(keys=[key], args=[token])
    else:
        _RELEASE_NOTIFICATIONS_JOB_RUN_LOCK_LUA(keys=[key], args=[token], client=client)


def try_acquire_notifications_job_run_lock(token: str, ttl: int = 55 * 60) -> bool:
    """Coalesce overlapping hourly notification runs (task timeout: 3600s).

    True only when this token acquires the lease.
    """
    result = r.set(_NOTIFICATIONS_JOB_RUN_LOCK_KEY, token, ex=ttl, nx=True)
    return result is not None


def release_notifications_job_run_lock(token: str) -> None:
    """Token-fenced release; Redis failures leave expiry to the TTL."""
    try:
        release_token_lock(_NOTIFICATIONS_JOB_RUN_LOCK_KEY, token)
    except Exception as error:
        logger.warning('Failed to release notifications job run lock: %s', error)


@try_catch_decorator
def set_credits_invalidation_signal(uid: str, ttl: int = 120) -> None:
    """Signal active WebSocket sessions to refresh credits immediately.

    Called when subscription changes (Stripe webhook, upgrade, etc.).
    Active transcribe loops check this on each 60s tick and force a Firestore refresh.
    TTL is 2 min — long enough for all streams to see it on their next 60s tick.
    Uses GET (not GETDEL) so multiple concurrent streams all see the signal.
    """
    request_deadline_redis_client().set(f'credits_invalidated:{uid}', '1', ex=ttl)


@try_catch_decorator
def check_credits_invalidation(uid: str) -> bool:
    """Check if credits need immediate refresh.

    Returns True if invalidation signal is present (caller should refresh).
    Uses GET (not GETDEL) so all concurrent streams for the same user see the signal.
    The signal auto-expires via its TTL.
    """
    result = r.get(f'credits_invalidated:{uid}')
    return result is not None


# ******************************************************
# *************** GOAL RATE LIMITING *******************
# ******************************************************


def try_acquire_goal_extraction_lock(uid: str, ttl: int = 300) -> bool:
    """Per-user rate limit for goal extraction. Returns True if acquired (not rate limited)."""
    result = r.set(f'users:{uid}:goal_extraction_lock', '1', ex=ttl, nx=True)
    return result is not None


def try_acquire_conversation_goal_lock(uid: str, conversation_id: str, ttl: int = 3600) -> bool:
    """Idempotency lock: one goal extraction per conversation. Returns True if acquired."""
    return claim_key(r, f'users:{uid}:conv_goal_lock:{conversation_id}', ttl)


def release_conversation_goal_lock(uid: str, conversation_id: str) -> None:
    """Release a failed goal attempt so a durable first-open retry can rerun it."""
    try:
        r.delete(f'users:{uid}:conv_goal_lock:{conversation_id}')
    except Exception as error:
        logger.warning('Failed to release conversation goal lock uid=%s conv=%s: %s', uid, conversation_id, error)


# ******************************************************
# ************ SCREEN FRAME EGRESS (contract §5/§6) *****
# ******************************************************


def try_consume_screen_frame_jti(jti: str, ttl: int = APPROVAL_JTI_CONSUME_TTL_SECONDS) -> bool:
    """Atomically consume a one-use approval jti. Returns True the first time a
    given jti is seen, False on any replay. This is the writer's sole replay
    defense (contract §5: "atomically consume jti (Redis SETNX with TTL)
    before writing") — it must run before any bytes are written to GCS.
    """
    return claim_key(r, f'screen_frame:jti:{jti}', ttl)


def reserve_screen_frame_adjudication_attempt(
    uid: str, purpose: str, attempt_id: str, fingerprint: str, ttl: int = 86400
) -> Optional[str]:
    """Atomically claim an (uid, purpose, attempt_id) idempotency slot.

    Returns None if this is the first time this attempt has been seen (the
    caller now owns processing it and must call
    store_screen_frame_adjudication_response when done). Returns the
    previously-stored fingerprint otherwise, so the caller can tell an
    identical retry (same fingerprint — replay the stored response) from a
    genuinely different request reusing the same attempt_id (different
    fingerprint — 409).
    """
    key = f'screen_frame:adjudication:{uid}:{purpose}:{attempt_id}'
    payload = _serialize_cache_value({'fingerprint': fingerprint, 'response': None, 'claim': uuid4().hex})
    if claim_key(r, key, ttl, value=payload):
        return None
    existing = _deserialize_cache_value(r.get(key))
    if not isinstance(existing, dict):
        return None
    return existing.get('fingerprint')


def get_screen_frame_adjudication_response(uid: str, purpose: str, attempt_id: str) -> Any:
    """Return the stored response for a completed attempt, or None if the
    attempt is unknown or still in flight (reserved but not yet stored)."""
    key = f'screen_frame:adjudication:{uid}:{purpose}:{attempt_id}'
    existing = _deserialize_cache_value(r.get(key))
    if not isinstance(existing, dict):
        return None
    return existing.get('response')


def store_screen_frame_adjudication_response(
    uid: str, purpose: str, attempt_id: str, fingerprint: str, response: Any, ttl: int = 86400
) -> None:
    """Record the finished response for an attempt already reserved above."""
    key = f'screen_frame:adjudication:{uid}:{purpose}:{attempt_id}'
    payload = _serialize_cache_value({'fingerprint': fingerprint, 'response': response})
    r.set(key, payload, ex=ttl)
