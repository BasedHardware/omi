"""Redis claims of the silent-device push (utils/other/silent_device_push.py).

  users:{uid}:silent_device_push       the one push an account may get per gap; SET NX, TTL = gap
  silent_device_push:day:{YYYY-MM-DD}  accounts pushed that UTC day; INCR, TTL 2 days
  wear-trial-morning-v1:lessons:{uid}  ids of the trial lessons an account was sent; SADD, TTL 90 days

Unlike most of ``database/redis_db.py`` nothing here fails open: a Redis error propagates, so
no confirmed claim means no push. The client is read off ``redis_db`` at call time, so importing
this module opens no connection.
"""

from typing import List

import database.redis_db as redis_db
from database.redis_claims import claim_key

_DAY_COUNT_TTL_SECONDS = 2 * 24 * 60 * 60


def _account_key(uid: str) -> str:
    return f'users:{uid}:silent_device_push'


def _day_key(day: str) -> str:
    return f'silent_device_push:day:{day}'


def claim_account(uid: str, gap_seconds: int) -> bool:
    """Atomically claim the one push an account may get per ``gap_seconds``.

    Claimed before the send and never refunded, so a failed delivery costs the push rather
    than risking a second one.
    """
    return claim_key(redis_db.r, _account_key(uid), gap_seconds)


def hold_account(uid: str, gap_seconds: int) -> None:
    """Start the account's gap now, claimed or not: the first-week daily push
    (utils/other/first_week_silence_push.py) counts as this push. Every claim lasts one gap, so a
    claim held already never ends earlier for it."""
    redis_db.r.set(_account_key(uid), '1', ex=gap_seconds)


def account_claimed(uid: str) -> bool:
    """Read-only twin of ``claim_account``."""
    return bool(redis_db.r.exists(_account_key(uid)))


def claimed_within(uid: str, gap_seconds: int, within_seconds: int) -> bool:
    """Whether the account's gap of ``gap_seconds`` started less than ``within_seconds`` ago. Read-only."""
    ttl = int(redis_db.r.ttl(_account_key(uid)))
    return ttl > 0 and gap_seconds - ttl < within_seconds


def reserve_daily_slot(day: str, cap: int) -> bool:
    """Atomically take one of the ``cap`` pushes of UTC day ``day`` (YYYY-MM-DD). Never refunded."""
    key = _day_key(day)
    pipe = redis_db.r.pipeline()
    pipe.incr(key)
    pipe.expire(key, _DAY_COUNT_TTL_SECONDS)
    return int(pipe.execute()[0]) <= cap


def daily_count(day: str) -> int:
    """How many of the day's pushes are taken. Read-only."""
    return int(redis_db.r.get(_day_key(day)) or 0)


def _assigned_key(uid: str, experiment: str) -> str:
    return f'{experiment}:assigned:{uid}'


def morning_assigned(uid: str, experiment: str) -> bool:
    """Whether PostHog took this account's exposure for the trial experiment it is measured under."""
    return bool(redis_db.r.exists(_assigned_key(uid, experiment)))


def mark_morning_assigned(uid: str, arm: str, experiment: str) -> None:
    redis_db.r.set(_assigned_key(uid, experiment), arm, ex=90 * 86400, nx=True)


_LESSONS_HAD_TTL_SECONDS = 90 * 86400


def _lessons_key(uid: str) -> str:
    return f'wear-trial-morning-v1:lessons:{uid}'


def lessons_had(uid: str) -> List[str]:
    """Ids of the trial lessons this account was sent. Read-only."""
    return [item.decode() if isinstance(item, bytes) else str(item) for item in redis_db.r.smembers(_lessons_key(uid))]


def keep_lesson(uid: str, lesson_id: str) -> None:
    """Remember that this account was sent ``lesson_id``, for longer than a trial gets lessons."""
    key = _lessons_key(uid)
    pipe = redis_db.r.pipeline()
    pipe.sadd(key, lesson_id)
    pipe.expire(key, _LESSONS_HAD_TTL_SECONDS)
    pipe.execute()


def claim_morning(uid: str, local_day: str, utc_day: str, cap: int) -> bool:
    """Consume a separate daily trial slot, plus the existing seven-day silence hold.

    Declined when the account's gap started under 20 hours ago (any wear push went today), when
    this local day's lesson is taken, or when the UTC day has had ``cap`` lessons.
    """
    return bool(
        redis_db.r.eval(
            """
        local ttl = redis.call('TTL', KEYS[1])
        if ttl == -1 or ttl > 604800-72000 or redis.call('EXISTS', KEYS[2]) == 1 then return 0 end
        if tonumber(redis.call('GET', KEYS[3]) or '0') >= tonumber(ARGV[1]) then return 0 end
        redis.call('INCR', KEYS[3])
        redis.call('EXPIRE', KEYS[3], 172800)
        redis.call('SET', KEYS[2], '1', 'EX', 172800)
        redis.call('SET', KEYS[1], '1', 'EX', 604800)
        return 1
        """,
            3,
            _account_key(uid),
            f'wear-trial-morning-v1:{uid}:{local_day}',
            f'wear-trial-morning-v1:day:{utc_day}',
            cap,
        )
    )
