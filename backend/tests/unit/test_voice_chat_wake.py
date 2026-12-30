import asyncio
from contextlib import AsyncExitStack
from unittest.mock import AsyncMock, MagicMock, Mock
from uuid import uuid4

import pytest
from redis.asyncio import BlockingConnectionPool, Connection, Redis
from redis.exceptions import ConnectionError as RedisConnectionError

from database import redis_connection, voice_chat_wake as wake


@pytest.fixture
def redis_client(monkeypatch):
    fake = AsyncMock()
    fake.client = MagicMock()
    fake.client.return_value.__aenter__.return_value = fake
    monkeypatch.setattr(wake, 'get_async_redis_client', AsyncMock(return_value=fake))
    return fake


@pytest.mark.asyncio
async def test_read_and_publish_are_scoped_to_same_user(redis_client, monkeypatch):
    monkeypatch.setattr(wake, 'monotonic', lambda: 10.0)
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


CLOSED = 'unable to perform operation on <TCPTransport closed=True reading=False 0x1234>; the handler is closed'


@pytest.mark.asyncio
async def test_publish_replaces_a_closed_transport_and_never_raises_for_one(redis_client):
    redis_client.xadd.side_effect = [RuntimeError(CLOSED), '1-0']
    assert await wake.publish_voice_inbox_message('user-a', 'key-1', 'message-1') is True
    redis_client.xadd.side_effect = RuntimeError(CLOSED)
    assert await wake.publish_voice_inbox_message('user-a', 'key-1', 'message-1') is False
    redis_client.xadd.side_effect = RuntimeError('unexpected client state')
    with pytest.raises(RuntimeError, match='unexpected client state'):
        await wake.publish_voice_message('user-a', 'message-1')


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
            if command == failed_command and len(writers) <= 2:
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
        assert len(writers) == 2
        for writer in writers:
            writer.close.assert_called_once_with()
            writer.wait_closed.assert_not_awaited()

        assert await wake.wait_for_voice('user-b', '0-1', 4) == ('0-1', [])
        assert len(writers) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize('failed_command', ['eval', 'xread'])
async def test_closed_transport_retries_same_wait_with_remaining_time(redis_client, monkeypatch, failed_command):
    stale, fresh = MagicMock(), MagicMock()
    redis_client.client.side_effect = [stale, fresh]
    first = stale.__aenter__.return_value
    second = fresh.__aenter__.return_value
    monkeypatch.setattr(wake, 'monotonic', lambda: 10.0)

    async def fail(*args, **kwargs):
        monkeypatch.setattr(wake, 'monotonic', lambda: 11.5)
        raise RuntimeError(
            'unable to perform operation on <TCPTransport closed=True reading=False 0x1234>; the handler is closed'
        )

    getattr(first, failed_command).side_effect = fail
    second.xread.return_value = [('stream', [('101-0', {'id': 'voice-id'})])]

    assert await wake.wait_for_voice('user-a', '99-0', 4) == ('101-0', ['voice-id'])
    first.connection.disconnect.assert_awaited_once_with(nowait=True)
    stale.__aexit__.assert_awaited_once()
    script, _, key = first.eval.await_args.args
    second.eval.assert_awaited_once_with(script, 1, key)
    second.xread.assert_awaited_once_with({key: '99-0'}, count=64, block=2500)


@pytest.mark.asyncio
async def test_exhausted_wait_never_sends_block_zero(redis_client, monkeypatch):
    monkeypatch.setattr(wake, 'monotonic', Mock(side_effect=[10.0, 14.0, 14.0]))
    with pytest.raises(wake.WaitUnavailable):
        await wake.wait_for_voice('user-a', '0-1', 4)
    redis_client.xread.assert_not_awaited()


@pytest.mark.asyncio
async def test_inbox_wake_is_scoped_to_one_agent_key(redis_client):
    key = wake._inbox_stream('user-a', 'key-1')
    assert len({key, wake._inbox_stream('user-a', 'key-2'), wake._stream('user-a')}) == 3
    assert await wake.publish_voice_inbox_message('user-a', 'key-1', 'm1') is True
    redis_client.xadd.assert_awaited_once_with(key, {'id': 'm1'}, maxlen=64, approximate=False, nomkstream=True)
    redis_client.xread.return_value = [(key, [('5-0', {'id': 'm1'})])]
    assert await wake.wait_for_voice_inbox('user-a', 'key-1', '0-1', 4) == ('5-0', ['m1'])
    assert redis_client.xread.await_args.args[0] == {key: '0-1'}
    redis_client.xadd.side_effect = RedisConnectionError('down')
    assert await wake.publish_voice_inbox_message('user-a', 'key-1', 'm1') is False


