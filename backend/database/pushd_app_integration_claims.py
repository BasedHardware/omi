"""Token-fenced ownership for realtime app integration work delegated by pushd.

Redis serializes claims and effect starts. The request hash and its effect fields
are retained for a day, so an expired lease can be taken over without replaying
an effect whose outcome is ambiguous.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from dataclasses import dataclass

from database import redis_db
from database.account_deletion_marker import account_deletion_blocks_user_work

LEASE_SECONDS = 90
RETENTION_SECONDS = 24 * 60 * 60

_CLAIM = """
local state = redis.call('HGET', KEYS[1], 'state')
local lease = tonumber(redis.call('HGET', KEYS[1], 'lease_until_ms') or '0')
local now = tonumber(ARGV[1])
if not state then
  redis.call('HSET', KEYS[1], 'state', 'accepted', 'owner', ARGV[3], 'lease_until_ms', now + tonumber(ARGV[2]))
  redis.call('PEXPIRE', KEYS[1], tonumber(ARGV[4]))
  return 1
end
if state ~= 'accepted' then return 2 end
if lease > now then return 2 end
redis.call('HSET', KEYS[1], 'owner', ARGV[3], 'lease_until_ms', now + tonumber(ARGV[2]))
redis.call('PEXPIRE', KEYS[1], tonumber(ARGV[4]))
return 1
"""

_CHECK = """
return redis.call('HGET', KEYS[1], 'state') == 'accepted'
  and redis.call('HGET', KEYS[1], 'owner') == ARGV[1]
  and tonumber(redis.call('HGET', KEYS[1], 'lease_until_ms') or '0') > tonumber(ARGV[2])
  and 1 or 0
"""

_REFRESH = """
if redis.call('HGET', KEYS[1], 'state') ~= 'accepted'
  or redis.call('HGET', KEYS[1], 'owner') ~= ARGV[1]
  or tonumber(redis.call('HGET', KEYS[1], 'lease_until_ms') or '0') <= tonumber(ARGV[2]) then return 0 end
redis.call('HSET', KEYS[1], 'lease_until_ms', tonumber(ARGV[2]) + tonumber(ARGV[3]))
redis.call('PEXPIRE', KEYS[1], tonumber(ARGV[4]))
return 1
"""

_BEGIN_EFFECT = """
if redis.call('HGET', KEYS[1], 'state') ~= 'accepted'
  or redis.call('HGET', KEYS[1], 'owner') ~= ARGV[1]
  or tonumber(redis.call('HGET', KEYS[1], 'lease_until_ms') or '0') <= tonumber(ARGV[2]) then return -1 end
local field = 'effect:' .. ARGV[3]
if redis.call('HEXISTS', KEYS[1], field) == 1 then return 0 end
redis.call('HSET', KEYS[1], field, 'started')
redis.call('PEXPIRE', KEYS[1], tonumber(ARGV[4]))
return 1
"""

_FINISH_EFFECT = """
if redis.call('HGET', KEYS[1], 'state') ~= 'accepted'
  or redis.call('HGET', KEYS[1], 'owner') ~= ARGV[1]
  or tonumber(redis.call('HGET', KEYS[1], 'lease_until_ms') or '0') <= tonumber(ARGV[2]) then return 0 end
local field = 'effect:' .. ARGV[3]
if redis.call('HGET', KEYS[1], field) ~= 'started' then return 0 end
redis.call('HSET', KEYS[1], field, 'done')
redis.call('PEXPIRE', KEYS[1], tonumber(ARGV[4]))
return 1
"""

_FINISH_REQUEST = """
if redis.call('HGET', KEYS[1], 'state') ~= 'accepted'
  or redis.call('HGET', KEYS[1], 'owner') ~= ARGV[1]
  or tonumber(redis.call('HGET', KEYS[1], 'lease_until_ms') or '0') <= tonumber(ARGV[2]) then return 0 end
redis.call('HSET', KEYS[1], 'state', ARGV[3], 'lease_until_ms', '0')
redis.call('PEXPIRE', KEYS[1], tonumber(ARGV[4]))
return 1
"""

_PUBLISH_EFFECT = """
if redis.call('HGET', KEYS[1], 'state') ~= 'accepted'
  or redis.call('HGET', KEYS[1], 'owner') ~= ARGV[1]
  or tonumber(redis.call('HGET', KEYS[1], 'lease_until_ms') or '0') <= tonumber(ARGV[2]) then return 0 end
