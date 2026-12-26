"""Use the private test server for the voice wake stream, separate from sync auth fixtures."""
import asyncio
import os
from contextlib import contextmanager
from unittest.mock import patch


@contextmanager
def wake_stream(given):
    from redis.asyncio import Redis
    from database import voice_chat_wake as wake

    host, port = os.environ['REDIS_TEST_ADDR'].split(':')
    if host != '127.0.0.1':
        raise ValueError('record with scripts/with-redis.sh')
    options = dict(host=host, port=int(port), password=os.environ.get('REDIS_TEST_PASSWORD'), decode_responses=True)
    key = wake._inbox_stream('uid-test-w1', 'inbox-test-key')

    async def client():
        return Redis(**options)

    async def seed():
        async with Redis(**options) as db:
            if await db.exists(key):
                raise RuntimeError('record inbox waits serially on a fresh test server')
            for cursor, message in given['wake']:
                await db.xadd(key, {'id': message}, id=cursor)
            if given["wake"]:
                await db.expire(key, 30)

    async def snapshot():
        async with Redis(**options) as db:
            if not await db.exists(key):
                return {}
            return {key: {'type': await db.type(key), 'value': await db.xrange(key), 'ttl': await db.ttl(key)}}

    async def cleanup():
        async with Redis(**options) as db:
            await db.delete(key)

    asyncio.run(seed())
    try:
        with patch.object(wake, 'get_async_redis_client', client):
            yield lambda: asyncio.run(snapshot())
    finally:
        asyncio.run(cleanup())
