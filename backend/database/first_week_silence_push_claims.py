"""Redis claims of the first-week daily silence push (utils/other/first_week_silence_push.py).

  first_week_silence_push:today:{uid}       the one due moment an account may have per local day; SET NX, TTL 20 h
  first_week_silence_push:account:{uid}     due moments the account has had; INCR, TTL 30 days
  first_week_silence_push:exposures:{uid}   exposures PostHog took for the account; INCR, TTL 30 days
  first_week_silence_push:due:{uid}         hash {due epoch seconds: "arm:due_index:day"} still waiting for its 24 h outcome; TTL 30 days
  first_week_silence_push:follow:{uid}      hash of what the outcomes are counted from (first pendant conversation, time zone); TTL 30 days
  first_week_silence_push:outcomes          sorted set {uid: epoch seconds its next outcome is due}, every exposed account until reported
  first_week_silence_push:settled:{uid}     the account's day-14 outcome is reported, or it was never due by day 15; TTL 30 days
  first_week_silence_push:day:{YYYY-MM-DD}  due moments taken that UTC day, both arms; INCR, TTL 2 days
  first_week_silence_push:dry_run:{uid}:{local date}  a dry run counted this account's due moment that local day; SET NX, TTL 2 h

Unlike most of ``database/redis_db.py`` nothing here fails open: a Redis error propagates, so
no confirmed claim means no push. The client is read off ``redis_db`` at call time, so importing
this module opens no connection.
"""

from typing import Dict, List, NamedTuple, Optional

import database.redis_db as redis_db
from database.redis_claims import claim_key

# Longer than the 14 days the experiment follows an account for.
CLAIM_TTL_SECONDS = 30 * 24 * 60 * 60
# The push goes out in one local hour a day, so the next day's is at least 23 hours later (a
# clock change) and a second pass of the same hour is at most one hour later.
TODAY_TTL_SECONDS = 20 * 60 * 60
_DAY_COUNT_TTL_SECONDS = 2 * 24 * 60 * 60
# Longer than the one local hour a day a dry run looks at an account.
DRY_RUN_TTL_SECONDS = 2 * 60 * 60
_OUTCOMES_KEY = 'first_week_silence_push:outcomes'


class Due(NamedTuple):
    """A due moment still waiting for its 24 h outcome."""

    arm: str
    due_index: Optional[int]
    day: Optional[int]


class Follow(NamedTuple):
    """What an exposed account's outcomes are counted from."""

    first_ended_epoch: int
    first_created_epoch: int
    time_zone: str


def _today_key(uid: str) -> str:
    return f'first_week_silence_push:today:{uid}'


def _account_key(uid: str) -> str:
    return f'first_week_silence_push:account:{uid}'


def _exposures_key(uid: str) -> str:
    return f'first_week_silence_push:exposures:{uid}'


def _due_key(uid: str) -> str:
    return f'first_week_silence_push:due:{uid}'


def _follow_key(uid: str) -> str:
    return f'first_week_silence_push:follow:{uid}'


def _settled_key(uid: str) -> str:
    return f'first_week_silence_push:settled:{uid}'


def _day_key(day: str) -> str:
    return f'first_week_silence_push:day:{day}'


def _dry_run_key(uid: str, local_date: str) -> str:
    return f'first_week_silence_push:dry_run:{uid}:{local_date}'


