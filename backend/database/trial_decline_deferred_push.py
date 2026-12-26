"""Redis state of the deferred trial decline push (utils/other/trial_decline_deferred_push.py).

  trial_decline_push:pending            one member per invoice skipped at night,
                                        ``{uid}|{invoice}|{webhook mode}``, scored by the Stripe
                                        event's created time; key TTL 72 h
  users:{uid}:trial_decline_push:state  the newest Stripe subscription event seen for the owner:
                                        ``{created}|{status}|{cancel}|{retry}|{latest invoice id}``;
                                        cancel ``1`` when a cancel is scheduled, retry ``1``/``0``
                                        when the event carries the invoice's next attempt, else
                                        empty; TTL 72 h
  trial_decline_push:day:{YYYY-MM-DD}   deferred pushes taken that UTC day; INCR, TTL 2 days

Redis, not Firestore: the pass reads one small sorted set, so it needs no index and no query
across users. The stored ``subscription`` map cannot answer "still past_due on this invoice":
a past_due and a cancelled subscription are both stored as Basic on the same id, and no invoice
id is stored. So the webhook keeps the owner's newest status, cancel and invoice here.

Nothing here fails open: a Redis error propagates, so no confirmed state means no push. The
client is read off ``redis_db`` at call time, so importing this module opens no connection.
"""

from typing import List, NamedTuple, Optional

import database.redis_db as redis_db

_PENDING_KEY = 'trial_decline_push:pending'
_KEY_TTL_SECONDS = 72 * 60 * 60
_DAY_COUNT_TTL_SECONDS = 2 * 24 * 60 * 60

# Keep the newer of two events: Stripe does not deliver them in order. ``created`` is whole
# seconds and two events can share one, so on a tie the stored state is kept unless it is the
# one that would send (past_due, no cancel, retry not known to be over): the safer state wins.
_RECORD_STATE_LUA = """
local function sends(value)
  local status, cancel, retry = string.match(value, '^[^|]*|([^|]*)|([^|]*)|([^|]*)|')
  return status == 'past_due' and cancel == '0' and retry ~= '0'
end
local current = redis.call('GET', KEYS[1])
if current then
  local at = tonumber(string.match(current, '^([^|]*)'))
  local incoming = tonumber(ARGV[1])
  if at and (at > incoming or (at == incoming and not sends(current))) then
    return 0
  end
end
redis.call('SET', KEYS[1], ARGV[1] .. '|' .. ARGV[2] .. '|' .. ARGV[3] .. '|' .. ARGV[4] .. '|' .. ARGV[5], 'EX', ARGV[6])
return 1
"""


class PendingMarker(NamedTuple):
    uid: str
    invoice_id: str
    created: int
    # The webhook's TRIAL_DECLINE_PUSH_MODE when it wrote the marker: 'on' or 'dry_run'.
    mode: str


class OwnerState(NamedTuple):
    created: int
    status: str
    cancel_scheduled: bool
    # True or False when the event carried the invoice's next attempt; None when it did not.
    retry_scheduled: Optional[bool]
    invoice_id: str


def state_key(uid: str) -> str:
    return f'users:{uid}:trial_decline_push:state'


def _day_key(day: str) -> str:
    return f'trial_decline_push:day:{day}'


def _member(uid: str, invoice_id: str, mode: str) -> str:
    return f'{uid}|{invoice_id}|{mode}'


def add_pending(uid: str, invoice_id: str, created: int, mode: str) -> None:
    """Remember one invoice whose push was skipped at night: uid, invoice id, time and mode only."""
    pipe = redis_db.r.pipeline()
    pipe.zadd(_PENDING_KEY, {_member(uid, invoice_id, mode): int(created)})
    pipe.expire(_PENDING_KEY, _KEY_TTL_SECONDS)
    pipe.execute()


def pending_exists() -> bool:
    return bool(redis_db.r.exists(_PENDING_KEY))


def pending(limit: int) -> List[PendingMarker]:
    """The oldest ``limit`` markers. A member that does not parse is skipped."""
    markers = []
    for member, score in redis_db.r.zrange(_PENDING_KEY, 0, limit - 1, withscores=True):
        text = member.decode() if isinstance(member, bytes) else str(member)
        parts = text.split('|')
        if len(parts) == 3 and all(parts):
            markers.append(PendingMarker(parts[0], parts[1], int(score), parts[2]))
    return markers


def drop_pending(marker: PendingMarker) -> None:
    redis_db.r.zrem(_PENDING_KEY, _member(marker.uid, marker.invoice_id, marker.mode))


def drop_pending_created_before(created: int) -> int:
    """Remove every marker created before ``created``. Returns how many."""
    return int(redis_db.r.zremrangebyscore(_PENDING_KEY, '-inf', f'({int(created)}'))


def record_owner_state(
    uid: str, created: int, status: str, cancel_scheduled: bool, retry_scheduled: Optional[bool], invoice_id: str
) -> None:
    """Keep the owner's newest subscription state; an older event, or a tie that would send, changes nothing."""
    retry = '' if retry_scheduled is None else ('1' if retry_scheduled else '0')
    redis_db.r.eval(
        _RECORD_STATE_LUA,
        1,
        state_key(uid),
        int(created),
        status,
        '1' if cancel_scheduled else '0',
        retry,
        invoice_id,
        _KEY_TTL_SECONDS,
    )


def owner_state(uid: str) -> Optional[OwnerState]:
    raw = redis_db.r.get(state_key(uid))
    if raw is None:
        return None
    text = raw.decode() if isinstance(raw, bytes) else str(raw)
    parts = text.split('|', 4)
    if len(parts) != 5 or parts[2] not in ('0', '1') or parts[3] not in ('', '0', '1'):
        return None
    try:
        created = int(parts[0])
    except ValueError:
        return None
    retry = None if parts[3] == '' else parts[3] == '1'
    return OwnerState(created, parts[1], parts[2] == '1', retry, parts[4])


def reserve_daily_slot(day: str, cap: int) -> bool:
    """Atomically take one of the ``cap`` deferred pushes of UTC day ``day``. Never refunded."""
    key = _day_key(day)
    pipe = redis_db.r.pipeline()
    pipe.incr(key)
    pipe.expire(key, _DAY_COUNT_TTL_SECONDS)
    return int(pipe.execute()[0]) <= cap


def daily_count(day: str) -> int:
    return int(redis_db.r.get(_day_key(day)) or 0)
