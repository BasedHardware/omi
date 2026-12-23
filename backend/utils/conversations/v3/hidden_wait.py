"""One silence-deadline wait per owner while every live listen session hides the transcript (SCA-10535).

Experiment ``hidden_silence_planning`` (default off). The recording rows stay the only durable obligation
(``v3_pending``); this module keeps one Redis hash per owner that says a wake for them is already scheduled:

* ``at``    when the owner's deadline task is due. Written after the task exists, so it always names a real task.
* ``seen``  when the owner's latest speech landed.
* ``cap``   when the open conversation reaches the window cap: the wait never moves past it.
* ``r:<id>`` recordings whose speech this wait covers.
* ``a:<id>`` open recordings that owe a pass only for their audio files; the wake at close carries it.

Every doubt answers like today's code: presence that is not ``hidden``, a missing record, a Redis error or the
switch off means an ordinary wake or a full pass, never a longer wait. A builder pass deletes the record before it
reads its sources, so a write is either read by that pass or arms the next wait.
"""

import math
import time
from datetime import datetime, timezone
from typing import Any, Callable

from config import reliability_experiments
from config.conversations_v3 import boundary_seconds, max_window_seconds, stretch_cohesion_enabled
from database.redis_connection import create_bounded_redis_client
from utils.conversations.v3 import wake_attribution
from utils.observability.fallback import record_fallback
from utils.stt import demand_presence

# A deadline task that has not run this long after it was due is overdue: the next write schedules another one and
# the sweep may wake the owner.
GRACE_SECONDS = 120
# Outlives the longest window cap, so a slow queue cannot make a wait forget its cap. Bounded: it is only a hint.
RECORD_TTL_SECONDS = 6 * 3600
# A cap already reached is looked at again this soon, the builder's own shortest wake: the line that crosses it may
# not have landed when the pass at the cap ran.
CAP_RETRY_SECONDS = 60

# Creates the deadline task at an instant (``triggers._hidden_deadline_task``).
Create = Callable[[datetime], Any]


def enabled(uid: str) -> bool:
    return reliability_experiments.enabled(reliability_experiments.HIDDEN_SILENCE_PLANNING_FLAG_KEY, uid)


def hidden(uid: str) -> bool:
    """The switch is on and every live session of the owner hides the transcript, with a live lease."""
    return enabled(uid) and demand_presence.owner_presence(uid) == 'hidden'


def _key(uid: str) -> str:
    return demand_presence.owner_key('v3-hidden-wait', uid)


def _redis() -> Any:
    return create_bounded_redis_client(demand_presence.READ_TIMEOUT_SECONDS)


def _delay() -> int:
    """The builder's shortest silence deadline (``service._after_projection``)."""
    return min(boundary_seconds(cohesion=stretch_cohesion_enabled()))


def _number(value: Any) -> float | None:
    return None if value is None else float(value)


def _waiting(at: float | None, now: float) -> bool:
    return at is not None and at + GRACE_SECONDS > now


def _fell_back(to_mode: str) -> None:
    record_fallback(
        component='conversations_v3',
        from_mode='hidden_wait',
        to_mode=to_mode,
        reason='gate_unavailable',
        outcome='recovered',
    )


def _schedule(uid: str, client: Any, create: Create, at: float) -> None:
    due = math.ceil(at)
    create(datetime.fromtimestamp(due, timezone.utc))
    with client.pipeline() as pipe:
        pipe.hset(_key(uid), 'at', due)
        pipe.expire(_key(uid), RECORD_TTL_SECONDS)
        pipe.execute()


