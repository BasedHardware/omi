"""Redis storage for the shared owner privacy certificate (SCA-3508 (c')).

Redis is optional acceleration, never authority: every use re-reads the
durable token inside the caller's transaction (``database.batch_privacy_cert``).
Entries hold no content: hashed conversation ids, a token version, a
generation, a global epoch and the server time of the minting walk's first read.
The v2 key never parses an entry written by the retired v1 (client-time) format.
"""

import hashlib
import json
import os
import time
from dataclasses import dataclass
from functools import lru_cache
from math import floor, isfinite

from prometheus_client import Counter
from redis import RedisError

from database.redis_connection import create_bounded_redis_client
from utils.observability.fallback import record_fallback

MAX_IDS = 256
MAX_BYTES = 24 * 1024
REDIS_RETRY_SECONDS = 5
_redis_retry_at = 0.0
OUTCOMES = Counter(
    'omi_batch_pipeline_privacy_owner_cache_total',
    'Shared batch privacy certificate storage outcomes',
    ['outcome'],
)


class Unavailable(Exception):
    """Redis could not answer; the caller walks live and never treats this as a miss-then-mint."""


@dataclass(frozen=True)
class Certificate:
    issued_at: float  # server read_time (epoch seconds) of the minting walk's earliest read
    version: tuple  # (token, revision isoformat, nanoseconds), see batch_privacy_attempt.token_version
    generation: int
    covered: frozenset  # sha256 of each verified conversation id, redirect hops included
    epoch: str


@lru_cache(maxsize=1)
def _redis():
    return create_bounded_redis_client(0.05)


def available(client) -> bool:
    return (
        bool(os.getenv('REDIS_DB_HOST'))
        and isinstance(getattr(client, '_database_string', None), str)
        and not getattr(client, '_emulator_host', None)
        and time.monotonic() >= _redis_retry_at
    )


def _key(client, owner: str) -> str:
    scope = hashlib.sha256(client._database_string.encode()).hexdigest()
    return f'batch-privacy-owner:v2:{scope}:{owner}'


def coverage(ids) -> frozenset[str]:
    return frozenset(hashlib.sha256(cid.encode()).hexdigest() for cid in ids)


def _fallback(error: Exception, *, outcome: str) -> None:
    global _redis_retry_at
    if isinstance(error, RedisError):
        _redis_retry_at = time.monotonic() + REDIS_RETRY_SECONDS
    OUTCOMES.labels(outcome).inc()
    record_fallback(
        component='batch_pipeline_privacy',
        from_mode='redis_owner_certificate',
        to_mode='transactional_authority',
        reason='unavailable',
        outcome='degraded',
    )


def read_certificate(client, owner: str) -> Certificate | None:
    """The stored certificate, None when absent or malformed; ``Unavailable`` on Redis faults."""
    if not available(client):
        raise Unavailable()
    try:
        OUTCOMES.labels('get_attempt').inc()
        raw = _redis().get(_key(client, owner))
    except RedisError as error:
        _fallback(error, outcome='get_error')
        raise Unavailable() from None
    if raw is None:
        OUTCOMES.labels('miss').inc()
        return None
    try:
        if len(raw) > MAX_BYTES:
            raise ValueError('oversized certificate')
        issued_at, (token, revision, nanos), generation, covered, epoch = json.loads(raw)
        if (
            type(issued_at) not in (int, float)
            or not isfinite(issued_at)
            or not isinstance(token, str)
            or not isinstance(revision, str)
            or type(nanos) is not int
            or type(generation) is not int
            or not isinstance(covered, list)
            or len(covered) > MAX_IDS
            or any(not isinstance(value, str) or len(value) != 64 for value in covered)
            or not isinstance(epoch, str)
            or not epoch
        ):
            raise ValueError('invalid certificate')
    except (ValueError, TypeError, OverflowError):
        OUTCOMES.labels('malformed').inc()
        return None
    OUTCOMES.labels('found').inc()
    return Certificate(float(issued_at), (token, revision, nanos), generation, frozenset(covered), epoch)


def store_certificate(client, owner: str, certificate: Certificate, *, ttl_seconds: float) -> bool:
    """Write a certificate. The Redis TTL only collects garbage; expiry is decided in server time."""
    if not available(client) or len(certificate.covered) > MAX_IDS:
        return False
    payload = json.dumps(
        (
            certificate.issued_at,
            list(certificate.version),
            certificate.generation,
            sorted(certificate.covered),
            certificate.epoch,
        ),
        separators=(',', ':'),
    )
    try:
        _redis().set(_key(client, owner), payload, px=max(1, floor(ttl_seconds * 1000)))
        OUTCOMES.labels('stored').inc()
        return True
    except (RedisError, ValueError) as error:
        _fallback(error, outcome='set_error')
        return False
