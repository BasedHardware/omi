"""Redis claims of the summary-ready push (utils/other/summary_ready_push.py).

  summary_ready_push:conv:{uid}:{conversation_id}  the one push a conversation may get; SET NX, TTL 30 days
  summary_ready_push:slot:{uid}:{0..2}              the push of the first, second, third conversation; SET NX
                                                    (a card re-created under a new id keeps its slot)
  summary_ready_push:account:{uid}                  pushes the account has taken; INCR, TTL 30 days
  summary_ready_push:settled:{uid}                  the account is past its pushes; skip its reads; TTL 30 days
  summary_ready_push:day:{YYYY-MM-DD}               accounts pushed that UTC day; INCR, TTL 2 days

Unlike most of ``database/redis_db.py`` nothing here fails open: a Redis error propagates, so
no confirmed claim means no push. The client is read off ``redis_db`` at call time, so importing
this module opens no connection.
"""

import database.redis_db as redis_db
from database.redis_claims import claim_key

# Longer than the 14-day window, so every claim outlives the window it guards.
CLAIM_TTL_SECONDS = 30 * 24 * 60 * 60
_DAY_COUNT_TTL_SECONDS = 2 * 24 * 60 * 60


def _conversation_key(uid: str, conversation_id: str) -> str:
    return f'summary_ready_push:conv:{uid}:{conversation_id}'


def _slot_key(uid: str, slot: int) -> str:
    return f'summary_ready_push:slot:{uid}:{slot}'


def _account_key(uid: str) -> str:
    return f'summary_ready_push:account:{uid}'


def _settled_key(uid: str) -> str:
    return f'summary_ready_push:settled:{uid}'


def _day_key(day: str) -> str:
    return f'summary_ready_push:day:{day}'


def claim_conversation(uid: str, conversation_id: str) -> bool:
    """Atomically claim the one push a conversation may get. Claimed before the send, never refunded."""
    return claim_key(redis_db.r, _conversation_key(uid, conversation_id), CLAIM_TTL_SECONDS)


def conversation_claimed(uid: str, conversation_id: str) -> bool:
    """Read-only twin of ``claim_conversation``."""
    return bool(redis_db.r.exists(_conversation_key(uid, conversation_id)))


def claim_slot(uid: str, slot: int) -> bool:
    """Atomically claim the push of the account's ``slot``-th conversation (0-based). Never refunded."""
    return claim_key(redis_db.r, _slot_key(uid, slot), CLAIM_TTL_SECONDS)


def slot_claimed(uid: str, slot: int) -> bool:
    """Read-only twin of ``claim_slot``."""
    return bool(redis_db.r.exists(_slot_key(uid, slot)))


def reserve_account_slot(uid: str, cap: int) -> bool:
    """Atomically take one of the ``cap`` pushes an account may ever get. Never refunded."""
    key = _account_key(uid)
    pipe = redis_db.r.pipeline()
    pipe.incr(key)
    pipe.expire(key, CLAIM_TTL_SECONDS)
    return int(pipe.execute()[0]) <= cap


def account_settled(uid: str) -> bool:
    return bool(redis_db.r.exists(_settled_key(uid)))


def mark_account_settled(uid: str) -> None:
    """The account can get no more pushes (past its window or its three); later passes skip its reads."""
    redis_db.r.set(_settled_key(uid), '1', ex=CLAIM_TTL_SECONDS)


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