def _text(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _int(value: str) -> Optional[int]:
    return int(value) if value.isdigit() else None


def claim_today(uid: str) -> bool:
    """Atomically claim the account's one due moment of the day. Claimed before the send, never refunded."""
    return claim_key(redis_db.r, _today_key(uid), TODAY_TTL_SECONDS)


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


def exposure_count(uid: str) -> int:
    """How many exposures PostHog took for the account. Read-only."""
    return int(redis_db.r.get(_exposures_key(uid)) or 0)


def record_due(uid: str, due_epoch: int, arm: str, due_index: int, day: int) -> None:
    """Remember a due moment until its 24 h outcome is reported."""
    key = _due_key(uid)
    pipe = redis_db.r.pipeline()
    pipe.hset(key, str(due_epoch), f'{arm}:{due_index}:{day}')
    pipe.expire(key, CLAIM_TTL_SECONDS)
    pipe.execute()


def pending_dues(uid: str) -> Dict[int, Due]:
    """The account's due moments whose outcome is not reported yet, by epoch seconds. Read-only."""
    raw = redis_db.r.hgetall(_due_key(uid)) or {}
    pending: Dict[int, Due] = {}
    for field, value in raw.items():
        field = _text(field)
        if not field.isdigit():
            continue
        arm, _, rest = _text(value).partition(':')
        index, _, day = rest.partition(':')
        pending[int(field)] = Due(arm, _int(index), _int(day))
    return pending


def take_due(uid: str, due_epoch: int) -> bool:
    """Atomically take one due moment off the waiting list; True for the one caller that reports it."""
    return bool(redis_db.r.hdel(_due_key(uid), str(due_epoch)))


def record_exposure(uid: str, follow: Follow, outcome_at: int) -> None:
    """An exposure PostHog took: count it, keep what its outcomes are counted from, and have the
    account's outcomes looked at from ``outcome_at`` (epoch seconds) on, or earlier if already due earlier.

    One writer per account at a time: an account has one due moment a day and the job runs one pass at a time.
    """
    exposures, follow_key = _exposures_key(uid), _follow_key(uid)
    current = redis_db.r.zscore(_OUTCOMES_KEY, uid)
    pipe = redis_db.r.pipeline()
    pipe.incr(exposures)
    pipe.expire(exposures, CLAIM_TTL_SECONDS)
    pipe.hset(
        follow_key,
        mapping={
            'first_ended': str(follow.first_ended_epoch),
            'first_created': str(follow.first_created_epoch),
            'time_zone': follow.time_zone,
        },
    )
    pipe.expire(follow_key, CLAIM_TTL_SECONDS)
    if current is None or outcome_at < current:
        pipe.zadd(_OUTCOMES_KEY, {uid: outcome_at})
    pipe.execute()


def follow(uid: str) -> Optional[Follow]:
    """What the account's outcomes are counted from; None when it was never exposed or has expired."""
    raw = {_text(k): _text(v) for k, v in (redis_db.r.hgetall(_follow_key(uid)) or {}).items()}
    ended, created = _int(raw.get('first_ended', '')), _int(raw.get('first_created', ''))
    if ended is None or created is None or not raw.get('time_zone'):
        return None
    return Follow(ended, created, raw['time_zone'])


def outcomes_due(now_epoch: int, limit: int) -> List[str]:
    """Up to ``limit`` exposed accounts whose next outcome is due by ``now_epoch``, longest waiting first."""
    return [_text(uid) for uid in redis_db.r.zrangebyscore(_OUTCOMES_KEY, '-inf', now_epoch, start=0, num=limit)]


def schedule_outcomes(uid: str, at_epoch: int) -> None:
    """Look at the account's outcomes again at ``at_epoch``."""
    redis_db.r.zadd(_OUTCOMES_KEY, {uid: at_epoch})


def drop_outcomes(uid: str) -> None:
    """Every outcome of the account is reported (or can no longer be)."""
    redis_db.r.zrem(_OUTCOMES_KEY, uid)


def account_settled(uid: str) -> bool:
    return bool(redis_db.r.exists(_settled_key(uid)))


def settle_account(uid: str) -> bool:
    """Atomically mark the account done; True for the one caller that reports its day-14 outcome."""
    return bool(redis_db.r.set(_settled_key(uid), '1', nx=True, ex=CLAIM_TTL_SECONDS))


def unsettle_account(uid: str) -> None:
    """PostHog did not take the day-14 outcome: let a later pass report it."""
    redis_db.r.delete(_settled_key(uid))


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


def dry_run_count_once(uid: str, local_date: str) -> bool:
    """A dry run's own de-dup: True the first time an account's due moment is counted on its local
    date (YYYY-MM-DD). Touches no key a live pass reads."""
    return bool(redis_db.r.set(_dry_run_key(uid, local_date), '1', nx=True, ex=DRY_RUN_TTL_SECONDS))
