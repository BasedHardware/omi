"""Shared authenticated listen presence. Unknown, stale or mixed sessions require vendors.

Redis TIME owns leases. Stale members remain visible until explicit close or a
24-hour idle-key expiry: a failed heartbeat must never look like hidden demand.
No audio, transcript, credentials or user identifiers enter metric labels.
``owner_presence`` is the synchronous read of the same rule for callers off the event loop.
"""

import asyncio
import hashlib
import logging
import os
import time
from typing import Any, NamedTuple

import redis.asyncio as aioredis
from database.redis_connection import (
    create_async_redis_client,
    create_bounded_redis_client,
    redis_tls_kwargs,
    redis_username_kwargs,
)

from config.live_stt_state import stage
from utils.observability.fallback import record_fallback

# The one hidden-demand rule, shared by the heartbeat and the read below: 0 only when every member is
# hidden with a live lease (Redis TIME). A stale, malformed, unknown, visible or overflow member is not.
_VERDICT = """
local members = redis.call('HVALS', key)
for _, value in ipairs(members) do
  local state, expiry = string.match(value, '^(%a+):(%d+)$')
  if state ~= 'hidden' or not expiry or tonumber(expiry) <= now then return 1 end
end
return 0
"""

PRESENCE = """
local key = KEYS[1]
local id = ARGV[1]
local now = tonumber(redis.call('TIME')[1])
if ARGV[2] == 'close' then
  redis.call('HDEL', key, id)
  return 1
end
if redis.call('HEXISTS', key, id) == 0 and redis.call('HLEN', key) >= 32 then
  redis.call('HSET', key, 'overflow', 'unknown:' .. (now + 30))
  redis.call('EXPIRE', key, 86400)
  return 1
end
redis.call('HSET', key, id, ARGV[2] .. ':' .. (now + 30))
redis.call('EXPIRE', key, 86400)""" + _VERDICT

# Read-only classification of the same members. ``hidden`` is returned exactly when ``_VERDICT`` would return 0
# for a non-empty hash (every member hidden with a live lease); the other answers name why not.
READ = """
local key = KEYS[1]
local now = tonumber(redis.call('TIME')[1])
if redis.call('HLEN', key) == 0 then return 'no_entry' end
local stale = false
local unknown = false
for _, value in ipairs(redis.call('HVALS', key)) do
  local state, expiry = string.match(value, '^(%a+):(%d+)$')
  if not expiry then unknown = true
  elseif tonumber(expiry) <= now then stale = true
  elseif state == 'visible' then return 'visible'
  elseif state ~= 'hidden' then unknown = true end
end
if unknown then return 'unknown' end
if stale then return 'stale' end
return 'hidden'
"""
# What ``owner_presence`` answers: the READ classes plus the two that never reached Redis or failed there.
PRESENCE_CLASSES = ('hidden', 'visible', 'unknown', 'no_entry', 'stale', 'error', 'unconfigured')


class PresenceSnapshot(NamedTuple):
    visible: bool
    unavailable: bool = False
    # Bounded failure class (see error_class); empty when healthy.
    error: str = ''


logger = logging.getLogger(__name__)
_client: Any = None
_LOG_INTERVAL_SECONDS = 5.0
_last_logged: float | None = None
# Connect and read are each bounded by this, so one read costs at most about 0.5 s.
READ_TIMEOUT_SECONDS = 0.25
_last_read_unavailable: float | None = None


def error_class(exc: BaseException) -> str:
    """Closed set of failure classes; never exception text, which may carry host or key data."""
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError, aioredis.TimeoutError)):
        return 'timeout'
    if isinstance(exc, (aioredis.ConnectionError, ConnectionError, OSError)):
        return 'connection'
    if isinstance(exc, ValueError):
        return 'response'
    if isinstance(exc, aioredis.ResponseError):
        return 'redis_error'
    return 'other'


def _log_unavailable(kind: str) -> None:
    """One bounded line per process per interval, so an outage cannot flood logs."""
    global _last_logged
    now = time.monotonic()
    if _last_logged is not None and now - _last_logged < _LOG_INTERVAL_SECONDS:
        return
    _last_logged = now
    logger.warning('demand_presence_unavailable error_class=%s', kind)


def owner_key(name: str, uid: str) -> str:
    digest = hashlib.sha256(uid.encode()).hexdigest()
    return f'omi:live-stt:{name}:{stage()}:{digest}'


def _key(uid: str) -> str:
    return owner_key('demand-v1', uid)


async def update_presence(uid: str, socket_id: str, state: str) -> PresenceSnapshot:
    """Visible requires a vendor; dependency failures retain visible admission."""
    global _client
    if state not in {'hidden', 'visible', 'unknown', 'close'}:
        state = 'unknown'
    try:
        if _client is None:
            _client = create_async_redis_client(
                host=os.getenv('REDIS_DB_HOST') or 'localhost',
                port=int(os.getenv('REDIS_DB_PORT', '6379')),
                password=os.getenv('REDIS_DB_PASSWORD'),
                **redis_username_kwargs(),
                **redis_tls_kwargs(),
                socket_connect_timeout=0.1,
                socket_timeout=0.1,
                retry_on_timeout=False,
            )
        result = await asyncio.wait_for(_client.eval(PRESENCE, 1, _key(uid), socket_id, state), timeout=0.15)
        if type(result) is not int or result not in (0, 1):
            raise ValueError('Invalid demand presence result')
        return PresenceSnapshot(bool(result))
    except Exception as exc:
        kind = error_class(exc)
        _log_unavailable(kind)
        return PresenceSnapshot(True, unavailable=True, error=kind)


def owner_presence(uid: str) -> str:
    """The owner's listen presence by the heartbeat's rule, one of ``PRESENCE_CLASSES``. Never raises.

    Synchronous and bounded, for callers already off the event loop. ``hidden`` only when the owner has at least
    one member and every member is hidden with a live lease. ``visible`` / ``unknown`` (unknown, overflow or
    malformed member) / ``stale`` (an expired lease and nothing fresher that is visible or unknown) /
    ``no_entry`` (no member: no listen socket, a batch-preview session, an expired key) otherwise.
    ``unconfigured`` when the stage or Redis host is not set (no read), ``error`` when the read fails.
    """
    if stage() == 'unknown' or not os.getenv('REDIS_DB_HOST'):
        return 'unconfigured'
    try:
        result = create_bounded_redis_client(READ_TIMEOUT_SECONDS).eval(READ, 1, _key(uid))
        answer = result.decode() if isinstance(result, bytes) else result
        if answer not in PRESENCE_CLASSES[:5]:
            raise ValueError('Invalid demand presence result')
        return answer
    except Exception as exc:
        _read_unavailable(error_class(exc))
        return 'error'


def _read_unavailable(kind: str) -> None:
    """The read fails open (never hidden). One bounded event per process per interval, as for the heartbeat."""
    global _last_read_unavailable
    now = time.monotonic()
    if _last_read_unavailable is not None and now - _last_read_unavailable < _LOG_INTERVAL_SECONDS:
        return
    _last_read_unavailable = now
    logger.warning('demand_presence_read_unavailable error_class=%s', kind)
    record_fallback(
        component='conversations_v3',
        from_mode='demand_presence',
        to_mode='late_follow_up',
        reason='gate_unavailable',
        outcome='recovered',
    )
