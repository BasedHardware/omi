"""Redis state of the automatic move to monthly after a yearly charge keeps failing (utils/auto_monthly.py).

  users:{uid}:auto_monthly:{invoice}   hash, one per unpaid yearly invoice; TTL 45 days
      price_id, monthly_amount, yearly_amount, currency, plan   what the notice promises
      payment_method                                           the default card when the notice was planned
      created                                                  when the notice was planned
      notice_at, devices, not_before                           set once a device accepted the notice
      started, outcome, finished                               the one automatic attempt
      restore_pending                                          the attempt ended but the yearly invoice may
                                                               still be paused; reconciliation resumes it
      told                                                     the paid move was announced (event and push)
  auto_monthly:pushes                  sorted set of pushes waiting for 10:00 local,
                                       ``{uid}|{invoice}|{before|after}`` scored by creation; TTL 72 h
  auto_monthly:started                 sorted set ``{uid}|{subscription}|{invoice}`` of attempts in flight,
                                       scored by start; an old member is an attempt that never finished
                                       (no outcome known, or collection not yet restored)
  auto_monthly:moved                   sorted set ``{subscription}|{monthly invoice}`` of paid automatic moves,
                                       by time
  auto_monthly:safety_ok               set for an hour after the safety stop counted and passed
  users:{uid}:auto_monthly:moved       hash of the last automatic paid move (amount, currency, at, invoice);
                                       TTL 30 days
  auto_monthly:stopped                 set by the safety stop; while present nobody is enrolled

Nothing here fails open: a Redis error propagates, so without confirmed state no notice counts and
nothing is charged. The client is read off ``redis_db`` at call time; importing opens no connection.
"""

from typing import Dict, List, NamedTuple, Optional

import database.redis_db as redis_db

RECORD_TTL_SECONDS = 45 * 24 * 60 * 60
PUSHES_TTL_SECONDS = 72 * 60 * 60
MOVED_TTL_SECONDS = 30 * 24 * 60 * 60
MOVED_KEPT = 2000

_PUSHES_KEY = 'auto_monthly:pushes'
_STARTED_KEY = 'auto_monthly:started'
_MOVED_KEY = 'auto_monthly:moved'
_STOPPED_KEY = 'auto_monthly:stopped'
_SAFETY_OK_KEY = 'auto_monthly:safety_ok'
_RULE_STATE_KEY = 'auto_monthly:rule_state'

BEFORE, AFTER = 'before', 'after'

# Record the first acceptance only: a second pass must not move ``not_before`` later or earlier.
_ACCEPT_LUA = """
if redis.call('HEXISTS', KEYS[1], 'notice_at') == 1 then return 0 end
if redis.call('EXISTS', KEYS[1]) == 0 then return 0 end
redis.call('HSET', KEYS[1], 'notice_at', ARGV[1], 'devices', ARGV[2], 'not_before', ARGV[3])
return 1
"""

# One automatic attempt per invoice: the first caller takes ``started``.
_START_LUA = """
if redis.call('HEXISTS', KEYS[1], 'started') == 1 then return 0 end
if redis.call('EXISTS', KEYS[1]) == 0 then return 0 end
redis.call('HSET', KEYS[1], 'started', ARGV[1])
redis.call('ZADD', KEYS[2], ARGV[1], ARGV[2])
return 1
"""


class PendingPush(NamedTuple):
    uid: str
    invoice_id: str
    kind: str
    created: int


class Started(NamedTuple):
    uid: str
    subscription_id: str
    invoice_id: str
    started: int


def record_key(uid: str, invoice_id: str) -> str:
    return f'users:{uid}:auto_monthly:{invoice_id}'


def _moved_key(uid: str) -> str:
    return f'users:{uid}:auto_monthly:moved'


def _text(value) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _hash(key: str) -> Dict[str, str]:
    return {_text(field): _text(value) for field, value in (redis_db.r.hgetall(key) or {}).items()}


def record(uid: str, invoice_id: str) -> Dict[str, str]:
    """The invoice's record; {} when there is none."""
    return _hash(record_key(uid, invoice_id))


def plan_notice(uid: str, invoice_id: str, fields: Dict[str, str]) -> bool:
    """Create the invoice's record with what the notice will promise. False when it already exists."""
    key = record_key(uid, invoice_id)
    pipe = redis_db.r.pipeline()
    pipe.hsetnx(key, 'created', fields['created'])
    pipe.expire(key, RECORD_TTL_SECONDS)
    created, _ = pipe.execute()
    if not created:
        return False
    redis_db.r.hset(key, mapping={name: value for name, value in fields.items() if name != 'created'})
    return True


def accept_notice(uid: str, invoice_id: str, at: int, devices: int, not_before: int) -> bool:
    """A device accepted the notice. False when one already had, or the record is gone."""
    return bool(redis_db.r.eval(_ACCEPT_LUA, 1, record_key(uid, invoice_id), int(at), int(devices), int(not_before)))


def note(uid: str, invoice_id: str, **fields: str) -> None:
    """Set fields on an existing record (outcome, finished, a skip reason)."""
    key = record_key(uid, invoice_id)
    if redis_db.r.exists(key):
        redis_db.r.hset(key, mapping=fields)