local field = 'effect:' .. ARGV[3]
if redis.call('HGET', KEYS[1], field) ~= 'started' then return 0 end
redis.call('PUBLISH', ARGV[4], ARGV[5])
redis.call('HSET', KEYS[1], field, 'done')
redis.call('PEXPIRE', KEYS[1], tonumber(ARGV[6]))
return 1
"""

_GUARDED_SET = """
if redis.call('HGET', KEYS[1], 'state') ~= 'accepted'
  or redis.call('HGET', KEYS[1], 'owner') ~= ARGV[1]
  or tonumber(redis.call('HGET', KEYS[1], 'lease_until_ms') or '0') <= tonumber(ARGV[2]) then return 0 end
local field = 'effect:' .. ARGV[3]
if redis.call('HGET', KEYS[1], field) ~= 'started' then return 0 end
redis.call('SET', KEYS[2], ARGV[4], 'EX', tonumber(ARGV[5]))
redis.call('HSET', KEYS[1], field, 'done')
redis.call('PEXPIRE', KEYS[1], tonumber(ARGV[6]))
return 1
"""

_GUARDED_INCR = """
if redis.call('HGET', KEYS[1], 'state') ~= 'accepted'
  or redis.call('HGET', KEYS[1], 'owner') ~= ARGV[1]
  or tonumber(redis.call('HGET', KEYS[1], 'lease_until_ms') or '0') <= tonumber(ARGV[2]) then return 0 end