@pytest.mark.asyncio
async def test_an_inbox_wait_looks_again_until_the_deadline_without_holding_a_connection(redis_client, monkeypatch):
    clock = [10.0]
    held = []

    async def sleep(seconds):
        held.append(redis_client.client.return_value.__aexit__.await_count == redis_client.xread.await_count)
        clock[0] += seconds

    monkeypatch.setattr(wake, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(wake.asyncio, 'sleep', sleep)
    redis_client.xread.side_effect = [[], [], [('stream', [('7-0', {'id': 'm1'})])]]
    assert await wake.wait_for_voice_inbox('user-a', 'key-1', '0-1', 20) == ('7-0', ['m1'])
    assert held == [True, True]
    assert all('block' not in call.kwargs for call in redis_client.xread.await_args_list)

    redis_client.xread.side_effect = None
    redis_client.xread.return_value = []
    for seconds, looks in ((0, 1), (3, 3)):
        redis_client.xread.reset_mock()
        redis_client.eval.reset_mock()
        assert await wake.wait_for_voice_inbox('user-a', 'key-1', '7-0', seconds) == ('7-0', [])
        assert (redis_client.xread.await_count, redis_client.eval.await_count) == (looks, 1)


@pytest.mark.asyncio
async def test_many_agents_listen_at_once_and_leave_the_chat_waits_alone(redis_client):
    redis_client.xread.return_value = []
    agents = [
        asyncio.create_task(wake.wait_for_voice_inbox('user-a', f'key-{index}', '0-1', 20))
        for index in range(wake._MAX_LISTENING)
    ]
    while len(wake._listening) < len(agents):
        await asyncio.sleep(0)
    for key in ('key-0', 'one-too-many'):
        with pytest.raises(wake.WaitUnavailable):
            await wake.wait_for_voice_inbox('user-a', key, '0-1', 20)
    assert await wake.wait_for_voice('user-a', '0-1', 4) == ('0-1', [])
    for agent in agents:
        agent.cancel()
    await asyncio.gather(*agents, return_exceptions=True)
    assert not wake._listening


@pytest.mark.asyncio
async def test_chat_waits_leave_three_quarters_of_the_primary_pool_free(monkeypatch):
    blocked = asyncio.Event()
    reads = 0

    async def xread(*args, **kwargs):
        nonlocal reads
        reads += 1
        if reads == 8:
            blocked.set()
        await asyncio.Future()

    # Exercise the real pool and single-connection client lifecycle without a network.
    monkeypatch.setattr(BlockingConnectionPool, 'ensure_connection', AsyncMock())
    monkeypatch.setattr(Redis, 'eval', AsyncMock())
    monkeypatch.setattr(Redis, 'xread', xread)
    async with redis_connection.create_async_redis_client() as redis:
        monkeypatch.setattr(wake, 'get_async_redis_client', AsyncMock(return_value=redis))
        jobs = [asyncio.create_task(wake.wait_for_voice(f'user-{i}', '0-1', 20)) for i in range(8)]
        try:
            await asyncio.wait_for(blocked.wait(), timeout=1)
            with pytest.raises(wake.WaitUnavailable, match='duplicate_key'):
                await wake.wait_for_voice('user-0', '0-1', 20)
            with pytest.raises(wake.WaitUnavailable, match='instance_slots'):
                await wake.wait_for_voice('user-8', '0-1', 20)
            async with AsyncExitStack() as other_work:
                for _ in range(24):
                    await other_work.enter_async_context(redis.client())
        finally:
            for job in jobs:
                job.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)
    assert not wake._waiting


@pytest.mark.asyncio
@pytest.mark.parametrize('failure', ['client', 'eval', 'xread'])
async def test_redis_blip_recovers_with_original_cursor_and_remaining_budget(redis_client, monkeypatch, failure):
    clock = [10.0]
    monkeypatch.setattr(wake, 'monotonic', lambda: clock[0])

    async def sleep(seconds):
        assert 0 < seconds < 1
        clock[0] += seconds

    monkeypatch.setattr(wake.asyncio, 'sleep', sleep)
    rows = [('stream', [('101-0', {'id': 'voice-id'})])]
    redis_client.xread.return_value = rows
    if failure == 'client':
        wake.get_async_redis_client.side_effect = [RedisConnectionError(), redis_client]
    elif failure == 'eval':
        redis_client.eval.side_effect = [TimeoutError(), 1]
    else:
        redis_client.xread.side_effect = [RedisConnectionError(), rows]

    assert await wake.wait_for_voice('user-a', '99-0', 4) == ('101-0', ['voice-id'])
    assert wake.get_async_redis_client.await_count == 2
    redis_client.xread.assert_awaited_with({wake._stream('user-a'): '99-0'}, count=64, block=3900)
    assert not wake._waiting


@pytest.mark.asyncio
async def test_inbox_retries_once_across_polls_and_never_delays_immediate_look(redis_client, monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr(wake.asyncio, 'sleep', sleep)
    redis_client.xread.side_effect = [[], RedisConnectionError(), [], RedisConnectionError()]
    with pytest.raises(wake.WaitUnavailable, match='redis_error'):
        await wake.wait_for_voice_inbox('user-a', 'key-1', '99-0', 20)
    assert redis_client.xread.await_count == 4
    assert not wake._listening

    sleep.reset_mock()
    redis_client.xread.side_effect = RedisConnectionError()
    with pytest.raises(wake.WaitUnavailable, match='redis_error'):
        await wake.wait_for_voice_inbox('user-a', 'key-1', '99-0', 0)
    sleep.assert_not_awaited()
