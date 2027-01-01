"""Daily spending limits for early recording names. No fail-open fallback.

One UTC-day counter for names and one for the Mac and web preview polls, shared by every process. A model call reserves its largest possible
cost before it starts and returns the unused part when it ends, so calls in flight can never
pass the limit. A crash keeps the whole reservation. If Redis cannot answer, no name is made:
the finished conversation still gets its title.
"""

import logging
from typing import Any

from database.redis_connection import create_bounded_redis_client

logger = logging.getLogger(__name__)
# Together under the $10 a day this feature may cost. The rest pays for work refused after a limit is reached.
DAILY_USD, POLLS_USD = 8.5, 1.0
# Past this share of the names limit only first names are bought. A talk that has a name keeps it.
REWRITE_SHARE = 0.7
# One preview poll: one request and about five document reads.
# backend-go/internal/adapters/convwritestore/polls.go spends from the same counter.
POLL_USD = 0.000004
# One task, taken before it is created and again for every retry: its create and dispatch, one request
# and three document reads.
TASK_USD = 0.000005
# One name besides its model call: four document writes, the poll-time source checks, the longer final prompt.
NAME_USD = 0.000025
DAY_PREFIX = 'rl:early-name:v1:day:'
POLLS_PREFIX = 'rl:early-name:v1:polls:'
_client: Any = None

RESERVE = """
local key = ARGV[1] .. math.floor(tonumber(redis.call('TIME')[1]) / 86400)
local spent = tonumber(redis.call('GET', key)) or 0
if spent + tonumber(ARGV[2]) > tonumber(ARGV[3]) then return false end
redis.call('INCRBYFLOAT', key, ARGV[2])
redis.call('EXPIRE', key, 172800)
return key
"""


def _redis():
    global _client
    if _client is None:
        _client = create_bounded_redis_client(2)
    return _client


def allow_poll() -> bool:
    """False sends the caller back to its ordinary list."""
    return bool(_take(POLLS_PREFIX, POLL_USD, POLLS_USD))


def reserve(usd: float) -> Any:
    """The day this amount was taken from, or None when it does not fit or the answer is unknown."""
    return _take(DAY_PREFIX, usd, DAILY_USD)


def rewrites_allowed() -> bool:
    return bool(_take(DAY_PREFIX, 0, DAILY_USD * REWRITE_SHARE))


def _take(prefix, usd, limit):
    try:
        return _redis().eval(RESERVE, 0, prefix, usd, limit) or None
    except Exception as error:
        logger.warning('event=early_name_budget outcome=refused exception_type=%s', type(error).__name__)
        return None


def give_back(day: Any, usd: float) -> None:
    """Return the unused part of a reservation. A lost reply only leaves less to spend."""
    try:
        if usd > 0:
            _redis().incrbyfloat(day, -usd)
    except Exception as error:
        logger.warning('event=early_name_budget outcome=kept exception_type=%s', type(error).__name__)
