"""Count of detail reads that enrich a deferred row, for the Go detail port (SCA-9191 class D).

apid refuses these reads, so they must be counted before any user request reaches Go. One
WARNING line per read (the BigQuery stderr sink keeps WARNING and above in full), with no
identifiers; counting the lines in a window is the window's count. A row normally logs once
(enrichment clears ``deferred``); one whose reacquire keeps failing logs on every open, beside
the ERROR line Python already writes for that open. A process writes at most ``LIMIT`` lines a
minute, so the count is exact at any rate below that and a floor above it, where class D is
plainly not zero.
"""

import logging
import time
from threading import Lock

logger = logging.getLogger(__name__)

LIMIT = 60
_LOCK = Lock()
_MINUTE = [0.0, 0]  # window start (monotonic seconds), lines written in it


def note(explicit_open: bool, *, now: float | None = None) -> None:
    now = time.monotonic() if now is None else now
    with _LOCK:
        if not _MINUTE[0] or now - _MINUTE[0] >= 60.0:
            _MINUTE[0], _MINUTE[1] = now, 0
        if _MINUTE[1] >= LIMIT:
            return
        _MINUTE[1] += 1
    logger.warning('event=detail_enrichment_owed explicit_open=%d', int(explicit_open))
