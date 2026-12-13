"""Redis claims of the first-week daily silence push (utils/other/first_week_silence_push.py).

  first_week_silence_push:today:{uid}       the one due moment an account may have per local day; SET NX, TTL 20 h
  first_week_silence_push:account:{uid}     due moments the account has had; INCR, TTL 30 days
  first_week_silence_push:due:{uid}         hash {due epoch seconds: arm} still waiting for its 24 h outcome; TTL 30 days
  first_week_silence_push:settled:{uid}     the account's day-14 outcome is reported; skip its reads; TTL 30 days
  first_week_silence_push:day:{YYYY-MM-DD}  due moments taken that UTC day, both arms; INCR, TTL 2 days

Unlike most of ``database/redis_db.py`` nothing here fails open: a Redis error propagates, so
no confirmed claim means no push. The client is read off ``redis_db`` at call time, so importing
this module opens no connection.
"""

from typing import Dict

import database.redis_db as redis_db

# Longer than the 14 days the experiment follows an account for.
CLAIM_TTL_SECONDS = 30 * 24 * 60 * 60
# The push goes out in one local hour a day, so the next day's is at least 23 hours later (a
# clock change) and a second pass of the same hour is at most one hour later.
TODAY_TTL_SECONDS = 20 * 60 * 60
_DAY_COUNT_TTL_SECONDS = 2 * 24 * 60 * 60


def _today_key(uid: str) -> str:
    return f'first_week_silence_push:today:{uid}'


def _account_key(uid: str) -> str:
    return f'first_week_silence_push:account:{uid}'


def _due_key(uid: str) -> str:
    return f'first_week_silence_push:due:{uid}'


def _settled_key(uid: str) -> str:
    return f'first_week_silence_push:settled:{uid}'


def _day_key(day: str) -> str:
    return f'first_week_silence_push:day:{day}'


def claim_today(uid: str) -> bool:
    """Atomically claim the account's one due moment of the day. Claimed before the send, never refunded."""
    return bool(redis_db.r.set(_today_key(uid), '1', nx=True, ex=TODAY_TTL_SECONDS))


def claimed_today(uid: str) -> bool:
    """Read-only twin of ``claim_today``."""
    return bool(redis_db.r.exists(_today_key(uid)))


def reserve_account_slot(uid: str, cap: int) -> bool:
    """Atomically take one of the ``cap`` due moments an account may have in its week. Never refunded."""
    key = _account_key(uid)
    pipe = redis_db.r.pipeline()
    pipe.incr(key)
    pipe.expire(key, CLAIM_TTL_SECONDS)
    return int(pipe.execute()[0]) <= cap


def account_count(uid: str) -> int:
    """How many due moments the account has had. Read-only."""
    return int(redis_db.r.get(_account_key(uid)) or 0)


def record_due(uid: str, due_epoch: int, arm: str) -> None:
    """Remember a due moment until its 24 h outcome is reported."""
    key = _due_key(uid)
    pipe = redis_db.r.pipeline()
    pipe.hset(key, str(due_epoch), arm)
    pipe.expire(key, CLAIM_TTL_SECONDS)
    pipe.execute()


def pending_dues(uid: str) -> Dict[int, str]:
    """The account's due moments whose outcome is not reported yet, as {epoch seconds: arm}. Read-only."""
    raw = redis_db.r.hgetall(_due_key(uid)) or {}
    pending: Dict[int, str] = {}
    for field, value in raw.items():
        field = field.decode() if isinstance(field, bytes) else str(field)
        value = value.decode() if isinstance(value, bytes) else str(value)
        if field.isdigit():
            pending[int(field)] = value
    return pending


def take_due(uid: str, due_epoch: int) -> bool:
    """Atomically take one due moment off the waiting list; True for the one caller that reports it."""
    return bool(redis_db.r.hdel(_due_key(uid), str(due_epoch)))


def account_settled(uid: str) -> bool:
    return bool(redis_db.r.exists(_settled_key(uid)))


def settle_account(uid: str) -> bool:
    """Atomically mark the account done; True for the one caller that reports its day-14 outcome."""
    return bool(redis_db.r.set(_settled_key(uid), '1', nx=True, ex=CLAIM_TTL_SECONDS))


def reserve_daily_slot(day: str, cap: int) -> bool:
    """Atomically take one of the ``cap`` due moments of UTC day ``day`` (YYYY-MM-DD). Never refunded."""
    key = _day_key(day)
    pipe = redis_db.r.pipeline()
    pipe.incr(key)
    pipe.expire(key, _DAY_COUNT_TTL_SECONDS)
    return int(pipe.execute()[0]) <= cap


def daily_count(day: str) -> int:
    """How many of the day's due moments are taken. Read-only."""
    return int(redis_db.r.get(_day_key(day)) or 0)
