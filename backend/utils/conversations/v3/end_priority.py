"""A user's End goes first on the account's builder lock (reliability experiment ``end_lock_priority``).

One lock per account (the ``builder`` lease) serialises every builder pass, because a pass plans and
writes account-wide state. Baseline: a pass that finds the lock held answers busy at once. For the task
that carries a user's End (the user lane) the queue then retries on its backoff (2, 4, 8, 16, 32 s), and
while background passes of the same account run back to back, each holding the lock for a row of outline
model calls, those retries can keep missing the short gaps between them.

With the experiment on for the account:

- The End's task waits. A user-lane pass that finds the lock held retries the claim every
  ``STEP_SECONDS`` for at most ``WAIT_SECONDS`` (at most ``WAIT_SECONDS / STEP_SECONDS`` further claims,
  one lease read each) before it answers busy as today. While it waits it keeps a short-lived Redis key
  that says an End is waiting for this account, refreshed at every step and removed when the wait ends.
- A background pass steps aside. Right before each outline model call, and only there, it reads that key.
  When it is set the pass stops the way a pass that lost a race stops (``service.RACES``): nothing is
  committed, the next-minute wake is scheduled, the lock is released and the task is answered ``raced``.
  Every outline it already paid for was stored with the lock document as it was answered
  (``store.save_outline``), so the next pass reuses them. The End's pass plans the whole account, so it
  also does what the background pass left.
- At most ``YIELDS_PER_WINDOW`` passes of one account step aside per ``YIELD_WINDOW_SECONDS``; past that
  a background pass runs to its end and an End waits for it like for any other pass.

Everything in Redis is best effort. A fault reads as "nobody is waiting" for a background pass, which then
stops looking for the rest of the pass, and as "wait without the key" for the End. The lock, what a pass
writes and every lease-fenced write are untouched: only who gets the lock next changes.

The measurements here are taken for every account, admitted or not.
"""

import asyncio
import logging
import time
from uuid import uuid4

from config import reliability_experiments
from database import redis_db
from utils.conversations.v3 import Conflict, handoff, metrics, pass_budget
from utils.executors import db_executor, run_blocking, submit_with_context
from utils.sync import stage as sync_stage

logger = logging.getLogger(__name__)

EXPERIMENT = reliability_experiments.END_LOCK_PRIORITY_FLAG_KEY
WAIT_SECONDS = 8.0
STEP_SECONDS = 1.0
# The key outlives two missed refreshes, and a waiter that died takes it along within this long.
MARK_SECONDS = 2
YIELD_WINDOW_SECONDS = 60
YIELDS_PER_WINDOW = 4

# How a user-lane pass got (or did not get) the lock, for omi_conversations_v3_end_lock_wait_seconds.
FREE, BUSY, GOT, GAVE_UP, STOPPED = 'free', 'busy', 'got', 'gave_up', 'stopped'


# The reason a background pass that steps aside raises as a ``Conflict``; its pass handles it as a lost race
# and counts it under this label (omi_conversations_v3_races_total).
YIELD_REASON = 'end_waiting'


def enabled(uid: str | None) -> bool:
    return reliability_experiments.enabled(EXPERIMENT, uid)


def carries_end(lane, *, on_open, derive) -> bool:
    """Whether this pass is the task of a user's End: the user lane's own builder pass."""
    return lane == handoff.USER and not on_open and not derive


def steps_aside(lane, *, background, on_open, derive, internal_end) -> bool:
    """Whether this pass is one nobody waits for: an ordinary or settlement wake on the builder queue."""
    return bool(background) and lane == handoff.BACKGROUND and not (on_open or derive or internal_end)


def roles(uid, lane, *, background, on_open, derive, internal_end, first_pass):
    """What this pass has to do with a waiting End: ``(ends_first, watch)``.

    ``ends_first`` is None unless this is the first pass of an End's delivery, then whether the account is
    admitted (False is still measured). ``watch`` is a look-out for an admitted account's background pass,
    else None. Call it after the account's rules were learned (``reliability_experiments.warm``).
    """
    if carries_end(lane, on_open=on_open, derive=derive):
        return (enabled(uid) if first_pass else None), None
    if steps_aside(lane, background=background, on_open=on_open, derive=derive, internal_end=internal_end):
        return None, (Watch(uid) if enabled(uid) else None)
    return None, None


def mark_key(uid: str) -> str:
    return sync_stage.redis_key(f'v3_end_waiting:{uid}')


def yields_key(uid: str) -> str:
    return sync_stage.redis_key(f'v3_end_yields:{uid}')


def observe(outcome: str, seconds: float = 0.0) -> None:
    metrics.safe_metric(lambda: metrics.END_LOCK_WAIT_SECONDS.labels(outcome).observe(max(0.0, seconds)))


def announce(uid: str, waiter: str) -> bool:
    """Say an End is waiting for this account's lock. False on a Redis fault: the End then waits unannounced."""
    try:
        pipe = redis_db.r.pipeline()
        pipe.sadd(mark_key(uid), waiter)
        pipe.expire(mark_key(uid), MARK_SECONDS)
        pipe.execute()
        return True
    except Exception as error:
        logger.warning('event=v3_end_lock_priority side=end outcome=mark_error exception_type=%s', type(error).__name__)
        return False


