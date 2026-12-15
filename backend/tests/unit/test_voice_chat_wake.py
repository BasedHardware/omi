import asyncio
from unittest.mock import AsyncMock, MagicMock, Mock
from uuid import uuid4

import pytest
from redis.asyncio import BlockingConnectionPool, Connection, Redis
from redis.exceptions import ConnectionError as RedisConnectionError

from database import voice_chat_wake as wake


@pytest.fixture
def redis_client(monkeypatch):
    fake = AsyncMock()
    fake.client = MagicMock()
    fake.client.return_value.__aenter__.return_value = fake
    monkeypatch.setattr(wake, 'get_async_redis_client', AsyncMock(return_value=fake))
    return fake


@pytest.mark.asyncio
async def test_read_and_publish_are_scoped_to_same_user(redis_client):
    fake = redis_client
    key = wake._stream('user-a')
    ids = [str(uuid4()), str(uuid4())]
    fake.xread.return_value = [(key, [('100-1', {'id': ids[0]}), ('101-0', {'id': ids[1]})])]
    await wake.publish_voice_message('user-a', ids[0])
    fake.xadd.assert_awaited_once_with(key, {'id': ids[0]}, maxlen=64, approximate=False, nomkstream=True)
    assert await wake.wait_for_voice('user-a', '99-0', 4) == ('101-0', ids)
    fake.xread.assert_awaited_once_with({key: '99-0'}, count=64, block=4000)
    fake.xread.return_value = []
    assert await wake.wait_for_voice('user-b', '101-0', 4) == ('101-0', [])
    assert fake.xread.await_args.args[0] == {wake._stream('user-b'): '101-0'}
    assert key != wake._stream('user-b')


@pytest.mark.asyncio
async def test_disconnect_and_failure_release_the_waiter(redis_client):
    subscribed = asyncio.Event()

    async def wait(*args, **kwargs):
        subscribed.set()
        await asyncio.Future()

    fake = redis_client
    fake.xread.side_effect = wait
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
    fake.xread.side_effect = RuntimeError('unexpected client state')
    with pytest.raises(RuntimeError, match='unexpected client state'):
        await wake.wait_for_voice('user-a', '0-1', 4)
    assert not wake._waiting
    fake.xadd.side_effect = RedisConnectionError('down')
    await wake.publish_voice_message('user-a', str(uuid4()))


@pytest.mark.asyncio
@pytest.mark.parametrize('failed_command', ['EVAL', 'XREAD'])
async def test_closed_transport_is_replaced_before_next_wait(monkeypatch, failed_command):
    writers = []

    class StubConnection(Connection):
        async def connect(self):
            if not self.is_connected:
                self._reader = Mock()
                self._writer = Mock(wait_closed=AsyncMock())
                writers.append(self._writer)

        async def can_read_destructive(self):
            return False

        async def send_command(self, command, *args, **kwargs):
            if command == failed_command and self._writer is writers[0]:
                # Inject the failure above redis-py's send cleanup so this test
                # also fails if the wake path translates the error without cleaning up.
                raise RuntimeError(
                    'unable to perform operation on <TCPTransport closed=True reading=False 0x1234>; the handler is closed'
                )

        async def read_response(self, **kwargs):
            return []

    pool = BlockingConnectionPool(connection_class=StubConnection, max_connections=1)
    async with Redis.from_pool(pool) as redis:
        monkeypatch.setattr(wake, 'get_async_redis_client', AsyncMock(return_value=redis))
        with pytest.raises(wake.WaitUnavailable):
            await wake.wait_for_voice('user-a', '0-1', 4)
        assert len(writers) == 1
        writers[0].close.assert_called_once_with()

        assert await wake.wait_for_voice('user-b', '0-1', 4) == ('0-1', [])
        assert len(writers) == 2
