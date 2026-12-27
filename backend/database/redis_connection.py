"""Redis connection construction without product database or business imports."""

import asyncio
from functools import lru_cache
import math
import os
import ssl
import time
from random import uniform
from threading import Lock
from typing import Any, cast

import redis
import redis.asyncio

_MAXCLIENTS_REFUSAL = 'max number of clients reached'
_PRIMARY_CONNECTIONS = 32
_AUXILIARY_CONNECTIONS = 4
_DEFAULT_SYNC_SOCKET_TIMEOUT_S = 2.0
_sync_pools: dict[tuple[tuple[str, Any], ...], Any] = {}
_sync_pools_lock = Lock()
_TLS_ON = frozenset(('1', 'true', 'yes', 'on'))
_TLS_OFF = frozenset(('', '0', 'false', 'no', 'off'))
_PEM_MARKER = '-----BEGIN CERTIFICATE-----'


def _sync_socket_timeout() -> float | None:
    try:
        seconds = float(os.getenv('SYNC_REDIS_SOCKET_TIMEOUT_S', str(_DEFAULT_SYNC_SOCKET_TIMEOUT_S)))
    except ValueError:
        return _DEFAULT_SYNC_SOCKET_TIMEOUT_S
    if not math.isfinite(seconds) or seconds < 0:
        return _DEFAULT_SYNC_SOCKET_TIMEOUT_S
    return seconds or None  # Zero restores blocking I/O.


def _pool_limits(socket_timeout: float | None) -> tuple[int, float]:
    # redis-py 5.0.8 annotates pool timeouts as integers. Both checkout
    # implementations pass them to wait functions that accept fractions.
    if socket_timeout is None:
        return _PRIMARY_CONNECTIONS, 0.1
    return _AUXILIARY_CONNECTIONS, min(socket_timeout / 5, 0.1)


def _connect_retry_delays(socket_timeout: float | None) -> tuple[float, ...]:
    if socket_timeout is not None:
        return (min(socket_timeout / 5, 0.01),)
    return (0.05, 0.1, 0.2)


class _Connection(redis.Connection):
    def __init__(self, *, primary_pool: bool = False, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._retry_delays = _connect_retry_delays(None if primary_pool else self.socket_timeout)

    def connect(self) -> None:
        # Redis sends this refusal during connection setup. Retrying here leaves
        # command execution alone, including writes with an ambiguous outcome.
        for delay in self._retry_delays:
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


class RedisTLSConfigError(ValueError):
    """A TLS setting that must stop startup rather than fall back to plain TCP."""


@lru_cache(maxsize=8)
def tls_client_context(cafile: str | None = None, cadata: str | None = None) -> ssl.SSLContext:
    """Verified TLS 1.2+ context. A supplied CA is the only trust anchor.

    Without one the system roots apply. Cached so each connection reuses the
    context instead of reading the CA again.
    """
    if cafile is None and cadata is None:
        context = ssl.create_default_context()
    else:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_verify_locations(cafile=cafile, cadata=cadata)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.verify_mode = ssl.CERT_REQUIRED
    context.check_hostname = True
    return context


# redis-py drops ``ssl=True`` when a pool names its own connection class, so TLS
# needs SSL subclasses that keep the same setup-refusal retries. Both build the
# context themselves: redis-py adds a custom CA on top of the system roots.
class _SSLConnection(_Connection, redis.SSLConnection):
    def _connect(self) -> Any:
        sock = redis.Connection._connect(self)
        return tls_client_context(self.ca_certs, self.ca_data).wrap_socket(sock, server_hostname=self.host)


class _AsyncSSLConnection(_AsyncConnection, redis.asyncio.SSLConnection):
    def _connection_arguments(self) -> Any:
        return {
            **redis.asyncio.Connection._connection_arguments(self),
            'ssl': tls_client_context(self.ca_certs, self.ca_data),
        }


def tls_flag(name: str) -> bool:
    """Read a TLS switch. A value that is neither on nor off is an error."""
    value = os.getenv(name, '').strip().lower()
    if value in _TLS_ON:
        return True
    if value in _TLS_OFF:
        return False
    raise RedisTLSConfigError(f'{name} must be 1/true/yes/on or 0/false/no/off, got {value!r}')


@lru_cache(maxsize=8)
def _ca_kwargs(name: str, value: str) -> tuple[tuple[str, str], ...]:
    if _PEM_MARKER in value:
        # A single-line env var may carry the PEM with escaped newlines.
        pem = value if '\n' in value else value.replace('\\n', '\n')
        kwargs = {'ssl_ca_data': pem}
    else:
        kwargs = {'ssl_ca_certs': value}
    try:
        tls_client_context(kwargs.get('ssl_ca_certs'), kwargs.get('ssl_ca_data'))
    except (OSError, ValueError) as error:  # ssl.SSLError is an OSError
        raise RedisTLSConfigError(f'{name} is not a readable PEM certificate or file: {error}') from error
    return tuple(kwargs.items())


def redis_tls_kwargs(env_prefix: str = 'REDIS_DB_') -> dict[str, Any]:
    """Verified TLS only when ``{env_prefix}TLS`` is on.

    Unset, blank or off returns nothing, so each caller keeps plain TCP. Any
    other value raises. ``{env_prefix}TLS_CA_CERT`` is an inline PEM or a file
    path; it becomes the only trust anchor and must load, or this raises.
    Pass the result to the pool factories here: plain ``redis.Redis`` would
    add the system roots back.
    """
    if not tls_flag(f'{env_prefix}TLS'):
        return {}
    kwargs: dict[str, Any] = {
        'ssl': True,
        'ssl_cert_reqs': 'required',
        'ssl_check_hostname': True,
        'ssl_min_version': ssl.TLSVersion.TLSv1_2,
    }
    name = f'{env_prefix}TLS_CA_CERT'
    ca_cert = os.getenv(name, '').strip()
    if ca_cert:
        kwargs.update(_ca_kwargs(name, ca_cert))
    return kwargs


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
        **redis_tls_kwargs(env_prefix),
    }
    return kwargs


