"""Count, never stop, text and finished pieces that fall into a time their owner deleted."""

from datetime import datetime
import logging
import time
from typing import Any

from config import deleted_time
from database.deleted_time import read_spans
from utils.observability.deleted_time import Site, observe

logger = logging.getLogger(__name__)


def count(uid: str, started_at: Any, finished_at: Any, *, site: Site, trusted: bool = True, client: Any = None) -> None:
    """Never raises and never changes what the caller does."""
    mode = deleted_time.mode()
    if mode is deleted_time.Mode.OFF:
        return
    try:
        spans = read_spans(uid, firestore_client=client)
        if not spans:
            return
        start, end = (
            v.timestamp() if isinstance(v, datetime) and v.tzinfo else None for v in (started_at, finished_at)
        )
        seconds = max(1.0, end - start) if start is not None and end is not None else 1.0
        observe(site, mode, deleted_time.judge(spans, start, seconds, trusted=trusted, now=time.time()))
    except Exception as error:
        observe(site, mode, None)
        logger.warning('event=deleted_time_count_failed site=%s exception_type=%s', site.value, type(error).__name__)
