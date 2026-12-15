"""Count of detail reads that enrich a deferred row, for the Go detail port (SCA-9191 class D).

apid refuses these reads, so they must be counted before any user request reaches Go. The
line is WARNING because the BigQuery stderr sink keeps WARNING and above in full, and it carries
no identifiers. Per process and per ``explicit_open`` it is written at most once a second; its
``reads`` is the number of reads it stands for, so summing ``reads`` gives the exact count. A row
normally logs once (enrichment clears ``deferred``); one whose reacquire keeps failing logs on
every open.
"""

import logging
import time
from threading import Lock

logger = logging.getLogger(__name__)

_LOCK = Lock()
_LOGS = {False: [0.0, 0], True: [0.0, 0]}


def note(explicit_open: bool, *, now: float | None = None) -> None:
    now = time.monotonic() if now is None else now
    with _LOCK:
        state = _LOGS[explicit_open]
        state[1] += 1
        if state[0] and now - state[0] < 1.0:
            return
        reads, state[0], state[1] = state[1], now, 0
    logger.warning('event=detail_enrichment_owed explicit_open=%d reads=%d', int(explicit_open), reads)
