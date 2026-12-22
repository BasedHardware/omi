"""A just-recorded phone upload is served with the fresh class by default.

A phone upload without server capture proof lands in the ``backfill`` sync lane, and that lane is queued as
RECENT while its audio is at most seven days old (DEEP when older or of unknown age;
``config.batch_pipeline.priority_for``). At a peak the scheduler serves FRESH strictly first, so audio
recorded seconds ago waits behind hours of catch-up audio.

With fresh GPU priority on, such an upload whose audio is at most ``FRESH_CAPTURE_LAG_SECONDS``
old joins the fresh ring. Only the class the scheduler serves changes (the job row's ``priority``); the row
keeps the class it was admitted with in ``admitted_priority``, which is what spending, fair-use metering
and the enrichment queue binding read. The sync lane on the intake row is untouched. A fresh-capture promotion
survives a hold, deferral or retry while the fresh GPU priority switch is on
(``scheduler._append``).

The upload route measures that age from the start of the upload's oldest file, so one long file, or a file
that ended seconds ago sent together with older ones, is past the bar as a whole. Of such an upload only the
units whose own audio ended inside the bar join the fresh ring (``ended_inside_bar``); its older units are
served as admitted.

On rollback to the legacy experiment the promotion pauses while the fresh ring already holds a queue. That bounds what the experiment adds to the
ring; it reserves nothing for the units that are fresh without it, which share the ring with the promoted ones
and can wait behind them. The signal is the autoscaler's own count of admissible ready units
(``Store.ready_for_capacity``), read at most once per ``REFRESH_SECONDS`` per process. An unreadable count
answers "no promotion", which is the routing without the experiment.
"""

from __future__ import annotations

import logging
import math
import time
from threading import Lock
from typing import Any, Callable, TypeVar

from prometheus_client import Counter

from config import reliability_experiments
from config.batch_pipeline import FRESH_CAPTURE_LAG_SECONDS, Priority, fresh_gpu_priority_enabled
from config.batch_ready_count_cap import above

logger = logging.getLogger(__name__)
T = TypeVar('T')

EXPERIMENT = reliability_experiments.FRESH_CLASS_FOR_NEW_AUDIO_FLAG_KEY

# About 30 s of work for the fleet at the lease rate of the 2026-11-30 weekday peak, and four to five
# times what the fresh ring holds in transit once every new upload is in it.
MAX_READY_UNITS = 600
REFRESH_SECONDS = 30.0

OUTCOMES = ('promoted', 'paused', 'unavailable')
PROMOTIONS = Counter(
    'omi_batch_pipeline_fresh_class_promotions_total',
    'Uploads of an admitted account that qualified for the fresh class: promoted, paused because the fresh '
    'ring holds a queue, or left as they were because the queue count was unavailable',
    ['outcome'],
)
for _outcome in OUTCOMES:
    PROMOTIONS.labels(_outcome)


class Gate:
    """Whether the fresh ring is free of a queue, from one count per ``REFRESH_SECONDS``.

    Closes at ``limit`` waiting units and opens again under half of it. ``None`` means unknown: no count
    has landed yet, the last one failed, or one is in flight and the last answer is two windows old. A failed
    count does not forget that the gate was closed. A caller that arrives while another thread is counting
    gets the previous answer instead of a second query.
    """

    def __init__(self, limit: int = MAX_READY_UNITS) -> None:
        self.limit = limit
        self._lock = Lock()
        self._open: bool | None = None
        self._paused = False  # the last readable count closed the gate
        self._checked_at = float('-inf')
        self._counting = False

    def open(self, store: Any, now: float) -> bool | None:
        with self._lock:
            age = now - self._checked_at
            if self._counting:
                # A count still in flight when the last answer is two windows old is an unreadable count.
                return self._open if age < 2 * REFRESH_SECONDS else None
            if -REFRESH_SECONDS < age < REFRESH_SECONDS:
                return self._open
            self._counting = True
            paused = self._paused
        answer: bool | None = None
        try:
            # Capped strictly above ``limit`` (SCA-6363): both comparisons stay exact, and a capped answer
            # (the true count is at least the cap) keeps the gate closed exactly as the full count would.
            waiting = int(store.ready_for_capacity(int(Priority.FRESH), now, cap=count_cap(self.limit)))
            answer = waiting < (self.limit / 2 if paused else self.limit)
            if answer is paused:
                logger.info('event=batch_fresh_class open=%s waiting=%d', answer, waiting)
        except Exception as error:
            # SDK errors can carry paths; keep the line content-free.
            logger.warning('event=batch_fresh_class outcome=count_unavailable exception_type=%s', type(error).__name__)
        finally:
            with self._lock:
                self._open, self._checked_at, self._counting = answer, now, False
                if answer is not None:
                    self._paused = not answer
        return answer


def count_cap(limit: float) -> int:
    """The ready-count cap for a gate closing at ``limit`` and reopening under ``limit / 2``."""
    return above(limit)


_gate = Gate()


