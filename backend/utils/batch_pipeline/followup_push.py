"""Two pushes of the batch follow-up step (rule ``batch_followup_push``, per account).

A unit whose audio another unit of the same owner already carries (a duplicate) is written as an
alias of that source row, and only once the source row's receipt is ``ready``. A walk that reaches
the duplicate earlier stops there (``alias_wait``): the duplicate and every unit behind it then wait
for a sweep pass to walk the owner again, about a minute, although the source row usually becomes
ready within seconds. And when the process that owed the source row's follow-up has died, they wait
for whichever scan finds that row.

1. Source follow-up. A walk that stops that way names the source row (``source_reuse.note_wait``,
   on its worker thread). Where the walk returns to the event loop, ``flush`` asks for the follow-up
   of each named row as a targeted attempt of this process: the same slots, segment claim and
   receipt fences as any attempt.
2. Owner walk. When an attempt for such an awaited row leaves it ready (``attempt_ended``), this
   process asks its owner drain for one walk of that owner (``Projector.request_drain``), which
   writes the duplicate and what is behind it. An attempt that finds the row claimed by another
   process (that process is finishing it) asks for the walk ``CLAIM_BUSY_WALK_DELAY_SECONDS`` later
   instead. A duplicate that also needs the source upload closed is named again by that walk; the
   next attempt of this process that closes an upload of the owner then asks for one more walk.

Bounds. Per source row: one request per ``SOURCE_GAP_SECONDS`` and ``SOURCE_REQUESTS_PER_WINDOW`` per
``SOURCE_WINDOW_SECONDS``; one walk per request, plus at most ``CLOSE_WALKS_PER_ROW`` after closed
uploads. Per owner: the drain coalesces requests itself. So a walk and a follow-up cannot keep
calling each other: the walk the push asks for can name the row again, but that second note falls
inside the gap and asks for nothing. Everything is a hint held in memory (``AWAITED_ROWS`` rows): a
lost one leaves the duplicate to the sweep, exactly as before.

Counted for every account, whatever the rule says (``omi_batch_pipeline_followup_push_total``): for
an owner the rule does not admit the request is counted ``rule_off`` and not made, so the off arm
shows what the on arm would have asked for.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass, field

from prometheus_client import Counter

from config import reliability_experiments
from config.batch_pipeline import owner_drain_enabled
from utils.batch_pipeline import source_reuse

logger = logging.getLogger(__name__)

SOURCE = 'source_followup'
WALK = 'owner_walk'
# Seconds between two follow-up requests for one source row, and how many fit in one window.
SOURCE_GAP_SECONDS = 30.0
SOURCE_REQUESTS_PER_WINDOW = 3
SOURCE_WINDOW_SECONDS = 600.0
# Walks one awaited row may ask for after uploads of its owner closed.
CLOSE_WALKS_PER_ROW = 3
# The row is claimed by another process: that attempt is about to finish it.
CLAIM_BUSY_WALK_DELAY_SECONDS = 3.0
# Source rows remembered by one process. Oldest leave first.
AWAITED_ROWS = 4096
# The rule read for a row's owner. A flag store slower than this reads as off.
ADMIT_TIMEOUT_SECONDS = 2.0

PUSH_OUTCOMES = frozenset({'requested', 'delayed', 'coalesced', 'capped', 'rule_off', 'unavailable', 'error'})
PUSHES = Counter(
    'omi_batch_pipeline_followup_push_total',
    'Pushes of the batch follow-up step (rule batch_followup_push): the follow-up of a source row a '
    'duplicate waits on, and the owner walk once that row is ready, by what happened',
    ['push', 'outcome'],
)
for _push in (SOURCE, WALK):
    for _outcome in sorted(PUSH_OUTCOMES):
        PUSHES.labels(_push, _outcome)

_monotonic = time.monotonic


def count(push: str, outcome: str) -> None:
    try:
        PUSHES.labels(push, outcome if outcome in PUSH_OUTCOMES else 'error').inc()
    except Exception:
        pass


@dataclass
class Awaited:
    """One source row a duplicate waits on, as this process knows it."""

    owner: str
    noted_at: float
    requests: list[float] = field(default_factory=list)
    # The rule admitted the owner when the follow-up was last asked for.
    admitted: bool = False
    # A walk is owed once the row is ready, and one more once an upload of the owner closes.
    walk_owed: bool = False
    close_owed: bool = False
    close_walks: int = 0


# Event-loop only. source row -> what this process knows about the wait on it.
_awaited: OrderedDict[str, Awaited] = OrderedDict()


def reset() -> None:
    """Forget every hint (tests, and a process that is shutting down)."""
    _awaited.clear()
    source_reuse.take_waits()


def enabled(owner_id: str) -> bool:
    """Rule batch_followup_push as last learned for the owner; never reads the store on the event loop."""
    return reliability_experiments.enabled(reliability_experiments.BATCH_FOLLOWUP_PUSH_FLAG_KEY, owner_id)


async def admitted(owner_id: str) -> bool:
    """Rule batch_followup_push admits the owner. Learned off the loop first, so a first check is not a miss."""
    key = reliability_experiments.BATCH_FOLLOWUP_PUSH_FLAG_KEY
    try:
        async with asyncio.timeout(ADMIT_TIMEOUT_SECONDS):
            await reliability_experiments.warm(owner_id, key)
    except Exception:
        return False  # A switch never fails the path it guards; a slow one reads as off.
    return enabled(owner_id)


def _remember(row: str, owner: str, now: float) -> Awaited:
    state = _awaited.get(row)
    if state is None or state.owner != owner or now - state.noted_at >= SOURCE_WINDOW_SECONDS:
        state = Awaited(owner, now)
    _awaited[row] = state
    _awaited.move_to_end(row)
    while len(_awaited) > AWAITED_ROWS:
        _awaited.popitem(last=False)
    return state


async def flush(projector) -> None:
    """Event loop, where a walk has just returned: ask for the follow-up of the source rows it named.

    Never raises: a push is a hint, and the walk that led here has already ended as it always did."""
    if projector is None or not source_reuse.has_waits():
        return
    try:
        await _flush(projector)
    except Exception as error:
        count(SOURCE, 'error')
        logger.warning(
            'event=batch_followup_push push=source_followup outcome=error exception_type=%s', type(error).__name__
        )


async def _flush(projector) -> None:
    rows: list[str] = []
    # One admission check per owner per flush, however many of its rows the walk named: the check
    # may wait on the flag store (``ADMIT_TIMEOUT_SECONDS``), and that wait must not multiply by rows.
    decided: dict[str, bool] = {}
    for row, owner in source_reuse.take_waits().items():
        now = _monotonic()
        state = _remember(row, owner, now)
        state.requests = [at for at in state.requests if now - at < SOURCE_WINDOW_SECONDS]
        if state.requests and now - state.requests[-1] < SOURCE_GAP_SECONDS:
            # Named again within the gap: by the walk this push asked for, or by a sweep. If the row
            # was ready by then, the duplicate waits for the source upload to close.
            if not state.walk_owed:
                state.close_owed = True
            count(SOURCE, 'coalesced')
            continue
        if len(state.requests) >= SOURCE_REQUESTS_PER_WINDOW:
            count(SOURCE, 'capped')
            continue
        state.requests.append(now)
        state.walk_owed, state.close_owed = True, False
        if owner not in decided:
            decided[owner] = await admitted(owner)
        state.admitted = decided[owner]
        if not state.admitted:
            count(SOURCE, 'rule_off')
            continue
        hints = getattr(projector, 'followup_owners', None)
        if hints is not None:
            hints.note(owner, [row])  # So a failed attempt can be retried in process (rule commit_wake).
        rows.append(row)
        count(SOURCE, 'requested')
    if rows:
        await projector.start_followups(rows, discover=False)


def _later(delay: float, call, *args) -> None:
    asyncio.get_running_loop().call_later(delay, call, *args)


def request_walk(projector, owner: str) -> bool:
    """Ask this process's owner drain for one walk of ``owner``. Event-loop only."""
    try:
        if projector is None or not owner_drain_enabled():
            count(WALK, 'unavailable')
            return False
        if not enabled(owner):
            count(WALK, 'rule_off')
            return False
        projector.request_drain(owner, reason='targeted_wake')
        projector.start_drains()
        count(WALK, 'requested')
        return True
    except Exception as error:
        count(WALK, 'error')
        logger.warning(
            'event=batch_followup_push push=owner_walk outcome=error exception_type=%s', type(error).__name__
        )
        return False