local field = 'effect:' .. ARGV[3]
if redis.call('HGET', KEYS[1], field) ~= 'started' then return 0 end
local count = redis.call('INCR', KEYS[2])
redis.call('EXPIRE', KEYS[2], tonumber(ARGV[4]))
redis.call('HSET', KEYS[1], field, 'done')
redis.call('PEXPIRE', KEYS[1], tonumber(ARGV[5]))
return count
"""


class AppIntegrationOwnershipLost(RuntimeError):
    """The request token no longer owns the live lease."""


class AppIntegrationAccountBlocked(RuntimeError):
    """Deletion is present or its authority could not be checked."""


@dataclass(frozen=True)
class Claim:
    uid: str
    request_id: str
    token: str


@dataclass(frozen=True)
class ClaimResult:
    claim: Claim | None
    duplicate: bool


def _key(uid: str, request_id: str) -> str:
    digest = hashlib.sha256(f'{uid}\0{request_id}'.encode('utf-8')).hexdigest()
    return f'pushd:app_integrations:v1:{digest}'


def request_key(uid: str, request_id: str) -> str:
    return _key(uid, request_id)


def _now_ms() -> int:
    return int(time.time() * 1000)


def claim(uid: str, request_id: str) -> ClaimResult:
    if not uid or not request_id or len(request_id) > 128:
        raise ValueError('uid and a bounded request_id are required')
    token = secrets.token_urlsafe(32)
    result = redis_db.r.eval(
        _CLAIM,
        1,
        _key(uid, request_id),
        _now_ms(),
        LEASE_SECONDS * 1000,
        token,
        RETENTION_SECONDS * 1000,
    )
    if int(result) == 1:
        return ClaimResult(Claim(uid, request_id, token), False)
    return ClaimResult(None, True)


def check_live(claim_value: Claim) -> None:
    try:
        if account_deletion_blocks_user_work(claim_value.uid, fresh=True):
            raise AppIntegrationAccountBlocked('account deletion blocks app integration work')
    except AppIntegrationAccountBlocked:
        raise
    except Exception as exc:
        raise AppIntegrationAccountBlocked('account deletion authority unavailable') from exc
    live = redis_db.r.eval(_CHECK, 1, _key(claim_value.uid, claim_value.request_id), claim_value.token, _now_ms())
    if int(live) != 1:
        raise AppIntegrationOwnershipLost('app integration request token is no longer live')


def refresh(claim_value: Claim) -> bool:
    try:
        if account_deletion_blocks_user_work(claim_value.uid, fresh=True):
            return False
    except Exception:
        return False
    result = redis_db.r.eval(
        _REFRESH,
        1,
        _key(claim_value.uid, claim_value.request_id),
        claim_value.token,
        _now_ms(),
        LEASE_SECONDS * 1000,
        RETENTION_SECONDS * 1000,
    )
    return int(result) == 1


def begin_effect(claim_value: Claim, effect_id: str) -> bool:
    check_live(claim_value)
    effect = hashlib.sha256(effect_id.encode('utf-8')).hexdigest()
    result = redis_db.r.eval(
        _BEGIN_EFFECT,
        1,
        _key(claim_value.uid, claim_value.request_id),
        claim_value.token,
        _now_ms(),
        effect,
        RETENTION_SECONDS * 1000,
    )
    if int(result) == -1:
        raise AppIntegrationOwnershipLost('app integration request token is no longer live')
    return int(result) == 1


def finish_effect(claim_value: Claim, effect_id: str) -> bool:
    effect = hashlib.sha256(effect_id.encode('utf-8')).hexdigest()
    result = redis_db.r.eval(
        _FINISH_EFFECT,
        1,
        _key(claim_value.uid, claim_value.request_id),
        claim_value.token,
        _now_ms(),
        effect,
        RETENTION_SECONDS * 1000,
    )
    return int(result) == 1


def finish_request(claim_value: Claim, *, failed: bool = False) -> bool:
    state = 'failed' if failed else 'done'
    result = redis_db.r.eval(
        _FINISH_REQUEST,
        1,
        _key(claim_value.uid, claim_value.request_id),
        claim_value.token,
        _now_ms(),
        state,
        RETENTION_SECONDS * 1000,
    )
    return int(result) == 1


def publish_effect(claim_value: Claim, effect_id: str, channel: str, payload: str) -> bool:
    effect = hashlib.sha256(effect_id.encode('utf-8')).hexdigest()
    result = redis_db.r.eval(
        _PUBLISH_EFFECT,
        1,
        _key(claim_value.uid, claim_value.request_id),
        claim_value.token,
        _now_ms(),
        effect,
        channel,
        payload,
        RETENTION_SECONDS * 1000,
    )
    return int(result) == 1


def publish_proactive_message(
    claim_value: Claim,
    app_id: str,
    title: str,
    message: str,
    conversation_id: str | None,
) -> None:
    """Publish a listen event atomically with the current request-token check."""
    check_live(claim_value)
    payload = json.dumps(
        {
            'uid': claim_value.uid,
            'app_id': app_id,
            'title': title,
            'message': message,
            'conversation_id': conversation_id,
        }
    )
    if not publish_effect(
        claim_value,
        f'app:{app_id}:listen_publish',
        redis_db.PROACTIVE_MESSAGE_CHANNEL,
        payload,
    ):
        raise AppIntegrationOwnershipLost('pushd app integration token cannot publish')


def guarded_set(claim_value: Claim, effect_id: str, key: str, value: str | int, ttl: int) -> bool:
    check_live(claim_value)
    effect = hashlib.sha256(effect_id.encode('utf-8')).hexdigest()
    result = redis_db.r.eval(
        _GUARDED_SET,
        2,
        _key(claim_value.uid, claim_value.request_id),
        key,
        claim_value.token,
        _now_ms(),
        effect,
        value,
        ttl,
        RETENTION_SECONDS * 1000,
    )
    return int(result) == 1


def guarded_incr(claim_value: Claim, effect_id: str, key: str, ttl: int) -> int:
    check_live(claim_value)
    effect = hashlib.sha256(effect_id.encode('utf-8')).hexdigest()
    result = redis_db.r.eval(
        _GUARDED_INCR,
        2,
        _key(claim_value.uid, claim_value.request_id),
        key,
        claim_value.token,
        _now_ms(),
        effect,
        ttl,
        RETENTION_SECONDS * 1000,
    )
    if int(result) <= 0:
        raise AppIntegrationOwnershipLost('pushd app integration token cannot increment')
    return int(result)


__all__ = [
    'AppIntegrationAccountBlocked',
    'AppIntegrationOwnershipLost',
    'Claim',
    'ClaimResult',
    'LEASE_SECONDS',
    'begin_effect',
    'check_live',
    'claim',
    'finish_effect',
    'finish_request',
    'guarded_incr',
    'guarded_set',
    'publish_effect',
    'publish_proactive_message',
    'request_key',
    'refresh',
]
