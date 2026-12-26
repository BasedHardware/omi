"""Redis state of the wear reactivation sequence (utils/other/wear_reactivation.py).

The owner index and each owner's place in the sequence, written by every pass in both modes (the
server keeps no other record of who owns a pendant):

  wear_reactivation:owners          sorted set {uid: end, epoch seconds, of its newest pendant row read}
  wear_reactivation:next            sorted set {uid: epoch seconds its next step may be looked at from}
  wear_reactivation:state:{uid}     hash: lapse (end of the last pendant row before the silence), step (steps taken
                                    in this silence), last (when the last one was), tz (stored time zone), had (ids
                                    of the numbered steps taken, in order), round (ids taken of the rotation's
                                    current round), sent (id of the last step); TTL 400 days
  wear_reactivation:sweep           hash: cursor (uid the account sweep resumes after), loops (sweeps finished)

Claims, taken only by a live pass:

  wear_reactivation:assigned:{uid}  the arm PostHog took the owner's one exposure for; TTL 400 days
  wear_reactivation:today:{uid}     the one step an owner may have per local day; SET NX, TTL 20 h
  wear_reactivation:day:{YYYY-MM-DD} steps taken that UTC day, both arms; INCR, TTL 2 days

Unlike most of ``database/redis_db.py`` nothing here fails open: a Redis error propagates, so
no confirmed claim means no push. The client is read off ``redis_db`` at call time, so importing
this module opens no connection.
"""

from typing import Any, Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

import database.redis_db as redis_db
from database.redis_claims import claim_key

STATE_TTL_SECONDS = 400 * 24 * 60 * 60
# The push goes out in one local hour a day, so the next day's is at least 23 hours later.
TODAY_TTL_SECONDS = 20 * 60 * 60
_DAY_COUNT_TTL_SECONDS = 2 * 24 * 60 * 60
_OWNERS_KEY = 'wear_reactivation:owners'
_NEXT_KEY = 'wear_reactivation:next'
_SWEEP_KEY = 'wear_reactivation:sweep'
# Keys per round trip when many owners are read or moved at once.
_CHUNK = 1000


class Owner(NamedTuple):
    """What is stored about one account; ``last_end`` is None for one that is no indexed owner."""

    last_end: Optional[int]
    next_at: Optional[int]
    lapse: Optional[int]
    step: int
    last_step_at: Optional[int]
    time_zone: Optional[str]
    # Ids of the numbered steps taken in this silence; None when the steps were taken before ids
    # were stored (the caller then knows them by ``step`` alone).
    had: Optional[Tuple[str, ...]] = None
    # Ids taken of the rotation's current round, and the id of the last step of any kind.
    round: Tuple[str, ...] = ()
    last_step_id: Optional[str] = None


def _key(*parts: object) -> str:
    return ':'.join(['wear_reactivation', *(str(part) for part in parts)])


