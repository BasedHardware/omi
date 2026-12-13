"""Redis marker of checkout's prepaid-year ask (utils/prepaid_order_ask.py).

  prepaid_order_ask:{uid}  the account was asked; SET NX, TTL 24 h. While it lives, a new Checkout goes through.

Nothing here fails open: a Redis error propagates and the caller lets the purchase through. The client is the
1 s-bounded one, read off ``redis_db`` at call time, so importing this module opens no connection.
"""

import database.redis_db as redis_db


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