def create_shared_redis_client(**kwargs: Any) -> Any:
    """Share connections within each endpoint, credential and deadline profile."""
    # Only explicit deadlines select the smaller auxiliary pool and its shorter
    # handshake retry schedule. Keep the profiles distinct even at equal timeouts.
    explicit_timeout = kwargs.get('socket_timeout')
    if explicit_timeout is None:
        timeout = _sync_socket_timeout()
        kwargs['primary_pool'] = True
        kwargs['socket_timeout'] = timeout
        kwargs.setdefault('socket_connect_timeout', timeout)
    key = tuple(sorted(kwargs.items()))
    with _sync_pools_lock:
        pool = _sync_pools.get(key)
        if pool is None:
            limit, checkout_timeout = _pool_limits(explicit_timeout)
            # ``ssl`` stays in the key so TLS and plain pools never mix.
            tls = kwargs.pop('ssl', False)
            pool = redis.BlockingConnectionPool(
                connection_class=_SSLConnection if tls else _Connection,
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


def create_isolated_redis_client(timeout_seconds: float) -> Any:
    """One private connection for optional work. Reject a busy checkout immediately."""
    kwargs = redis_connection_kwargs()
    pool = redis.ConnectionPool(
        connection_class=_SSLConnection if kwargs.pop('ssl', False) else _Connection,
        max_connections=1,
        socket_connect_timeout=timeout_seconds,
        socket_timeout=timeout_seconds,
        **kwargs,
    )
    return redis.Redis(connection_pool=pool)


def create_async_redis_client(**kwargs: Any) -> Any:
    """Give each async singleton its own pool and shutdown lifecycle."""
    limit, checkout_timeout = _pool_limits(kwargs.get('socket_timeout'))
    tls = kwargs.pop('ssl', False)
    pool = redis.asyncio.BlockingConnectionPool(
        connection_class=_AsyncSSLConnection if tls else _AsyncConnection,
        max_connections=limit,
        timeout=checkout_timeout,  # pyright: ignore[reportArgumentType]
        **kwargs,
    )
    return redis.asyncio.Redis.from_pool(pool)