def _text(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _int(value: Optional[str]) -> Optional[int]:
    return int(value) if value is not None and value.isdigit() else None


def _ids(value: Optional[str]) -> Tuple[str, ...]:
    return tuple(part for part in (value or '').split(',') if part)


# ------------------------------------------------------------------ the sweep


def sweep_position() -> Tuple[Optional[str], int]:
    """(uid the account sweep resumes after, None at the start; sweeps finished so far)."""
    raw = {_text(k): _text(v) for k, v in (redis_db.r.hgetall(_SWEEP_KEY) or {}).items()}
    return raw.get('cursor') or None, _int(raw.get('loops')) or 0


def save_sweep(cursor: Optional[str], loops: int) -> None:
    redis_db.r.hset(_SWEEP_KEY, mapping={'cursor': cursor or '', 'loops': str(loops)})


# ------------------------------------------------------------------ owners


def _owner(last_end: Any, next_at: Any, raw: Any) -> Owner:
    state = {_text(k): _text(v) for k, v in (raw or {}).items()}
    return Owner(
        last_end=int(last_end) if last_end is not None else None,
        next_at=int(next_at) if next_at is not None else None,
        lapse=_int(state.get('lapse')),
        step=_int(state.get('step')) or 0,
        last_step_at=_int(state.get('last')),
        time_zone=state.get('tz') or None,
        had=_ids(state['had']) if 'had' in state else None,
        round=_ids(state.get('round')),
        last_step_id=state.get('sent') or None,
    )


def owner(uid: str) -> Owner:
    pipe = redis_db.r.pipeline(transaction=False)
    pipe.zscore(_OWNERS_KEY, uid)
    pipe.zscore(_NEXT_KEY, uid)
    pipe.hgetall(_key('state', uid))
    return _owner(*pipe.execute())


def everyone_waiting(limit: int) -> List[Owner]:
    """What is stored about up to ``limit`` owners with a next step to look at, soonest first.
    Read-only, and it names no owner: an operator's count of who is where in the sequence."""
    rows = redis_db.r.zrangebyscore(_NEXT_KEY, '-inf', '+inf', start=0, num=limit, withscores=True)
    found: List[Owner] = []
    for start in range(0, len(rows), _CHUNK):
        chunk = rows[start : start + _CHUNK]
        pipe = redis_db.r.pipeline(transaction=False)
        for uid, _next_at in chunk:
            pipe.hgetall(_key('state', _text(uid)))
        found.extend(_owner(None, next_at, raw) for (_uid, next_at), raw in zip(chunk, pipe.execute()))
    return found


def start_lapse(uid: str, last_end: int, next_at: int, time_zone: Optional[str]) -> None:
    """The owner's newest pendant row ended at ``last_end``: a silence counted from it has had no
    step, and the first may be looked at from ``next_at``. One writer per owner at a time (the
    job's pass, under its run lock)."""
    state = _key('state', uid)
    pipe = redis_db.r.pipeline()
    pipe.zadd(_OWNERS_KEY, {uid: last_end})
    pipe.zadd(_NEXT_KEY, {uid: next_at})
    pipe.hset(state, mapping={'lapse': str(last_end), 'step': '0', 'tz': time_zone or '', 'had': ''})
    pipe.hdel(state, 'last', 'round', 'sent')
    pipe.expire(state, STATE_TTL_SECONDS)
    pipe.execute()


def take_step(
    uid: str, step: int, at: int, next_at: int, had: Sequence[str], round_so_far: Sequence[str], step_id: str
) -> None:
    """The owner's silence had its ``step``-th step, ``step_id``, at ``at``; the next may be looked
    at from ``next_at``. ``had`` and ``round_so_far`` are the ids to remember with it."""
    state = _key('state', uid)
    pipe = redis_db.r.pipeline()
    pipe.hset(
        state,
        mapping={
            'step': str(step),
            'last': str(at),
            'had': ','.join(had),
            'round': ','.join(round_so_far),
            'sent': step_id,
        },
    )
    pipe.expire(state, STATE_TTL_SECONDS)
    pipe.zadd(_NEXT_KEY, {uid: next_at})
    pipe.execute()


def forget(uid: str) -> None:
    """The account is gone: it leaves the index and the sequence."""
    pipe = redis_db.r.pipeline()
    pipe.zrem(_OWNERS_KEY, uid)
    pipe.zrem(_NEXT_KEY, uid)
    pipe.delete(_key('state', uid))
    pipe.execute()


def set_time_zone(uid: str, time_zone: Optional[str]) -> None:
    """Keep the time zone an owner's 10:00 hour is found by."""
    redis_db.r.hset(_key('state', uid), 'tz', time_zone or '')


def places(uids: Sequence[str]) -> Dict[str, Tuple[Optional[str], int]]:
    """(stored time zone or None, steps taken in its silence) of each owner."""
    found: Dict[str, Tuple[Optional[str], int]] = {}
    for start in range(0, len(uids), _CHUNK):
        chunk = uids[start : start + _CHUNK]
        pipe = redis_db.r.pipeline(transaction=False)
        for uid in chunk:
            pipe.hmget(_key('state', uid), 'tz', 'step')
        for uid, (zone, step) in zip(chunk, pipe.execute()):
            found[uid] = ((_text(zone) or None) if zone is not None else None, _int(_text(step or '0')) or 0)
    return found


def owner_count() -> int:
    return int(redis_db.r.zcard(_OWNERS_KEY))


def waiting_count(until_epoch: int) -> int:
    """Owners whose next step may be looked at by ``until_epoch``."""
    return int(redis_db.r.zcount(_NEXT_KEY, '-inf', until_epoch))


def waiting(now_epoch: int, limit: int) -> List[str]:
    """Up to ``limit`` owners whose next step may be looked at now, longest waiting first."""
    return [_text(uid) for uid in redis_db.r.zrangebyscore(_NEXT_KEY, '-inf', now_epoch, start=0, num=limit)]


def look_again(times: Mapping[str, int]) -> None:
    """Look at each owner's next step from its new time on."""
    uids = list(times)
    for start in range(0, len(uids), _CHUNK):
        redis_db.r.zadd(_NEXT_KEY, {uid: times[uid] for uid in uids[start : start + _CHUNK]})


# ------------------------------------------------------------------ claims


def assigned_arm(uid: str) -> Optional[str]:
    """The arm PostHog took the owner's exposure for; None when it took none yet."""
    raw = redis_db.r.get(_key('assigned', uid))
    return _text(raw) if raw is not None else None


def mark_assigned(uid: str, arm: str) -> None:
    redis_db.r.set(_key('assigned', uid), arm, ex=STATE_TTL_SECONDS, nx=True)


def claim_today(uid: str) -> bool:
    """Atomically claim the owner's one step of the day. Claimed before the send, never refunded."""
    return claim_key(redis_db.r, _key('today', uid), TODAY_TTL_SECONDS)


def claimed_today(uid: str) -> bool:
    """Read-only twin of ``claim_today``."""
    return bool(redis_db.r.exists(_key('today', uid)))


def reserve_daily_slot(day: str, cap: int) -> bool:
    """Atomically take one of the ``cap`` steps of UTC day ``day`` (YYYY-MM-DD). Never refunded."""
    key = _key('day', day)
    pipe = redis_db.r.pipeline()
    pipe.incr(key)
    pipe.expire(key, _DAY_COUNT_TTL_SECONDS)
    return int(pipe.execute()[0]) <= cap


def daily_count(day: str) -> int:
    """How many of the day's steps are taken. Read-only."""
    return int(redis_db.r.get(_key('day', day)) or 0)
