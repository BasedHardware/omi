"""Redis state of the skip-day silence push (utils/other/skip_day_silence_push.py).

The wearer index and what passes keep beside it, written by every pass in both modes (the server has
no other record of who wore a pendant):

  skip_day_silence_push:wearers             sorted set {uid: end, epoch seconds, of its newest phone-relayed pendant row read}
  skip_day_silence_push:cursor              created_at (epoch seconds) the next scan of pendant rows starts from
  skip_day_silence_push:tz:{uid}            the account's stored time zone ('' for none); TTL 24 h
  skip_day_silence_push:heartbeat           epoch seconds of the last pass that read every account in its 10:00
                                            hour (index caught up, no ceiling cut, no time left over); TTL 20 min
  skip_day_silence_push:first:{uid}         end (epoch seconds) of the account's first proven pendant conversation,
                                            which never changes ('' for none); TTL 30 days, 1 day for none
  skip_day_silence_push:refused:{uid}:{local date}  why the account is no due moment that local day, for a
                                            refusal that holds all its 10:00 hour; TTL 2 h

The experiment's claims, taken only by a live pass:

  skip_day_silence_push:today:{uid}         the one due moment an account may have per local day; SET NX, TTL 20 h
  skip_day_silence_push:spell:{uid}:{start} due moments in one silence (start = epoch of the pendant row it began after); INCR, TTL 8 days
  skip_day_silence_push:exposures:{uid}     exposures PostHog took for the account; INCR, TTL 90 days
  skip_day_silence_push:due:{uid}           hash {due epoch seconds: "arm:due_index:silent_day"} still waiting for its 24 h outcome; TTL 90 days
  skip_day_silence_push:follow:{uid}        hash of what the 7-day outcome is counted from (first due moment, its
                                            silent day, push tokens then); TTL 90 days
  skip_day_silence_push:outcomes            sorted set {uid: epoch seconds its next outcome is due}, every exposed account until reported
  skip_day_silence_push:settled:{uid}       the account's 7-day outcome is reported; TTL 90 days
  skip_day_silence_push:day:{YYYY-MM-DD}    due moments taken that UTC day, both arms; INCR, TTL 2 days

And the dry run's own de-dup, which no live pass reads:

  skip_day_silence_push:dry_run:{uid}:{local date}  a dry run counted this account's due moment that local day; SET NX, TTL 2 h

Unlike most of ``database/redis_db.py`` nothing here fails open: a Redis error propagates, so
no confirmed claim means no push. The client is read off ``redis_db`` at call time, so importing
this module opens no connection.
"""

from typing import Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

import database.redis_db as redis_db
from database.redis_claims import claim_key

# Longer than an experiment's read (enrolment plus the outcomes' 7 days), so an account's first
# due moment stays its first.
CLAIM_TTL_SECONDS = 90 * 24 * 60 * 60
# The push goes out in one local hour a day, so the next day's is at least 23 hours later (a
# clock change) and a second pass of the same hour is at most one hour later.
TODAY_TTL_SECONDS = 20 * 60 * 60
# Longer than the 3 silent days a spell can have due moments on.
SPELL_TTL_SECONDS = 8 * 24 * 60 * 60
TIME_ZONE_TTL_SECONDS = 24 * 60 * 60
# Longer than the 15 minutes between two ticks, shorter than two of them.
HEARTBEAT_TTL_SECONDS = 20 * 60
FIRST_TTL_SECONDS = 30 * 24 * 60 * 60
NO_FIRST_TTL_SECONDS = 24 * 60 * 60
# Longer than the one local hour a day a pass looks at an account.
REFUSED_TTL_SECONDS = 2 * 60 * 60
_DAY_COUNT_TTL_SECONDS = 2 * 24 * 60 * 60
# Longer than the one local hour a day a dry run looks at an account.
DRY_RUN_TTL_SECONDS = 2 * 60 * 60
_WEARERS_KEY = 'skip_day_silence_push:wearers'
_CURSOR_KEY = 'skip_day_silence_push:cursor'
_OUTCOMES_KEY = 'skip_day_silence_push:outcomes'
_HEARTBEAT_KEY = 'skip_day_silence_push:heartbeat'


class Due(NamedTuple):
    """A due moment still waiting for its 24 h outcome."""

    arm: str
    due_index: Optional[int]
    silent_day: Optional[int]


class Follow(NamedTuple):
    """What an exposed account's 7-day outcome is counted from."""

    first_due_epoch: int
    push_tokens: int
    # The silent day of the first due moment, which says how many more that silence could have.
    first_silent_day: int


def _key(*parts: object) -> str:
    return ':'.join(['skip_day_silence_push', *(str(part) for part in parts)])


