"""Redis connection construction without product database or business imports."""

import asyncio
import os
import time
from random import uniform
from threading import Lock
from typing import Any, cast

import redis
import redis.asyncio

from config.backend_sync_workers import worker_budget

_MAXCLIENTS_REFUSAL = 'max number of clients reached'
_PRIMARY_CONNECTIONS = 32
_AUXILIARY_CONNECTIONS = 4
_sync_pools: dict[tuple[tuple[str, Any], ...], Any] = {}
_sync_pools_lock = Lock()


def _pool_limits(socket_timeout: float | None) -> tuple[int, float]:
    # redis-py 5.0.8 annotates pool timeouts as integers. Both checkout
    # implementations pass them to wait functions that accept fractions.
    if socket_timeout is None:
        return worker_budget(_PRIMARY_CONNECTIONS), 0.1
    return worker_budget(_AUXILIARY_CONNECTIONS), min(socket_timeout / 5, 0.1)


def _connect_retry_delays(socket_timeout: float | None) -> tuple[float, ...]:
    if socket_timeout is not None:
        return (min(socket_timeout / 5, 0.01),)
    return (0.05, 0.1, 0.2)


class _Connection(redis.Connection):
    def connect(self) -> None:
        # Redis sends this refusal during connection setup. Retrying here leaves
        # command execution alone, including writes with an ambiguous outcome.
        for delay in _connect_retry_delays(self.socket_timeout):
            try:
                return super().connect()
            except redis.ConnectionError as error:
                if str(error) != _MAXCLIENTS_REFUSAL:
                    raise
                time.sleep(uniform(delay / 2, delay))
        super().connect()


class _AsyncConnection(redis.asyncio.Connection):
    async def connect(self) -> None:
        for delay in _connect_retry_delays(self.socket_timeout):
            try:
                return await super().connect()
            except redis.ConnectionError as error:
                if str(error) != _MAXCLIENTS_REFUSAL:
                    raise
                await asyncio.sleep(uniform(delay / 2, delay))
        await super().connect()


def redis_username_kwargs(env_prefix: str = 'REDIS_DB_') -> dict[str, str]:
    """Name the store's ACL user only when its deployment sets one.

    Unset or blank returns nothing, so each caller keeps the login it sends today.
    """
    username = os.getenv(f'{env_prefix}USERNAME', '').strip()
    return {'username': username} if username else {}


def redis_connection_kwargs(*, health_check_interval: int = 30, env_prefix: str = 'REDIS_DB_') -> dict[str, Any]:
    port_env = os.getenv(f'{env_prefix}PORT')
    kwargs = {
        'host': cast(str, os.getenv(f'{env_prefix}HOST')),
        'port': int(port_env) if port_env is not None else 6379,
        'username': 'default',
        'password': os.getenv(f'{env_prefix}PASSWORD'),
        'health_check_interval': health_check_interval,
        **redis_username_kwargs(env_prefix),
    }
    return kwargs


def create_shared_redis_client(**kwargs: Any) -> Any:
    """Share connections within each endpoint, credential and deadline profile."""
    key = tuple(sorted(kwargs.items()))
    with _sync_pools_lock:
        pool = _sync_pools.get(key)
        if pool is None:
            limit, checkout_timeout = _pool_limits(kwargs.get('socket_timeout'))
            pool = redis.BlockingConnectionPool(
                connection_class=_Connection,
                max_connections=limit,
                timeout=checkout_timeout,  # pyright: ignore[reportArgumentType]
                **kwargs,
            )
            _sync_pools[key] = pool
    # A context-managed caller must not disconnect the shared pool on exit.
    return redis.Redis(connection_pool=pool)


def create_bounded_redis_client(timeout_seconds: float, *, env_prefix: str = 'REDIS_DB_') -> Any:
    kwargs = redis_connection_kwargs(env_prefix=env_prefix)
    kwargs['socket_connect_timeout'] = timeout_seconds
    kwargs['socket_timeout'] = timeout_seconds
    return create_shared_redis_client(**kwargs)


def create_async_redis_client(**kwargs: Any) -> Any:
    """Give each async singleton its own pool and shutdown lifecycle."""
    limit, checkout_timeout = _pool_limits(kwargs.get('socket_timeout'))
    pool = redis.asyncio.BlockingConnectionPool(
        connection_class=_AsyncConnection,
        max_connections=limit,
        timeout=checkout_timeout,  # pyright: ignore[reportArgumentType]
        **kwargs,
    )
    return redis.asyncio.Redis.from_pool(pool)
