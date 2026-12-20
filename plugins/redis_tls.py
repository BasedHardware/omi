"""Env-gated verified TLS for the plugins Redis client.

Mirrors backend database.redis_connection.redis_tls_kwargs, which this image
does not ship. REDIS_DB_TLS must be on (1/true/yes/on) or off (unset, blank,
0/false/no/off); any other value raises instead of connecting in plain text.
REDIS_DB_TLS_CA_CERT is an inline PEM or a file path and becomes the only
trust anchor; without it the system roots apply.
"""

import os
import ssl
from typing import Any, Optional

import redis

_TLS_ON = ('1', 'true', 'yes', 'on')
_TLS_OFF = ('', '0', 'false', 'no', 'off')
_PEM_MARKER = '-----BEGIN CERTIFICATE-----'


class RedisTLSConfigError(ValueError):
    """A TLS setting that must stop startup rather than fall back to plain TCP."""


def tls_context(env_prefix: str = 'REDIS_DB_') -> Optional[ssl.SSLContext]:
    """None keeps plain TCP; otherwise the verified TLS 1.2+ context to dial with."""
    name = f'{env_prefix}TLS'
    value = os.getenv(name, '').strip().lower()
    if value in _TLS_OFF:
        return None
    if value not in _TLS_ON:
        raise RedisTLSConfigError(f'{name} must be 1/true/yes/on or 0/false/no/off, got {value!r}')
    ca_name = f'{env_prefix}TLS_CA_CERT'
    ca_cert = os.getenv(ca_name, '').strip()
    if not ca_cert:
        context = ssl.create_default_context()
    else:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        try:
            if _PEM_MARKER in ca_cert:
                # A single-line env var may carry the PEM with escaped newlines.
                pem = ca_cert if '\n' in ca_cert else ca_cert.replace('\\n', '\n')
                context.load_verify_locations(cadata=pem)
            else:
                context.load_verify_locations(cafile=ca_cert)
        except (OSError, ValueError) as error:  # ssl.SSLError is an OSError
            raise RedisTLSConfigError(f'{ca_name} is not a readable PEM certificate or file: {error}') from error
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.verify_mode = ssl.CERT_REQUIRED
    context.check_hostname = True
    return context


def redis_client(**kwargs: Any) -> Any:
    """redis.Redis over plain TCP, or over TLS with only the configured trust anchor."""
    context = tls_context()
    if context is None:
        return redis.Redis(**kwargs)

    # redis-py's own SSLConnection adds the system roots to a custom CA.
    class PinnedSSLConnection(redis.Connection):
        def _connect(self):
            return context.wrap_socket(super()._connect(), server_hostname=self.host)

    return redis.Redis(connection_pool=redis.ConnectionPool(connection_class=PinnedSSLConnection, **kwargs))
