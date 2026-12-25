"""Live speech first: who gets voice checks for units Go Batch transcribed, and how many run at once.

The voice model's GPUs also serve live conversations. The Omi flag store rule ``go_unit_speaker_checks`` sets the
share of accounts and, in its payload (``{"running": 4}``), how many of these checks run at once over all services.
Processes pick up a change within about a minute, without a deploy. No rule, or an inactive one, means no checks.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
import json
import random
import time
from uuid import uuid4

from prometheus_client import Counter

from database.redis_connection import create_bounded_redis_client
from utils import omi_flags

GO_UNIT_SPEAKER_CHECKS_FLAG_KEY = 'go_unit_speaker_checks'
DEFAULT_RUNNING, MAX_RUNNING = 2, 32
SLOTS_KEY = 'go_unit_speaker_checks:running'
LEASE_MS = 15_000  # A check stops within 10 seconds. Only a process that died leaves its slot to expire.
POLL_SECONDS = 0.05
REDIS_TIMEOUT_SECONDS = 0.25

SLOTS = Counter(
    'omi_go_unit_slot_waits_total',
    'Voice checks of Go Batch units that asked for a slot. ``full``: none was free before the card ran out of '
    'time, or the rule allows none. ``unavailable``: Redis did not answer, so the check did not run.',
    ['outcome'],
)
for _outcome in ('taken', 'full', 'unavailable'):
    SLOTS.labels(_outcome)

_TAKE = """
local clock = redis.call('TIME')
local now = tonumber(clock[1]) * 1000 + math.floor(tonumber(clock[2]) / 1000)
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now)
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[1]) then return 0 end
redis.call('ZADD', KEYS[1], now + tonumber(ARGV[2]), ARGV[3])
redis.call('PEXPIRE', KEYS[1], tonumber(ARGV[2]))
return 1
"""


def admitted(uid: str) -> bool:
    rule = omi_flags.resolve(GO_UNIT_SPEAKER_CHECKS_FLAG_KEY, uid)
    return rule is not None and rule.enabled


def running(uid: str) -> int:
    """How many checks may run at once. 0 as soon as the rule no longer admits the account."""
    rule = omi_flags.resolve(GO_UNIT_SPEAKER_CHECKS_FLAG_KEY, uid)
    if rule is None or not rule.enabled:
        return 0
    try:
        value = json.loads(rule.payload or '{}').get('running', DEFAULT_RUNNING)
    except (ValueError, AttributeError):
        return DEFAULT_RUNNING
    return min(MAX_RUNNING, max(0, value)) if type(value) is int else DEFAULT_RUNNING


@lru_cache(maxsize=1)
def _redis():
    return create_bounded_redis_client(REDIS_TIMEOUT_SECONDS)


@contextmanager
def slot(uid: str, deadline: float) -> Iterator[None]:
    """Hold one of the slots. Without one before ``deadline`` this raises ``TimeoutError``, which ends the card's
    pass with what it has, exactly as running out of time does."""
    token = uuid4().hex
    try:
        while True:
            limit = running(uid)
            if limit and _redis().eval(_TAKE, 1, SLOTS_KEY, limit, LEASE_MS, token):
                break
            if not limit or time.monotonic() + POLL_SECONDS * 2 >= deadline:
                SLOTS.labels('full').inc()
                raise TimeoutError('no slot for a voice check')
            time.sleep(POLL_SECONDS * random.uniform(0.5, 1.5))
    except TimeoutError:
        raise
    except Exception as error:
        SLOTS.labels('unavailable').inc()
        raise TimeoutError('voice check slots unavailable') from error
    SLOTS.labels('taken').inc()
    try:
        yield
    finally:
        try:
            _redis().zrem(SLOTS_KEY, token)
        except Exception:
            pass  # The lease ends by itself.
