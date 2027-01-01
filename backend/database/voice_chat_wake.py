"""Brief, opt-in wake history. Only IDs of stored messages and conversations enter Redis."""

import asyncio
import hashlib
import logging
from time import monotonic
from typing import Any, Literal, Optional

from redis.exceptions import RedisError, TimeoutError as RedisTimeoutError

from database.redis_db import get_async_redis_client, r
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

# Create a small stream on the first authenticated wait. Refresh the lease only
# on a consumer read; voice uploads cannot create or prolong capture.
_OPEN = """
if redis.call('EXISTS',KEYS[1]) == 0 then
  redis.call('XADD',KEYS[1],'0-1','init','1')
end
redis.call('EXPIRE',KEYS[1],120)
return 1
"""
# Each distinct chat account can pin one connection. Leave 24 of the 32 primary pool slots for other work.
_waiting: set[str] = set()
_MAX_WAITING = 8
_RETRY_SECONDS = 0.1
# An agent that takes the button listens all day. It looks once a second and holds no connection in between.
_listening: set[str] = set()
_MAX_LISTENING = 40
_LOOK_SECONDS = 1.0
# Tells a conversation from a message in an agent's stream.
CONVERSATION_PREFIX = 'conversation:'


def _stream(uid: str) -> str:
    return 'chat:voice-wake:' + hashlib.sha256(uid.encode()).hexdigest()


def _inbox_stream(uid: str, key_id: str) -> str:
    return 'chat:voice-inbox:' + hashlib.sha256(f'{uid}:{key_id}'.encode()).hexdigest()


async def publish_voice_message(uid: str, message_id: str) -> None:
    await _publish(_stream(uid), message_id)


async def publish_voice_inbox_message(uid: str, key_id: str, message_id: str) -> bool:
    """Wake only the agent holding ``key_id``. False when Redis did not take the notice."""
    return await _publish(_inbox_stream(uid, key_id), message_id)


def publish_voice_inbox_message_sync(uid: str, key_id: str, message_id: str) -> None:
    """Wake the agent holding ``key_id`` from a worker thread. Best effort."""
    try:
        r.xadd(_inbox_stream(uid, key_id), {'id': message_id}, maxlen=64, approximate=False, nomkstream=True)
    except RedisError as exc:
        logger.warning('voice inbox wake unavailable exception=%s', type(exc).__name__)


def publish_conversation_ready(uid: str, key_id: str, conversation_id: str) -> None:
    """Tell the agent holding ``key_id`` that a conversation can be read. Best effort.

    Blocking on purpose: conversations finish on worker threads, and the async client belongs to the serving loop.
    """
    fields = {'id': CONVERSATION_PREFIX + conversation_id}
    try:
        r.xadd(_inbox_stream(uid, key_id), fields, maxlen=64, approximate=False, nomkstream=True)
    except RedisError as exc:
        logger.warning('conversation wake unavailable exception=%s', type(exc).__name__)


async def _publish(stream: str, message_id: str) -> bool:
    try:
        async with asyncio.timeout(0.25):
            redis = await get_async_redis_client()
            try:
                await redis.xadd(stream, {'id': message_id}, maxlen=64, approximate=False, nomkstream=True)
            except RuntimeError as exc:
                if not _is_closed_transport(exc):
                    raise
                # Nothing was sent, and redis-py closed that connection: the next command opens a new one.
                await redis.xadd(stream, {'id': message_id}, maxlen=64, approximate=False, nomkstream=True)
        return True
    except (RedisError, TimeoutError, RuntimeError) as exc:
        # The message is stored already, so a dead connection must not fail the reply.
        if isinstance(exc, RuntimeError) and not _is_closed_transport(exc):
            raise
        record_fallback(
            component='sync_dispatch',
            from_mode='receipt_wait',
            to_mode='status_poll',
            reason='enqueue_failed',
            outcome='degraded',
        )
        return False


