"""How long a committed batch result waits before its text is in the recording row, and who found it.

A GPU worker commits a result to its owner's log but cannot write it into the conversation. The serving backend
does, once something tells it or its periodic scan notices. Two samples per unit part whose speech this process has
just written, in the same place and for the same units as ``capture_latency``:

- ``omi_batch_pipeline_commit_to_text_seconds``: the result row's ``committed_at`` to the write. This is the wait
  for discovery plus the write itself.
- ``omi_batch_pipeline_ready_to_text_seconds``: the job row's ``ready_at`` (transcript ready) to the write. It adds
  the wait for the ordered commit, including the head wait behind an older unready unit. A vendor-route row
  settled while the ``ready_at`` stamp was off has none; its settle instant on the provider intent is its ready
  time, as the ordered merge reads it (``merge._ready_since``).

``path`` names what started the walk that wrote the row:

- ``wake``: a commit wake (``utils.batch_pipeline.commit_wake``).
- ``provider``: a vendor-route unit settled on this service.
- ``drain``: the in-process owner drain, which continues an owner a scan discovered, a serving-side commit handed
  over, or a targeted walk left unfinished.
- ``sweep``: the periodic projection scan wrote the row itself.
- ``other``: recovery wakes, explicit reconcile requests, repair.

``cohort`` is ``on`` when the ``commit_wake`` rule admits the owner, else ``off``. The share of ``wake`` in
``cohort="on"`` is the share of that cohort's results the wake carried; what is left under ``sweep`` and ``drain``
is what the scan still had to find.

The cohort is the rule's answer when the text is written, not when the result was committed: nothing on the
result row records whether its commit sent a wake. While the rule is unchanged the two agree, since admission is
a fixed function of the rule and the owner. After the rule is edited they can differ for results committed before
the edit and written after it, and for the 15 to 60 s in which the worker and the serving backend can hold
different copies of the rule. A newly admitted owner's earlier results then count as ``cohort="on"`` on ``sweep`` or
``drain`` although no wake was ever sent for them, so compare the cohorts over a window that starts after the
edit has settled.

Silence, replays, holds and quarantines are not observed. Observation never fails the write it follows.
"""

from __future__ import annotations

import logging
import math
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator

from prometheus_client import Histogram

from utils.batch_pipeline.commit_wake_sender import enabled as wake_enabled

logger = logging.getLogger(__name__)

PATHS = ('wake', 'provider', 'drain', 'sweep', 'other')
COHORTS = ('on', 'off')
# A woken write lands within a second or two; a scanned one within a serving tick; a backlog within minutes.
BUCKETS = (0.5, 1, 2, 5, 10, 20, 30, 60, 120, 300, 600)
COMMIT_TO_TEXT = Histogram(
    'omi_batch_pipeline_commit_to_text_seconds',
    'Ordered commit of a batch result to its speech written into the recording row, by what started the walk and '
    'by commit_wake cohort',
    ['path', 'cohort'],
    buckets=BUCKETS,
)
READY_TO_TEXT = Histogram(
    'omi_batch_pipeline_ready_to_text_seconds',
    'Transcript ready to its speech written into the recording row, by what started the walk and by commit_wake '
    'cohort',
    ['path', 'cohort'],
    buckets=BUCKETS,
)
for _path in PATHS:
    for _cohort in COHORTS:
        COMMIT_TO_TEXT.labels(_path, _cohort)
        READY_TO_TEXT.labels(_path, _cohort)

_origin: ContextVar[str] = ContextVar('batch_projection_walk_origin', default='other')


@contextmanager
def walk_origin(path: str) -> Iterator[None]:
    """Name what started the walk for every write made inside the block (same thread, nested calls)."""
    token = _origin.set(path if path in PATHS else 'other')
    try:
        yield
    finally:
        _origin.reset(token)


def current_origin() -> str:
    return _origin.get()


def _seconds(now: float, since) -> float | None:
    if isinstance(since, bool) or not isinstance(since, (int, float)) or not math.isfinite(since):
        return None
    seconds = float(now) - float(since)
    # Clocks of two services differ by milliseconds; a small negative wait is still a written unit.
    return max(0.0, seconds) if math.isfinite(seconds) else None


def _ready_since(job: dict):
    """When the transcript became ready: ``ready_at``, else a vendor-route row's settle instant."""
    ready = job.get('ready_at')
    route = job.get('stt_route')
    if ready is None and isinstance(route, dict) and route.get('stt_route') == 'provider':
        # Settled with the stamp switched off (provider merge membership); the stamp's own switch is not
        # consulted here, because the row was ready at its settle either way.
        intent = job.get('provider_intent')
        ready = intent.get('settled_at') if isinstance(intent, dict) else None
    return ready


def observe(entry: dict | None, job: dict | None, uid: str | None, now: float) -> None:
    try:
        path = _origin.get()
        # The rule as it stands at this write, not at the commit (module docstring).
        cohort = 'on' if wake_enabled(uid) else 'off'
        committed = _seconds(now, (entry or {}).get('committed_at'))
        if committed is not None:
            COMMIT_TO_TEXT.labels(path, cohort).observe(committed)
        ready = _seconds(now, _ready_since(job or {}))
        if ready is not None:
            READY_TO_TEXT.labels(path, cohort).observe(ready)
    except Exception as error:
        logger.warning('event=commit_to_text outcome=error exception_type=%s', type(error).__name__)