def _text(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _int(value: str) -> Optional[int]:
    return int(value) if value.isdigit() else None


# ------------------------------------------------------------------ the wearer index


def index_cursor() -> Optional[float]:
    """Where the next scan of pendant rows starts (epoch seconds); None before the first."""
    raw = redis_db.r.get(_CURSOR_KEY)
    return float(_text(raw)) if raw is not None else None


def advance_index(ends: Mapping[str, int], cursor: float, forget_before: int) -> None:
    """Add what one scan read and move the cursor: each account keeps the latest end it has, and
    accounts whose newest end is before ``forget_before`` leave the index.

    The ends stored are read first and only later ones are written (``ZADD GT`` needs Redis 6.2).
    Safe without a transaction around the read: the index has one writer, the job's pass, which
    runs under the job's run lock."""
    uids = list(ends)
    read = redis_db.r.pipeline(transaction=False)
    for uid in uids:
        read.zscore(_WEARERS_KEY, uid)
    stored = read.execute() if uids else []
    later = {uid: ends[uid] for uid, score in zip(uids, stored) if score is None or ends[uid] > float(score)}
    pipe = redis_db.r.pipeline()
    if later:
        pipe.zadd(_WEARERS_KEY, later)
    pipe.zremrangebyscore(_WEARERS_KEY, '-inf', f'({forget_before}')
    pipe.set(_CURSOR_KEY, repr(cursor))
    pipe.execute()


def wearers(since_epoch: int, limit: int) -> Dict[str, int]:
    """Up to ``limit`` indexed accounts whose newest end is at or after ``since_epoch``, newest first."""
    rows = redis_db.r.zrevrangebyscore(_WEARERS_KEY, '+inf', since_epoch, start=0, num=limit, withscores=True)
    return {_text(uid): int(score) for uid, score in rows}


def wearer_end(uid: str) -> Optional[int]:
    """The end of the account's newest indexed pendant row; None when it is not indexed."""
    score = redis_db.r.zscore(_WEARERS_KEY, uid)
    return int(score) if score is not None else None


def cached_time_zones(uids: Sequence[str]) -> Dict[str, Optional[str]]:
    """The cached time zone of each account that has one cached (None: cached as having none)."""
    if not uids:
        return {}
    values = redis_db.r.mget([_key('tz', uid) for uid in uids])
    return {uid: (_text(value) or None) for uid, value in zip(uids, values) if value is not None}


def cache_time_zones(zones: Mapping[str, Optional[str]]) -> None:
    if not zones:
        return
    pipe = redis_db.r.pipeline()
    for uid, zone in zones.items():
        pipe.set(_key('tz', uid), zone or '', ex=TIME_ZONE_TTL_SECONDS)
    pipe.execute()


def beat(now_epoch: int) -> None:
    """A pass read every indexed account in its 10:00 hour."""
    redis_db.r.set(_HEARTBEAT_KEY, str(now_epoch), ex=HEARTBEAT_TTL_SECONDS)


def last_beat() -> Optional[int]:
    """When a pass last read every account in its 10:00 hour (epoch seconds); None for over 20 minutes."""
    raw = redis_db.r.get(_HEARTBEAT_KEY)
    return _int(_text(raw)) if raw is not None else None


def cached_first(uid: str) -> Tuple[bool, Optional[int]]:
    """(cached, end in epoch seconds or None for none) of the account's first proven pendant conversation."""
    raw = redis_db.r.get(_key('first', uid))
    if raw is None:
        return False, None
    return True, _int(_text(raw))


def cache_first(uid: str, end_epoch: Optional[int]) -> None:
    if end_epoch is None:
        redis_db.r.set(_key('first', uid), '', ex=NO_FIRST_TTL_SECONDS)
    else:
        redis_db.r.set(_key('first', uid), str(end_epoch), ex=FIRST_TTL_SECONDS)


def refused_today(uid: str, local_date: str) -> Optional[str]:
    """Why the account was found to be no due moment earlier on its local date (YYYY-MM-DD); None when it was not."""
    raw = redis_db.r.get(_key('refused', uid, local_date))
    return _text(raw) if raw is not None else None


def refuse_today(uid: str, local_date: str, reason: str) -> None:
    redis_db.r.set(_key('refused', uid, local_date), reason, ex=REFUSED_TTL_SECONDS)


# ------------------------------------------------------------------ claims


def claim_today(uid: str) -> bool:
    """Atomically claim the account's one due moment of the day. Claimed before the send, never refunded."""
    return claim_key(redis_db.r, _key('today', uid), TODAY_TTL_SECONDS)


def claimed_today(uid: str) -> bool:
    """Read-only twin of ``claim_today``."""
    return bool(redis_db.r.exists(_key('today', uid)))


def reserve_spell_slot(uid: str, spell_start: int, cap: int) -> bool:
    """Atomically take one of the ``cap`` due moments of one silence. Never refunded."""
    key = _key('spell', uid, spell_start)
    pipe = redis_db.r.pipeline()
    pipe.incr(key)
    pipe.expire(key, SPELL_TTL_SECONDS)
    return int(pipe.execute()[0]) <= cap


def spell_count(uid: str, spell_start: int) -> int:
    """How many due moments one silence has had. Read-only."""
    return int(redis_db.r.get(_key('spell', uid, spell_start)) or 0)


def exposure_count(uid: str) -> int:
    """How many exposures PostHog took for the account. Read-only."""
    return int(redis_db.r.get(_key('exposures', uid)) or 0)


def record_due(uid: str, due_epoch: int, arm: str, due_index: int, silent_day: int) -> None:
    """Remember a due moment until its 24 h outcome is reported."""
    key = _key('due', uid)
    pipe = redis_db.r.pipeline()
    pipe.hset(key, str(due_epoch), f'{arm}:{due_index}:{silent_day}')
    pipe.expire(key, CLAIM_TTL_SECONDS)
    pipe.execute()


def pending_dues(uid: str) -> Dict[int, Due]:
    """The account's due moments whose outcome is not reported yet, by epoch seconds. Read-only."""
    raw = redis_db.r.hgetall(_key('due', uid)) or {}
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
    return bool(redis_db.r.hdel(_key('due', uid), str(due_epoch)))


def record_exposure(uid: str, follow: Follow, outcome_at: int) -> None:
    """An exposure PostHog took: count it, keep what the 7-day outcome is counted from (the first
    exposure's), and have the account's outcomes looked at from ``outcome_at`` (epoch seconds) on,
    or earlier if already due earlier.

    One writer per account at a time: an account has one due moment a day and the job runs one pass at a time.
    """
    exposures, follow_key = _key('exposures', uid), _key('follow', uid)
    current = redis_db.r.zscore(_OUTCOMES_KEY, uid)
    pipe = redis_db.r.pipeline()
    pipe.incr(exposures)
    pipe.expire(exposures, CLAIM_TTL_SECONDS)
    pipe.hsetnx(follow_key, 'first_due', str(follow.first_due_epoch))
    pipe.hsetnx(follow_key, 'push_tokens', str(follow.push_tokens))
    pipe.hsetnx(follow_key, 'first_silent_day', str(follow.first_silent_day))
    pipe.expire(follow_key, CLAIM_TTL_SECONDS)
    if current is None or outcome_at < current:
        pipe.zadd(_OUTCOMES_KEY, {uid: outcome_at})
    pipe.execute()


def follow(uid: str) -> Optional[Follow]:
    """What the account's 7-day outcome is counted from; None when it was never exposed or has expired."""
    raw = {_text(k): _text(v) for k, v in (redis_db.r.hgetall(_key('follow', uid)) or {}).items()}
    first_due, tokens = _int(raw.get('first_due', '')), _int(raw.get('push_tokens', ''))
    day = _int(raw.get('first_silent_day', ''))
    if first_due is None or tokens is None or day is None:
        return None
    return Follow(first_due, tokens, day)


def outcomes_due(now_epoch: int, limit: int) -> List[str]:
    """Up to ``limit`` exposed accounts whose next outcome is due by ``now_epoch``, longest waiting first."""
    return [_text(uid) for uid in redis_db.r.zrangebyscore(_OUTCOMES_KEY, '-inf', now_epoch, start=0, num=limit)]


def schedule_outcomes(uid: str, at_epoch: int) -> None:
    """Look at the account's outcomes again at ``at_epoch``."""
    redis_db.r.zadd(_OUTCOMES_KEY, {uid: at_epoch})


def drop_outcomes(uid: str) -> None:
    """Every outcome owed so far is reported (or can no longer be)."""
    redis_db.r.zrem(_OUTCOMES_KEY, uid)


def account_settled(uid: str) -> bool:
    return bool(redis_db.r.exists(_key('settled', uid)))


def settle_account(uid: str) -> bool:
    """Atomically mark the 7-day outcome reported; True for the one caller that reports it."""
    return bool(redis_db.r.set(_key('settled', uid), '1', nx=True, ex=CLAIM_TTL_SECONDS))


def unsettle_account(uid: str) -> None:
    """PostHog did not take the 7-day outcome: let a later pass report it."""
    redis_db.r.delete(_key('settled', uid))


def reserve_daily_slot(day: str, cap: int) -> bool:
    """Atomically take one of the ``cap`` due moments of UTC day ``day`` (YYYY-MM-DD). Never refunded."""
    key = _key('day', day)
    pipe = redis_db.r.pipeline()
    pipe.incr(key)
    pipe.expire(key, _DAY_COUNT_TTL_SECONDS)
    return int(pipe.execute()[0]) <= cap


def daily_count(day: str) -> int:
    """How many of the day's due moments are taken. Read-only."""
    return int(redis_db.r.get(_key('day', day)) or 0)


# ------------------------------------------------------------------ the dry run


def dry_run_counted(uid: str, local_date: str) -> bool:
    """Read-only twin of ``dry_run_count_once``."""
    return bool(redis_db.r.exists(_key('dry_run', uid, local_date)))


def dry_run_count_once(uid: str, local_date: str) -> bool:
    """A dry run's own de-dup: True the first time an account's due moment is counted on its local
    date (YYYY-MM-DD). Touches no key a live pass reads."""
    return bool(redis_db.r.set(_key('dry_run', uid, local_date), '1', nx=True, ex=DRY_RUN_TTL_SECONDS))
