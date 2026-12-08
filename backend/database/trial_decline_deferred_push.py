"""Redis state of the deferred trial decline push (utils/other/trial_decline_deferred_push.py).

  trial_decline_push:pending            one member per invoice skipped at night, ``{uid}|{invoice}``,
                                        scored by the Stripe event's created time; key TTL 72 h
  users:{uid}:trial_decline_push:state  the newest Stripe subscription event seen for the owner:
                                        ``{created}|{status}|{latest invoice id}``; TTL 72 h
  trial_decline_push:day:{YYYY-MM-DD}   deferred pushes taken that UTC day; INCR, TTL 2 days

Redis, not Firestore: the pass reads one small sorted set, so it needs no index and no query
across users. The stored ``subscription`` map cannot answer "still past_due on this invoice":
a past_due and a cancelled subscription are both stored as Basic on the same id, and no invoice
id is stored. So the webhook keeps the owner's newest status and invoice here.

Nothing here fails open: a Redis error propagates, so no confirmed state means no push. The
client is read off ``redis_db`` at call time, so importing this module opens no connection.
"""

from typing import List, NamedTuple, Optional

import database.redis_db as redis_db

_PENDING_KEY = 'trial_decline_push:pending'
_KEY_TTL_SECONDS = 72 * 60 * 60
_DAY_COUNT_TTL_SECONDS = 2 * 24 * 60 * 60

# Keep the newer of two events: Stripe does not deliver them in order.
_RECORD_STATE_LUA = """
local current = redis.call('GET', KEYS[1])
if current then
  local at = tonumber(string.match(current, '^([^|]*)'))
  if at and at > tonumber(ARGV[1]) then
    return 0
  end
end
redis.call('SET', KEYS[1], ARGV[1] .. '|' .. ARGV[2] .. '|' .. ARGV[3], 'EX', ARGV[4])
return 1
"""


class PendingMarker(NamedTuple):
    uid: str
    invoice_id: str
    created: int


class OwnerState(NamedTuple):
    created: int
    status: str
    invoice_id: str


def _state_key(uid: str) -> str:
    return f'users:{uid}:trial_decline_push:state'


def _day_key(day: str) -> str:
    return f'trial_decline_push:day:{day}'


def _member(uid: str, invoice_id: str) -> str:
    return f'{uid}|{invoice_id}'


def add_pending(uid: str, invoice_id: str, created: int) -> None:
    """Remember one invoice whose push was skipped at night. uid, invoice id and time only."""
    pipe = redis_db.r.pipeline()
    pipe.zadd(_PENDING_KEY, {_member(uid, invoice_id): int(created)})
    pipe.expire(_PENDING_KEY, _KEY_TTL_SECONDS)
    pipe.execute()


def pending(limit: int) -> List[PendingMarker]:
    """The oldest ``limit`` markers. A member that does not parse is skipped."""
    markers = []
    for member, score in redis_db.r.zrange(_PENDING_KEY, 0, limit - 1, withscores=True):
        text = member.decode() if isinstance(member, bytes) else str(member)
        uid, sep, invoice_id = text.partition('|')
        if sep and uid and invoice_id:
            markers.append(PendingMarker(uid, invoice_id, int(score)))
    return markers


def drop_pending(uid: str, invoice_id: str) -> None:
    redis_db.r.zrem(_PENDING_KEY, _member(uid, invoice_id))


def drop_pending_created_before(created: int) -> int:
    """Remove every marker created before ``created``. Returns how many."""
    return int(redis_db.r.zremrangebyscore(_PENDING_KEY, '-inf', f'({int(created)}'))


def record_owner_state(uid: str, created: int, status: str, invoice_id: str) -> None:
    """Keep the owner's newest subscription status and invoice; an older event changes nothing."""
    redis_db.r.eval(_RECORD_STATE_LUA, 1, _state_key(uid), int(created), status, invoice_id, _KEY_TTL_SECONDS)


def owner_state(uid: str) -> Optional[OwnerState]:
    raw = redis_db.r.get(_state_key(uid))
    if raw is None:
        return None
    text = raw.decode() if isinstance(raw, bytes) else str(raw)
    parts = text.split('|', 2)
    if len(parts) != 3:
        return None
    try:
        return OwnerState(int(parts[0]), parts[1], parts[2])
    except ValueError:
        return None


def reserve_daily_slot(day: str, cap: int) -> bool:
    """Atomically take one of the ``cap`` deferred pushes of UTC day ``day``. Never refunded."""
    key = _day_key(day)
    pipe = redis_db.r.pipeline()
    pipe.incr(key)
    pipe.expire(key, _DAY_COUNT_TTL_SECONDS)
    return int(pipe.execute()[0]) <= cap


def daily_count(day: str) -> int:
    return int(redis_db.r.get(_day_key(day)) or 0)
