"""Old recordings the server refused while telling the phone to keep them (Redis), one sorted set per owner.

Member: the file name's hash. Score: its capture time, negative once the server took the file, so that it no
longer makes others wait but can still come back. Owner and names are one-way hashes.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

from database.redis_connection import create_bounded_redis_client
from database.stuck_people import file_hashes, owner_key

# Guards memory only, far above any real backlog: a file dropped here is refused for good once the others are taken.
MAX_FILES_PER_OWNER = 32_768
_REDIS_TIMEOUT_SECONDS = 0.5
_client: Any = None


def _redis() -> Any:
    global _client
    if _client is None:
        _client = create_bounded_redis_client(_REDIS_TIMEOUT_SECONDS)
    return _client


def key_of(uid: str) -> str:
    return 'waiting_uploads:v1:' + owner_key(uid)


def remember(uid: str, captured: Mapping[str, float], *, oldest: float, keep_seconds: int) -> None:
    key = key_of(uid)
    pipe = _redis().pipeline()
    pipe.zadd(key, dict(zip(file_hashes(captured), captured.values())))
    pipe.zremrangebyscore(key, f'({-oldest}', f'({oldest}')  # Waiting and taken files alike.
    pipe.zremrangebyrank(key, MAX_FILES_PER_OWNER, -1)
    pipe.expire(key, keep_seconds)
    pipe.execute()


def accept(uid: str, captured: Mapping[str, float]) -> None:
    _redis().zadd(key_of(uid), {name: -time for name, time in zip(file_hashes(captured), captured.values())}, xx=True)


def lookup(uid: str, names: Collection[str]) -> tuple[bool, bool]:
    """Whether every one of ``names`` is recorded, and whether this owner has a recorded file still waiting."""
    pipe = _redis().pipeline()
    pipe.zmscore(key_of(uid), file_hashes(names))
    pipe.zcount(key_of(uid), 0, '+inf')
    scores, held = pipe.execute()
    return None not in scores, held > 0