class WaitUnavailable(Exception):
    def __init__(
        self, reason: Literal['duplicate_key', 'instance_slots', 'redis_error', 'redis_timeout', 'closed_transport']
    ):
        super().__init__(reason)
        self.reason = reason

    def log_refusal(self, route: Literal['chat', 'voice-inbox']) -> None:
        # Redis errors may contain the stream or cursor. Only emit the class, never the message or traceback.
        logger.warning(
            'mcp_wait_unavailable route=%s reason=%s exception=%s',
            route,
            self.reason,
            type(self.__cause__).__name__ if self.__cause__ else 'none',
        )


def _is_closed_transport(error: RuntimeError) -> bool:
    message = str(error)
    return message.startswith('unable to perform operation on <TCPTransport closed=True ') and message.endswith(
        '; the handler is closed'
    )


async def wait_for_voice(uid: str, after: str, seconds: int) -> tuple[str, list[str]]:
    return await _wait(_stream(uid), after, seconds, _waiting, _MAX_WAITING)


async def wait_for_voice_inbox(uid: str, key_id: str, after: str, seconds: int) -> tuple[str, list[str]]:
    return await _wait(_inbox_stream(uid, key_id), after, seconds, _listening, _MAX_LISTENING, _LOOK_SECONDS)


async def _wait(
    key: str, after: str, seconds: int, active: set[str], limit: int, look_seconds: Optional[float] = None
) -> tuple[str, list[str]]:
    if key in active:
        raise WaitUnavailable('duplicate_key')
    if len(active) >= limit:
        raise WaitUnavailable('instance_slots')
    active.add(key)
    try:
        deadline = monotonic() + seconds
        async with asyncio.timeout(seconds + 2):
            batches = await _poll(key, after, deadline, look_seconds)
        ids = []
        for _, rows in batches:
            for cursor, fields in rows:
                after = cursor
                if 'id' in fields:
                    ids.append(fields['id'])
        return after, ids
    except TimeoutError as exc:
        raise WaitUnavailable('redis_timeout') from exc
    finally:
        active.remove(key)


async def _poll(key: str, after: str, deadline: float, look_seconds: Optional[float]) -> Any:
    # Retry the whole read once, including pool checkout, with the original cursor and deadline.
    retried = False
    while True:
        try:
            redis = await get_async_redis_client()
            batches = await _read(redis, key, after, deadline, block=look_seconds is None)
            while look_seconds is not None and not batches and monotonic() + look_seconds < deadline:
                await asyncio.sleep(look_seconds)
                batches = await _read(redis, key, after, deadline, block=False, opened=True)
            return batches
        except (RedisError, TimeoutError, RuntimeError) as exc:
            if isinstance(exc, RuntimeError) and not _is_closed_transport(exc):
                raise
            if retried or monotonic() + _RETRY_SECONDS >= deadline:
                if isinstance(exc, RuntimeError):
                    raise WaitUnavailable('closed_transport') from exc
                if isinstance(exc, (TimeoutError, RedisTimeoutError)):
                    raise WaitUnavailable('redis_timeout') from exc
                raise WaitUnavailable('redis_error') from exc
            retried = True
            await asyncio.sleep(_RETRY_SECONDS)


async def _read(redis: Any, key: str, after: str, deadline: float, *, block: bool, opened: bool = False) -> Any:
    async with redis.client() as client:
        try:
            if not opened:
                await client.eval(_OPEN, 1, key)
            if not block:
                return await client.xread({key: after}, count=64)
            block_ms = int((deadline - monotonic()) * 1000)
            if block_ms <= 0:
                raise TimeoutError  # Redis BLOCK 0 waits forever.
            return await client.xread({key: after}, count=64, block=block_ms)
        except RuntimeError as exc:
            # Evict before returning this slot to the shared pool, even on the last attempt.
            if _is_closed_transport(exc) and client.connection is not None:
                await client.connection.disconnect(nowait=True)
            raise
