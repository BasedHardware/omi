"""Hermetic construction tests for the shared Redis client factories."""

import asyncio

import pytest
from redis.exceptions import ConnectionError

import database.redis_db as redis_db
from database import redis_connection


@pytest.mark.asyncio
async def test_async_redis_client_uses_shared_config_and_is_cached(monkeypatch):
    built = []

    class _Recorder:
        def __init__(self, **kwargs):
            built.append(kwargs)

    monkeypatch.setattr(redis_db, '_async_redis_client', None)
    monkeypatch.setattr(redis_db, 'create_async_redis_client', _Recorder)
    monkeypatch.setenv('REDIS_DB_HOST', 'redis.internal')
    monkeypatch.setenv('REDIS_DB_PORT', '6380')
    monkeypatch.setenv('REDIS_DB_PASSWORD', 'cache-secret')

    first = await redis_db.get_async_redis_client()
    second = await redis_db.get_async_redis_client()

    assert first is second
    assert len(built) == 1
    assert built[0] == {
        'host': 'redis.internal',
        'port': 6380,
        'username': 'default',
        'password': 'cache-secret',
        'health_check_interval': 0,
        'decode_responses': True,
    }


def test_bounded_factory_reexport_uses_shared_minimal_connection_config(monkeypatch):
    monkeypatch.setenv('REDIS_DB_HOST', 'synthetic-redis.internal')
    monkeypatch.setenv('REDIS_DB_PORT', '6381')
    monkeypatch.setenv('REDIS_DB_PASSWORD', 'synthetic-cache-secret')
    with redis_db.create_bounded_redis_client(0.1) as first:
        pool = first.connection_pool
        assert pool.max_connections == 4
        assert pool.connection_kwargs == {
            'host': 'synthetic-redis.internal',
            'port': 6381,
            'username': 'default',
            'password': 'synthetic-cache-secret',
            'health_check_interval': 30,
            'socket_connect_timeout': 0.1,
            'socket_timeout': 0.1,
        }
    second = redis_db.create_bounded_redis_client(0.1)
    assert second.connection_pool is pool
    assert not first.auto_close_connection_pool
    assert redis_db.create_bounded_redis_client(0.2).connection_pool is not pool
    monkeypatch.setenv('REDIS_DB_PASSWORD', 'other-synthetic-secret')
    assert redis_db.create_bounded_redis_client(0.1).connection_pool is not pool


def test_supervised_sync_workers_split_connection_budget(monkeypatch):
    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    monkeypatch.setenv('OMI_BACKEND_SYNC_WORKERS', '2')
    monkeypatch.setenv('OMI_SYNC_WORKER_DIRECTORY', '/unused')
    assert redis_connection.create_shared_redis_client(host='worker.example').connection_pool.max_connections == 16
    assert redis_connection.create_async_redis_client(host='worker.example').connection_pool.max_connections == 16
    assert redis_connection.create_async_redis_client(socket_timeout=0.5).connection_pool.max_connections == 2


@pytest.mark.asyncio
@pytest.mark.parametrize('async_client', [False, True])
async def test_maxclients_handshake_retries_but_an_unanswered_write_is_not_replayed(async_client):
    connections = 0
    writes = []
    handlers = set()

    async def serve(reader, writer):
        nonlocal connections
        task = asyncio.current_task()
        handlers.add(task)
        connections += 1
        refused = connections == 1
        try:
            while line := await reader.readline():
                args = []
                for _ in range(int(line[1:])):
                    length = int((await reader.readline())[1:])
                    args.append((await reader.readexactly(length + 2))[:-2])
                if refused:
                    writer.write(b'-ERR max number of clients reached\r\n')
                    await writer.drain()
                    return
                if args[0] == b'INCRBY':
                    writes.append(args[1])
                    if args[1] == b'ambiguous':
                        return
                    writer.write(b':1\r\n')
                else:
                    writer.write(b'+OK\r\n')
                await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()
            handlers.discard(task)

    server = await asyncio.start_server(serve, '127.0.0.1', 0)
    async with server:
        kwargs = {
            'host': '127.0.0.1',
            'port': server.sockets[0].getsockname()[1],
            'socket_connect_timeout': 0.5,
            'socket_timeout': 0.5,
        }
        if async_client:
            client = redis_connection.create_async_redis_client(**kwargs)
            async with client:
                assert await client.incr('recovered') == 1
                with pytest.raises(ConnectionError):
                    await client.incr('ambiguous')
        else:
            client = redis_connection.create_shared_redis_client(**kwargs)
            try:
                assert await asyncio.to_thread(client.incr, 'recovered') == 1
                with pytest.raises(ConnectionError):
                    await asyncio.to_thread(client.incr, 'ambiguous')
            finally:
                client.connection_pool.disconnect()
        if handlers:
            await asyncio.wait_for(asyncio.gather(*handlers), timeout=1)
    assert connections == 2
    assert writes == [b'recovered', b'ambiguous']
