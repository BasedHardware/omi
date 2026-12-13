import asyncio
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from database import voice_chat_wake as wake


@pytest.mark.asyncio
async def test_read_and_publish_are_scoped_to_same_user(monkeypatch):
    fake = AsyncMock()
    key = wake._stream('user-a')
    ids = [str(uuid4()), str(uuid4())]
    fake.xread.return_value = [(key, [('100-1', {'id': ids[0]}), ('101-0', {'id': ids[1]})])]
    monkeypatch.setattr(wake, 'get_async_redis_client', AsyncMock(return_value=fake))
    await wake.publish_voice_message('user-a', ids[0])
    fake.xadd.assert_awaited_once_with(key, {'id': ids[0]}, maxlen=64, approximate=False, nomkstream=True)
    assert await wake.wait_for_voice('user-a', '99-0', 4) == ('101-0', ids)
    fake.xread.assert_awaited_once_with({key: '99-0'}, count=64, block=4000)
    fake.xread.return_value = []
    assert await wake.wait_for_voice('user-b', '101-0', 4) == ('101-0', [])
    assert fake.xread.await_args.args[0] == {wake._stream('user-b'): '101-0'}
    assert key != wake._stream('user-b')


@pytest.mark.asyncio
async def test_disconnect_and_failure_release_the_waiter(monkeypatch):
    subscribed = asyncio.Event()

    async def wait(*args, **kwargs):
        subscribed.set()
        await asyncio.Future()

    fake = AsyncMock()
    fake.xread.side_effect = wait
    monkeypatch.setattr(wake, 'get_async_redis_client', AsyncMock(return_value=fake))
    job = asyncio.create_task(wake.wait_for_voice('user-a', '0-1', 4))
    await subscribed.wait()
    with pytest.raises(wake.WaitUnavailable):
        await wake.wait_for_voice('user-a', '0-1', 4)
    job.cancel()
    with pytest.raises(asyncio.CancelledError):
        await job
    fake.xread.side_effect = RedisConnectionError('down')
    with pytest.raises(wake.WaitUnavailable):
        await wake.wait_for_voice('user-a', '0-1', 4)
    assert not wake._waiting
    fake.xadd.side_effect = RedisConnectionError('down')
    await wake.publish_voice_message('user-a', str(uuid4()))
