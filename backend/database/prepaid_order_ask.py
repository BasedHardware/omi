"""Reads and the Redis marker of checkout's prepaid-plan ask (utils/prepaid_order_ask.py).

  prepaid_order_ask:{uid}  the account was asked; SET NX, TTL 24 h. While it lives, a new Checkout goes through.
  users/{uid}              read only: whether the app profile exists, and its subscription plan.

Nothing here fails open: an error propagates and the caller lets the purchase through. The Redis client is the
1 s-bounded one, read off ``redis_db`` at call time, so importing this module opens no connection.
"""

from typing import Optional

import database.redis_db as redis_db
from database._client import db


def _key(uid: str) -> str:
    return f'prepaid_order_ask:{uid}'


def _client():
    with redis_db.bounded_redis():
        return redis_db.request_deadline_redis_client()


def asked(uid: str) -> bool:
    return bool(_client().exists(_key(uid)))


def mark_asked(uid: str, ttl_seconds: int) -> bool:
    """True when this call set the marker; False when another attempt already had."""
    return bool(_client().set(_key(uid), '1', nx=True, ex=ttl_seconds))


def app_profile_plan(uid: str) -> tuple[bool, Optional[str]]:
    """Whether the account has an app profile, and the plan on it (None when unset)."""
    snapshot = db.collection('users').document(uid).get(['subscription.plan'])
    if not snapshot.exists:
        return False, None
    subscription = (snapshot.to_dict() or {}).get('subscription')
    plan = subscription.get('plan') if isinstance(subscription, dict) else None
    return True, plan if isinstance(plan, str) else None
