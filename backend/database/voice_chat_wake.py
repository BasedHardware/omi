"""Brief, opt-in wake history. Only persisted voice message IDs enter Redis."""

import asyncio
import hashlib
from time import monotonic
from typing import Any, Optional

from redis.exceptions import RedisError

from database.redis_db import get_async_redis_client
from utils.observability.fallback import record_fallback

# Create a small stream on the first authenticated wait. Refresh the lease only
# on a consumer read; voice uploads cannot create or prolong capture.
_OPEN = """
if redis.call('EXISTS',KEYS[1]) == 0 then
  redis.call('XADD',KEYS[1],'0-1','init','1')
end
redis.call('EXPIRE',KEYS[1],120)
return 1
"""
# A chat wait blocks in Redis and holds one connection of the shared async pool, so few may run at once.
_waiting: set[str] = set()
_MAX_WAITING = 4
# An agent that takes the button listens all day. It looks once a second and holds no connection in between.
_listening: set[str] = set()
_MAX_LISTENING = 40
_LOOK_SECONDS = 1.0


def _stream(uid: str) -> str:
    return 'chat:voice-wake:' + hashlib.sha256(uid.encode()).hexdigest()


def _inbox_stream(uid: str, key_id: str) -> str:
    return 'chat:voice-inbox:' + hashlib.sha256(f'{uid}:{key_id}'.encode()).hexdigest()


async def publish_voice_message(uid: str, message_id: str) -> None:
    await _publish(_stream(uid), message_id)


async def publish_voice_inbox_message(uid: str, key_id: str, message_id: str) -> bool:
    """Wake only the agent holding ``key_id``. False when Redis did not take the notice."""
    return await _publish(_inbox_stream(uid, key_id), message_id)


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
    pass


def _is_closed_transport(error: RuntimeError) -> bool:
    message = str(error)
    return message.startswith('unable to perform operation on <TCPTransport closed=True ') and message.endswith(
        '; the handler is closed'
    )


async def wait_for_voice(uid: str, after: str, seconds: int) -> tuple[str, list[str]]:
    # Reserve only a fraction of the existing shared async Redis connection pool.
    return await _wait(_stream(uid), after, seconds, _waiting, _MAX_WAITING)


async def wait_for_voice_inbox(uid: str, key_id: str, after: str, seconds: int) -> tuple[str, list[str]]:
    return await _wait(_inbox_stream(uid, key_id), after, seconds, _listening, _MAX_LISTENING, _LOOK_SECONDS)


async def _wait(
    key: str, after: str, seconds: int, active: set[str], limit: int, look_seconds: Optional[float] = None
) -> tuple[str, list[str]]:
    if key in active or len(active) >= limit:
        raise WaitUnavailable
    active.add(key)
    try:
        deadline = monotonic() + seconds
        redis = await get_async_redis_client()
        async with asyncio.timeout(seconds + 2):
            batches = await _read(redis, key, after, deadline, block=look_seconds is None)
            while look_seconds is not None and not batches and monotonic() + look_seconds < deadline:
                await asyncio.sleep(look_seconds)
                batches = await _read(redis, key, after, deadline, block=False, opened=True)
        ids = []
        for _, rows in batches:
            for cursor, fields in rows:
                after = cursor
                if 'id' in fields:
                    ids.append(fields['id'])
        return after, ids
    except RuntimeError as exc:
        if not _is_closed_transport(exc):
            raise
        raise WaitUnavailable from exc
    except (RedisError, TimeoutError) as exc:
        raise WaitUnavailable from exc
    finally:
        active.remove(key)


async def _read(redis: Any, key: str, after: str, deadline: float, *, block: bool, opened: bool = False) -> Any:
    retried = False
    while True:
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
                if not _is_closed_transport(exc):
                    raise
                # Evict before returning this slot to the shared pool, even on the last attempt.
                if client.connection is not None:
                    await client.connection.disconnect(nowait=True)
                if retried or monotonic() >= deadline:
                    raise
                retried = True