def attempt_ended(projector, row: str, outcome: str, *, ready: bool, owner: str | None) -> None:
    """A follow-up attempt of this process ended. Event-loop only; never raises.

    ``ready``: the attempt got past the row's own receipts, so the row is ready now."""
    try:
        now = _monotonic()
        state = _awaited.get(row)
        if state is not None and now - state.noted_at >= SOURCE_WINDOW_SECONDS:
            _awaited.pop(row, None)
            state = None
        if state is not None and state.walk_owed:
            if ready:
                state.walk_owed = False
                if state.admitted:
                    request_walk(projector, state.owner)
                else:
                    count(WALK, 'rule_off')
            elif outcome == 'claim_busy':
                state.walk_owed = False
                if state.admitted:
                    count(WALK, 'delayed')
                    _later(CLAIM_BUSY_WALK_DELAY_SECONDS, request_walk, projector, state.owner)
                else:
                    count(WALK, 'rule_off')
        if outcome == 'completed' and owner:
            waiting = [
                other
                for other in _awaited.values()
                if other.owner == owner and other.close_owed and now - other.noted_at < SOURCE_WINDOW_SECONDS
            ]
            if waiting:
                asked = False
                for other in waiting:
                    other.close_owed = False
                    if other.admitted and other.close_walks < CLOSE_WALKS_PER_ROW:
                        other.close_walks += 1
                        asked = True
                if asked:
                    request_walk(projector, owner)
                else:
                    count(WALK, 'rule_off' if not any(other.admitted for other in waiting) else 'capped')
    except Exception as error:
        count(WALK, 'error')
        logger.warning(
            'event=batch_followup_push push=owner_walk outcome=error exception_type=%s', type(error).__name__
        )
