"""How long a committed batch result waits before its text is in the recording row, and who found it.

A GPU worker commits a result to its owner's log but cannot write it into the conversation. The serving backend
does, once something tells it or its periodic scan notices. Two samples per unit part whose speech this process has
just written, in the same place and for the same units as ``capture_latency``:

- ``omi_batch_pipeline_commit_to_text_seconds``: the result row's ``committed_at`` to the write. This is the wait
  for discovery plus the write itself.
- ``omi_batch_pipeline_ready_to_text_seconds``: the job row's ``ready_at`` (transcript ready) to the write. It adds
  the wait for the ordered commit, including the head wait behind an older unready unit.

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


def observe(entry: dict | None, job: dict | None, uid: str | None, now: float) -> None:
    try:
        path = _origin.get()
        cohort = 'on' if wake_enabled(uid) else 'off'
        committed = _seconds(now, (entry or {}).get('committed_at'))
        if committed is not None:
            COMMIT_TO_TEXT.labels(path, cohort).observe(committed)
        ready = _seconds(now, (job or {}).get('ready_at'))
        if ready is not None:
            READY_TO_TEXT.labels(path, cohort).observe(ready)
    except Exception as error:
        logger.warning('event=commit_to_text outcome=error exception_type=%s', type(error).__name__)
