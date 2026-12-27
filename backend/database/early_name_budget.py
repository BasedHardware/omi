"""Daily spending limit for early recording names. No fail-open fallback.

One UTC-day counter shared by every process. A model call reserves its largest possible
cost before it starts and returns the unused part when it ends, so calls in flight can never
pass the limit. A crash keeps the whole reservation. If Redis cannot answer, no name is made:
the finished conversation still gets its title.
"""

import logging
from typing import Any

from database.redis_connection import create_bounded_redis_client

logger = logging.getLogger(__name__)
# The feature may cost $10 a day. The rest of it is the Mac and web preview polls, which do not pass here.
DAILY_USD = 9.0
# One delivered task: its create and dispatch, one request and three document reads.
TASK_USD = 0.000005
# One name besides its model call: four document writes, the poll-time source checks, the longer final prompt.
NAME_USD = 0.000025
DAY_PREFIX = 'rl:early-name:v1:day:'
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


def reserve(usd: float) -> Any:
    """The day this amount was taken from, or None when it does not fit or the answer is unknown."""
    try:
        return _redis().eval(RESERVE, 0, DAY_PREFIX, usd, DAILY_USD) or None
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