def qualifies(lane: str, recording_age_seconds: float | None, admitted: int) -> bool:
    """A backfill-lane upload admitted as RECENT whose audio is inside the fresh bar; unknown ages never qualify."""
    age = recording_age_seconds
    return (
        lane == 'backfill'
        and int(admitted) == int(Priority.RECENT)
        and isinstance(age, (int, float))
        and not isinstance(age, bool)
        and math.isfinite(age)
        and 0 <= age <= FRESH_CAPTURE_LAG_SECONDS
    )


def past_the_bar(lane: str, recording_age_seconds: float | None, admitted: int) -> bool:
    """A backfill-lane upload admitted as RECENT whose oldest audio began before the fresh bar."""
    age = recording_age_seconds
    return (
        lane == 'backfill'
        and int(admitted) == int(Priority.RECENT)
        and isinstance(age, (int, float))
        and not isinstance(age, bool)
        and math.isfinite(age)
        and age > FRESH_CAPTURE_LAG_SECONDS
    )


def ended_inside_bar(item: Any, now: Any) -> bool:
    """The unit's own audio ended at most the fresh bar before ``now``, by a capture clock that is not
    flagged untrusted. An end after ``now`` is a clock that proves no age."""
    try:
        lag = now - item.capture_at - item.duration_seconds
        trusted = getattr(item, 'capture_time_trust', None) != 'untrusted'
        return bool(trusted and math.isfinite(lag) and 0 <= lag <= FRESH_CAPTURE_LAG_SECONDS)
    except (AttributeError, TypeError):
        return False


def _decide(store: Any, uid: str, now: float | None, gate: Gate | None) -> Priority | None:
    # Queue pressure must never demote on-time speech. Keep the legacy
    # experiment and its 600-unit gate for rollback only.
    if fresh_gpu_priority_enabled():
        PROMOTIONS.labels('promoted').inc()
        return Priority.FRESH
    if not reliability_experiments.enabled(EXPERIMENT, uid):
        return None
    answer = (gate or _gate).open(store, time.time() if now is None else now)
    PROMOTIONS.labels('promoted' if answer else 'unavailable' if answer is None else 'paused').inc()
    return Priority.FRESH if answer else None


def service_priority(
    store: Any,
    uid: str,
    *,
    lane: str,
    recording_age_seconds: float | None,
    admitted: int,
    now: float | None = None,
    gate: Gate | None = None,
) -> Priority | None:
    """The class to serve this upload's new GPU units with, or None to serve them as admitted.

    Blocking (a flag store evaluation and, at most once per ``REFRESH_SECONDS``, one count aggregation):
    call it off the event loop. Never raises.
    """
    try:
        if not qualifies(lane, recording_age_seconds, admitted):
            return None
        return _decide(store, uid, now, gate)
    except Exception as error:
        logger.warning('event=batch_fresh_class outcome=error exception_type=%s', type(error).__name__)
        return None


def fresh_unit_priority(
    store: Any,
    uid: str,
    items: Any,
    accepted_at: Any,
    *,
    lane: str,
    recording_age_seconds: float | None,
    admitted: int,
    now: float | None = None,
    gate: Gate | None = None,
) -> Priority | None:
    """The class to serve the units of an upload past the bar that themselves ended inside it, or None.

    ``accepted_at`` is the clock admission enqueues the units with. An upload without such a unit reads
    nothing. Blocking as ``service_priority``; never raises.
    """
    try:
        if not past_the_bar(lane, recording_age_seconds, admitted):
            return None
        if not any(ended_inside_bar(item, accepted_at) for item in items):
            return None
        return _decide(store, uid, now, gate)
    except Exception as error:
        logger.warning('event=batch_fresh_class outcome=error exception_type=%s', type(error).__name__)
        return None


def admit_served(
    admit: Callable[..., T], store: Any, items: Any, binding: Any, *args: Any, served: tuple[Any, ...], **kwargs: Any
) -> T:
    """Run ``admit`` for one upload request with the class its new GPU units are served in.

    Batch intake calls this on the worker thread that already runs the admission transaction, so the
    decision adds no hop to the request and nothing to the upload route's own code path. ``served`` is
    ``(lane, recording_age_seconds, admitted, *rework)``: any truthy ``rework`` value leaves out work
    that is not a phone's own upload of new audio (a vendor-route upload, which has no GPU queue to be
    served in, an automatic release, a repair re-drive, and an upload that was held to be combined, whose
    recorded age is from before the hold). An upload past the bar hands ``admit`` the class of its units
    that ended inside it as ``fresh_unit_priority``; ``args`` begins with the clock ``admit`` enqueues with.
    """
    lane, age, admitted, *rework = served
    service = units = None
    if not any(rework):
        decision = {'lane': lane, 'recording_age_seconds': age, 'admitted': admitted}
        service = service_priority(store, binding.owner_id, **decision)
        if service is None:
            units = fresh_unit_priority(store, binding.owner_id, items, args[0] if args else None, **decision)
    if units is not None:
        kwargs = {**kwargs, 'fresh_unit_priority': units}
    return admit(store, items, binding, *args, service_priority=service, **kwargs)