def withdraw(uid: str, waiter: str) -> None:
    """Remove this waiter only. Redis deletes the set when the last waiter leaves."""
    try:
        redis_db.r.srem(mark_key(uid), waiter)
    except Exception as error:
        logger.warning('event=v3_end_lock_priority side=end outcome=mark_error exception_type=%s', type(error).__name__)


class Watch:
    """One background pass's look-out for a waiting End. Blocking; call it off the event loop.

    After a Redis fault, or once the account's allowance of yields is spent, the pass stops looking.
    """

    def __init__(self, uid: str):
        self.uid = uid
        self.done = False

    def end_waiting(self) -> bool:
        if self.done:
            return False
        try:
            if not redis_db.r.exists(mark_key(self.uid)):
                return False
            pipe = redis_db.r.pipeline()
            # The first yield of a window starts it; the count keeps that expiry.
            pipe.set(yields_key(self.uid), 0, ex=YIELD_WINDOW_SECONDS, nx=True)
            pipe.incr(yields_key(self.uid))
            yields = int(pipe.execute()[-1])
        except Exception as error:
            self.done = True
            metrics.safe_metric(lambda: metrics.END_LOCK_YIELDS.labels('redis_error').inc())
            logger.warning(
                'event=v3_end_lock_priority side=background outcome=redis_error exception_type=%s',
                type(error).__name__,
            )
            return False
        if yields > YIELDS_PER_WINDOW:
            self.done = True
            metrics.safe_metric(lambda: metrics.END_LOCK_YIELDS.labels('capped').inc())
            return False
        return True


async def before_model_call(watch: Watch | None) -> None:
    """The one place a background pass can step aside: nothing of the next stretch is paid for yet."""
    if watch is not None and await run_blocking(db_executor, watch.end_waiting):
        metrics.safe_metric(lambda: metrics.END_LOCK_YIELDS.labels('yielded').inc())
        raise Conflict(YIELD_REASON)


def claim_ended(token):
    """``leases.acquire``: the lock token, or None while another pass holds the lock."""
    return GOT if token is not None else None


def observed_claim_ended(answer):
    """``leases.acquire_observed``: the lock, a refusal its gate made (the owner is backing off), or held."""
    token, _, refusal = answer
    return GOT if token is not None else STOPPED if refusal is not None else None


async def first_claim(uid, ends_first, attempt, *, ended):
    """Claim the lock for a pass; for the first pass of an End's delivery, account for the claim and wait
    when it found the lock held and the account is admitted.

    ``attempt()`` makes one claim. ``ended(answer)`` names how an answer ends a wait (``GOT``, ``STOPPED``)
    or returns None while the lock is held. ``ends_first`` is ``roles``' answer: None for every other pass,
    which gets its one claim and nothing else. Returns the answer the pass goes on with.
    """
    first = await attempt()
    if ends_first is None:
        return first
    how = ended(first)
    if how is not None:
        if how == GOT:
            observe(FREE)
        return first
    if not ends_first:
        observe(BUSY)
        return first
    return await wait_for_lock(uid, attempt, first, ended=ended)


def _withdraw_unawaited(uid: str, waiter: str) -> None:
    """Remove the key without waiting for it. The wait may just have taken the lock: nothing may suspend or
    fail between that claim and the pass's own release guard, or the lock would be left held for its life.
    A removal that never runs costs the key's two seconds."""
    try:
        submit_with_context(db_executor, withdraw, uid, waiter)
    except Exception as error:
        logger.warning('event=v3_end_lock_priority side=end outcome=mark_error exception_type=%s', type(error).__name__)


async def _pause(seconds: float) -> None:
    await asyncio.sleep(seconds)


def _now() -> float:
    return time.monotonic()


async def wait_for_lock(uid, attempt, held, *, ended):
    """Keep claiming the lock for an End that found it held. Returns the last claim's answer.

    ``held`` is the answer of the claim that found the lock held, returned as is when the wait runs out, so
    the caller answers busy exactly as it would have. At most ``WAIT_SECONDS / STEP_SECONDS`` claims. The
    delivery's pass budget is checked before every step. An in-flight Firestore claim can finish after the
    retry budget; its owner must accept a successful claim and release it through the normal guard.
    """
    began = _now()
    waiter = uuid4().hex
    outcome = STOPPED
    try:
        for _ in range(int(WAIT_SECONDS / STEP_SECONDS)):
            if _now() - began >= WAIT_SECONDS:
                break
            await run_blocking(db_executor, announce, uid, waiter)
            remaining = WAIT_SECONDS - (_now() - began)
            if remaining <= 0:
                outcome = GAVE_UP
                return held
            pass_budget.checkpoint()
            await _pause(min(STEP_SECONDS, remaining))
            if remaining < STEP_SECONDS or _now() - began > WAIT_SECONDS:
                break
            answer = await attempt()
            how = ended(answer)
            if how is not None:
                outcome = how
                return answer
        outcome = GAVE_UP
        return held
    finally:
        # A Redis error may follow a successful write. Remove only this waiter in both cases.
        _withdraw_unawaited(uid, waiter)
        observe(outcome, _now() - began)