def write(uid: str, cid: str, create: Create, *, speech: bool = True) -> bool:
    """Whether a committed write to ``cid`` is covered by the owner's wait. False: wake the builder as today.

    ``speech`` False (a write that changed no words) joins the wait without moving its deadline. A silence as long
    as the deadline that no pass has read yet (a late task) is not waited out again: it is planned now."""
    if not hidden(uid):
        return False
    try:
        now, delay, cap = time.time(), _delay(), max_window_seconds()
        client, key = _redis(), _key(uid)
        with client.pipeline() as pipe:
            pipe.hmget(key, 'seen', 'at', 'cap')
            (pipe.hset if speech else pipe.hsetnx)(key, 'seen', now)
            pipe.hset(key, f'r:{cid}', 1)
            if cap:
                pipe.hsetnx(key, 'cap', now + cap)
            pipe.expire(key, RECORD_TTL_SECONDS)
            stored = pipe.execute()[0]
        seen, at, stored_cap = (_number(value) for value in stored)
        if speech and seen is not None and now - seen >= delay:
            return False
        if _waiting(at, now):
            wake_attribution.wake('hidden_silence', 'coalesced')
            return True
        limit = stored_cap if stored_cap is not None else now + (cap or delay)
        _schedule(uid, client, create, max(now + CAP_RETRY_SECONDS, min(now + delay, limit)))
        return True
    except Exception:
        _fell_back('ordinary_wake')
        return False


def audio(uid: str, cid: str) -> bool:
    """Whether an open recording's audio change waits for the wake at its close."""
    if not hidden(uid):
        return False
    try:
        with _redis().pipeline() as pipe:
            pipe.hset(_key(uid), f'a:{cid}', 1)
            pipe.expire(_key(uid), RECORD_TTL_SECONDS)
            pipe.execute()
        return True
    except Exception:
        _fell_back('ordinary_wake')
        return False


def group(uid: str, create: Create, *, at: datetime, settle_from: datetime, start: datetime) -> bool:
    """Whether the still-open conversation a pass just planned waits here instead of on its own timer."""
    if not hidden(uid):
        return False
    try:
        now, cap = time.time(), max_window_seconds()
        limit = start.timestamp() + cap if cap else None
        client, key = _redis(), _key(uid)
        with client.pipeline() as pipe:
            pipe.hget(key, 'at')
            pipe.hsetnx(key, 'seen', settle_from.timestamp())
            if limit is not None:
                pipe.hset(key, 'cap', limit)
            pipe.expire(key, RECORD_TTL_SECONDS)
            waiting = _number(pipe.execute()[0])
        due = at.timestamp() if limit is None else max(now + CAP_RETRY_SECONDS, min(at.timestamp(), limit))
        if waiting is None or not _waiting(waiting, now) or (limit is not None and waiting > limit):
            _schedule(uid, client, create, due)
        return True
    except Exception:
        _fell_back('ordinary_wake')
        return False


def due(uid: str, create: Create) -> bool:
    """Whether a deadline task must run the full pass. False: speech continued and the wait has a later task."""
    if not hidden(uid):
        return True
    try:
        client, now = _redis(), time.time()
        seen, at, cap = (_number(value) for value in client.hmget(_key(uid), 'seen', 'at', 'cap'))
        if cap is not None and cap <= now:
            return True
        if at is not None and at > now:
            return False  # a later task already carries this wait
        if seen is None or seen + _delay() <= now:
            return True
        deadline = seen + _delay()
        _schedule(uid, client, create, deadline if cap is None else min(deadline, cap))
        return False
    except Exception:
        _fell_back('full_pass')
        return True


def clear(uid: str) -> None:
    """A builder pass is about to read the owner's sources: whatever lands from here on arms its own wait."""
    if not enabled(uid):
        return
    try:
        _redis().delete(_key(uid))
    except Exception:
        _fell_back('stale_record')


def covered(uid: str) -> frozenset[str]:
    """The pending recordings that owe no wake yet. Empty when the wait's task is overdue, or on any doubt."""
    if not hidden(uid):
        return frozenset()
    try:
        record = {
            name.decode() if isinstance(name, bytes) else name: value
            for name, value in _redis().hgetall(_key(uid)).items()
        }
        speech = {name[2:] for name in record if name.startswith('r:')}
        audio_only = {name[2:] for name in record if name.startswith('a:')} - speech
        if _waiting(_number(record.get('at')), time.time()):
            return frozenset(speech | audio_only)
        if speech:
            _fell_back('overdue')
        return frozenset(audio_only)
    except Exception:
        _fell_back('ordinary_wake')
        return frozenset()


def pending_speech(uid: str) -> bool:
    """Whether speech waits for a deadline, whatever presence says now (the transcript just became visible)."""
    if not enabled(uid):
        return False
    try:
        return bool(_redis().hexists(_key(uid), 'at'))
    except Exception:
        _fell_back('ordinary_wake')
        return False
