"""Count what falls into a time its owner deleted, apart from the request it came with.

The count reads on its own small pool. A full queue or a failed read loses the count, never time or an answer.
"""

from collections.abc import Callable, Sequence
from datetime import datetime
import logging
import time
from typing import Any

from config import deleted_time
from config.deleted_time import DeletedSpan, Mode, Verdict
from database.deleted_time import read_spans
from utils.executors import deleted_time_count_executor
from utils.observability.deleted_time import Site, observe

logger = logging.getLogger(__name__)

Judge = Callable[[Sequence[DeletedSpan], float], Sequence[Verdict]]


def later(uid: str, judge: Judge, *, site: Site, client: Any = None) -> None:
    """Judge on the counting pool. Never raises, never waits."""
    mode = deleted_time.mode()
    if mode is Mode.OFF:
        return
    try:
        deleted_time_count_executor.submit(_count, uid, judge, site, mode, client)
    except Exception as error:
        logger.debug('event=deleted_time_count_dropped exception_type=%s', type(error).__name__)


def _count(uid: str, judge: Judge, site: Site, mode: Mode, client: Any) -> None:
    try:
        spans = read_spans(uid, firestore_client=client)
        for verdict in judge(spans, time.time()) if spans else ():
            observe(site, mode, verdict)
    except Exception as error:
        observe(site, mode, None)
        logger.warning('event=deleted_time_count_failed site=%s exception_type=%s', site.value, type(error).__name__)


def count(uid: str, started_at: Any, finished_at: Any, *, site: Site, trusted: bool = True, client: Any = None) -> None:
    """The same for one conversation or import."""
    start, end = (v.timestamp() if isinstance(v, datetime) and v.tzinfo else None for v in (started_at, finished_at))
    seconds = max(1.0, end - start) if start is not None and end is not None else 1.0
    later(
        uid,
        lambda spans, now: [deleted_time.judge(spans, start, seconds, trusted=trusted, now=now)],
        site=site,
        client=client,
    )
