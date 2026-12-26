"""``SET key NX`` for locks, once-only marks and claims, safe when the reply is lost.

Redis can carry out the SET and the reply can still be lost: a timeout, a reset, a restart of
the proxy between us. A plain ``SET NX`` then raises while its own key stays, so every later
caller is told that someone else holds a lock nobody holds, for the whole time to live.

Each call writes a value of its own. After an error the same SET is sent once more: it either
takes the key, or finds the value of this very call, or finds another holder. An error that
persists is raised as before, and the key, if it landed, ends with its time to live.
"""

from typing import Any
from uuid import uuid4


def claim_key(client: Any, key: str, ttl_seconds: int, *, value: str | None = None) -> bool:
    """Set ``key`` for ``ttl_seconds`` if it is absent. True when this call is the one that set it.

    ``value`` must be unique to the call (a holder token); leave it out when nobody releases by token.
    """
    token = uuid4().hex if value is None else value
    try:
        return client.set(key, token, ex=ttl_seconds, nx=True) is not None
    except Exception as error:
        try:
            if client.set(key, token, ex=ttl_seconds, nx=True) is not None:
                return True
            owner = client.get(key)
        except Exception:
            raise error from None
        return (owner.decode() if isinstance(owner, bytes) else owner) == token


_CLAIM_MEMBER = """
if redis.call('SADD', KEYS[1], ARGV[1]) == 1 then
    redis.call('EXPIRE', KEYS[1], ARGV[3])
    redis.call('SET', KEYS[2], ARGV[2], 'EX', 60)
    return 1
end
return redis.call('GET', KEYS[2]) == ARGV[2] and 1 or 0
"""


def claim_member(client: Any, key: str, member: str, ttl_seconds: int) -> bool:
    """``claim_key`` for one member of a set: True when this call is the one that added it."""
    args = (_CLAIM_MEMBER, 2, key, f'{key}:claim:{member}', member, uuid4().hex, ttl_seconds)
    try:
        return client.eval(*args) == 1
    except Exception as error:
        try:
            return client.eval(*args) == 1
        except Exception:
            raise error from None
