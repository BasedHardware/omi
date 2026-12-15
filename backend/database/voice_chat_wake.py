"""Brief, opt-in wake history. Only persisted voice message IDs enter Redis."""

import asyncio
import hashlib

from redis.exceptions import RedisError

from config.backend_sync_workers import worker_budget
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
_waiting: set[str] = set()


def _stream(uid: str) -> str:
    return 'chat:voice-wake:' + hashlib.sha256(uid.encode()).hexdigest()


async def publish_voice_message(uid: str, message_id: str) -> None:
    try:
        async with asyncio.timeout(0.25):
            redis = await get_async_redis_client()
            await redis.xadd(_stream(uid), {'id': message_id}, maxlen=64, approximate=False, nomkstream=True)
    except (RedisError, TimeoutError):
        record_fallback(
            component='sync_dispatch',
            from_mode='receipt_wait',
            to_mode='status_poll',
            reason='enqueue_failed',
            outcome='degraded',
        )


class WaitUnavailable(Exception):
    pass


def _is_closed_transport(error: RuntimeError) -> bool:
    message = str(error)
    return message.startswith('unable to perform operation on <TCPTransport closed=True ') and message.endswith(
        '; the handler is closed'
    )


async def wait_for_voice(uid: str, after: str, seconds: int) -> tuple[str, list[str]]:
    # Reserve only a fraction of the existing shared async Redis connection pool.
    if uid in _waiting or len(_waiting) >= worker_budget(4):
        raise WaitUnavailable
    _waiting.add(uid)
    try:
        key = _stream(uid)
        redis = await get_async_redis_client()
        async with asyncio.timeout(seconds + 2):
            # Keep ownership until the failed transport is cleared. Closing the
            # single-connection client then returns its slot to the shared pool.
            async with redis.client() as client:
                try:
                    await client.eval(_OPEN, 1, key)
                    batches = await client.xread({key: after}, count=64, block=seconds * 1000)
                except RuntimeError as exc:
                    if _is_closed_transport(exc) and client.connection is not None:
                        await client.connection.disconnect(nowait=True)
                    raise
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
        _waiting.remove(uid)