def start_attempt(uid: str, subscription_id: str, invoice_id: str, at: int) -> bool:
    """Take the invoice's one automatic attempt. False when it was taken before."""
    member = f'{uid}|{subscription_id}|{invoice_id}'
    return bool(redis_db.r.eval(_START_LUA, 2, record_key(uid, invoice_id), _STARTED_KEY, int(at), member))


def finish_attempt(uid: str, subscription_id: str, invoice_id: str, outcome: str, at: int) -> None:
    pipe = redis_db.r.pipeline()
    pipe.hset(record_key(uid, invoice_id), mapping={'outcome': outcome, 'finished': int(at)})
    pipe.expire(record_key(uid, invoice_id), RECORD_TTL_SECONDS)
    pipe.zrem(_STARTED_KEY, f'{uid}|{subscription_id}|{invoice_id}')
    pipe.execute()


def claim(uid: str, invoice_id: str, field: str, at: int) -> bool:
    """Set ``field`` on the invoice's record once. True only for the first caller."""
    return bool(redis_db.r.hsetnx(record_key(uid, invoice_id), field, int(at)))


def unfinished_attempts(started_before: int, limit: int = 20) -> List[Started]:
    """Attempts started before ``started_before`` that never recorded an outcome."""
    rows = redis_db.r.zrangebyscore(_STARTED_KEY, '-inf', f'({int(started_before)}', 0, limit, withscores=True)
    attempts = []
    for member, score in rows:
        parts = _text(member).split('|')
        if len(parts) == 3 and all(parts):
            attempts.append(Started(parts[0], parts[1], parts[2], int(score)))
    return attempts


def add_push(uid: str, invoice_id: str, kind: str, created: int) -> None:
    """Leave one push for the notifications job to send at 10:00 local."""
    pipe = redis_db.r.pipeline()
    pipe.zadd(_PUSHES_KEY, {f'{uid}|{invoice_id}|{kind}': int(created)})
    pipe.expire(_PUSHES_KEY, PUSHES_TTL_SECONDS)
    pipe.execute()


def pushes_exist() -> bool:
    return bool(redis_db.r.exists(_PUSHES_KEY))


def pushes(limit: int) -> List[PendingPush]:
    """The oldest ``limit`` waiting pushes. A member that does not parse is skipped."""
    waiting = []
    for member, score in redis_db.r.zrange(_PUSHES_KEY, 0, limit - 1, withscores=True):
        parts = _text(member).split('|')
        if len(parts) == 3 and all(parts) and parts[2] in (BEFORE, AFTER):
            waiting.append(PendingPush(parts[0], parts[1], parts[2], int(score)))
    return waiting


def drop_push(push: PendingPush) -> bool:
    """Remove a waiting push. True for the caller that removed it, so two passes never both send."""
    return bool(redis_db.r.zrem(_PUSHES_KEY, f'{push.uid}|{push.invoice_id}|{push.kind}'))


def record_moved(
    uid: str, subscription_id: str, monthly_invoice_id: str, at: int, confirmation: Optional[Dict[str, str]] = None
) -> None:
    """A paid automatic move: the charge the safety stop watches and what the app confirms."""
    pipe = redis_db.r.pipeline()
    if confirmation:
        key = _moved_key(uid)
        pipe.hset(key, mapping=confirmation)
        pipe.expire(key, MOVED_TTL_SECONDS)
    if monthly_invoice_id:
        pipe.zadd(_MOVED_KEY, {f'{subscription_id}|{monthly_invoice_id}': int(at)})
        pipe.zremrangebyrank(_MOVED_KEY, 0, -(MOVED_KEPT + 1))
    pipe.execute()


def moved(uid: str) -> Dict[str, str]:
    """The account's last automatic paid move within 30 days; {} when there is none."""
    return _hash(_moved_key(uid))


def moved_charges(limit: int) -> List[str]:
    """Monthly invoice ids of the newest ``limit`` paid moves."""
    ids = []
    for member in redis_db.r.zrevrange(_MOVED_KEY, 0, limit - 1):
        parts = _text(member).split('|')
        if len(parts) == 2 and parts[1]:
            ids.append(parts[1])
    return ids


def safety_passed() -> bool:
    """The safety stop counted and passed within the last hour."""
    return bool(redis_db.r.exists(_SAFETY_OK_KEY))


def note_safety_passed(at: int, ttl: int) -> None:
    redis_db.r.set(_SAFETY_OK_KEY, int(at), ex=int(ttl))


def note_rule_state(active: bool, ttl: int) -> None:
    """The backend tells the notifications job, which cannot read the flag store, whether the rule is on."""
    redis_db.r.set(_RULE_STATE_KEY, 'on' if active else 'off', ex=int(ttl))


def rule_state() -> Optional[bool]:
    """True or False as the backend last published it; None when it published nothing within the hour."""
    raw = redis_db.r.get(_RULE_STATE_KEY)
    return None if raw is None else _text(raw) == 'on'


def stop(reason: str, at: int) -> None:
    redis_db.r.set(_STOPPED_KEY, f'{int(at)}|{reason}')


def stopped() -> Optional[str]:
    raw = redis_db.r.get(_STOPPED_KEY)
    return _text(raw) if raw is not None else None
