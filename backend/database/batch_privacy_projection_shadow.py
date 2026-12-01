"""Compare bounded projection candidates with the existing guard's decision."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
import hashlib
import json
import math
import os
import time

from prometheus_client import Counter

from config.firestore_read_levers import lever_enabled, lever_percent
from database.batch_privacy_attempt import token_version
from database.redis_connection import create_bounded_redis_client

WINDOW = 300
CLOCK_MARGIN = 5
MAX_IDS = 256
MAX_BYTES = 40 * 1024  # Two lists of up to 256 hashed IDs plus the fixed envelope.

SHADOW = Counter(
    'omi_batch_pipeline_tokenless_shadow_total',
    'Tokenless versus live authority',
    ['site', 'outcome'],
)
_COUNTERS = {
    (site, outcome): SHADOW.labels(site, outcome)
    for site in ('precheck', 'certified')
    for outcome in ('match', 'authority_changed', 'mismatch', 'unavailable')
}


@lru_cache(maxsize=1)
def _redis():
    return create_bounded_redis_client(0.05)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _coverage(ids: frozenset[str]) -> tuple[str, ...] | None:
    if not 0 < len(ids) <= MAX_IDS or any(not value or '/' in value or len(value.encode()) > 256 for value in ids):
        return None
    return tuple(sorted(_digest(value) for value in ids))


def _timestamp(value) -> float | None:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        return None
    stamp = value.timestamp()
    return stamp if math.isfinite(stamp) else None


@dataclass(frozen=True)
class AuthorityRead:
    read_at: float
    revision: float | None
    version: tuple | None


@dataclass
class Observation:
    key: str
    site: str
    expected_generation: int
    started: float
    authority: AuthorityRead | None = None

    def pair(
        self,
        *,
        generation: int | None,
        requested: frozenset[str],
        verified: frozenset[str],
        live_versions: tuple,
    ) -> None:
        ids = _coverage(requested)
        if ids is None:
            return
        redis = _redis()
        raw = redis.get(self.key)
        prior = _decode(raw, self.key)
        now = time.time()
        authority = self.authority
        if prior is not None:
            prior_generation, prior_ids, _, read_at, deadline = prior
            if prior_generation == self.expected_generation and prior_ids == list(ids) and read_at <= now < deadline:
                outcome = 'unavailable'
                if authority is not None and abs(authority.read_at - now) <= CLOCK_MARGIN:
                    if read_at <= authority.read_at < deadline:
                        if generation == prior_generation:
                            outcome = 'match'
                        elif authority.revision is not None:
                            outcome = (
                                'authority_changed' if read_at < authority.revision <= authority.read_at else 'mismatch'
                            )
                _COUNTERS[self.site, outcome].inc()
                return
        # Warm only from a successful walk that verified every requested id.
        # In particular, a memo hit cannot renew an earlier observation.
        if (
            generation != self.expected_generation
            or authority is None
            or authority.version is None
            or (live_versions and live_versions[0] != authority.version)
            or not requested <= verified
            or abs(authority.read_at - self.started) > CLOCK_MARGIN
            or (prior is not None and authority.read_at <= prior[3])
        ):
            return
        covered = _coverage(verified)
        if covered is None:
            return
        deadline = min(authority.read_at, self.started) + WINDOW
        remaining = math.floor((deadline - time.time()) * 1000)
        if not 0 < remaining <= WINDOW * 1000:
            return
        payload = json.dumps((self.key, generation, ids, covered, authority.read_at, deadline), separators=(',', ':'))
        with redis.pipeline() as pipe:
            pipe.watch(self.key)
            if pipe.get(self.key) != raw:
                return
            pipe.multi()
            pipe.set(self.key, payload, px=remaining)
            pipe.execute()


def _decode(raw, expected_key):
    if not isinstance(raw, bytes) or len(raw) > MAX_BYTES:
        return None
    try:
        key, generation, ids, covered, read_at, deadline = json.loads(raw)
        if (
            key == expected_key
            and type(generation) is int
            and 0 <= generation
            and isinstance(ids, list)
            and isinstance(covered, list)
            and 0 < len(ids) <= len(covered) <= MAX_IDS
            and all(isinstance(value, str) and len(value) == 64 for value in covered)
            and set(ids) <= set(covered)
            and type(read_at) in (float, int)
            and math.isfinite(read_at)
            and type(deadline) in (float, int)
            and WINDOW - CLOCK_MARGIN <= deadline - read_at <= WINDOW
        ):
            return generation, ids, covered, read_at, deadline
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def start(client, transaction, uid: str, expected_generation: int, site: str) -> Observation | None:
    try:
        if (
            transaction is None
            or not lever_enabled('bpp_tokenless_owner_shadow', uid)
            or lever_percent('privacy_checks_shadow')
            or lever_percent('bpp_shared_owner_shadow')
            or not os.getenv('REDIS_DB_HOST')
            or getattr(client, '_emulator_host', None)
            or type(expected_generation) is not int
            or expected_generation < 0
        ):
            return None
        database = getattr(client, '_database_string', None)
        if not isinstance(database, str) or not uid or '/' in uid or len(uid.encode()) > 256:
            return None
        # A separate cell prevents observation-only fills from being consumed by a serving cache.
        key = f'batch-privacy-projection-shadow:v1:{_digest(database)}:{_digest(uid)}'
        return Observation(key, site, expected_generation, time.time())
    except Exception:
        return None


_ACTIVE: ContextVar[Observation | None] = ContextVar('projection_shadow_read', default=None)


@contextmanager
def capture(observation: Observation):
    token = _ACTIVE.set(observation)
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def observe_authority_read(snapshot) -> None:
    observation = _ACTIVE.get()
    if observation is None:
        return
    try:
        read_at = _timestamp(getattr(snapshot, 'read_time', None))
        if read_at is not None:
            observation.authority = AuthorityRead(
                read_at, _timestamp(getattr(snapshot, 'update_time', None)), token_version(snapshot)
            )
    except Exception:
        pass
