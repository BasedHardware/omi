"""Whether an owner used MCP, Chat or the daily recap in the last 14 days.

``note`` is safe on any request path: it touches a bounded in-process set and
at most once per (uid, feature) per UTC day per process submits one pipelined
Redis write to ``postprocess_executor``. It never blocks or raises.

``recently_active`` is a sync read (one MGET) for background workers. It fails
open: a Redis error, a malformed value, or a marker history shorter than the
window admits the owner, so an outage or a fresh rollout never withholds work
from an active owner.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Iterable, Optional

from config.on_demand_gates import ACTIVITY_WINDOW_SECONDS, FEATURES
from database import feature_activity as activity_db
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

_LOCAL_SEEN_MAX = 100_000
_seen: 'OrderedDict[tuple[str, str], None]' = OrderedDict()
_seen_day: Optional[str] = None
_seen_lock = threading.Lock()


def _first_today(uid: str, feature: str) -> bool:
    global _seen_day
    day = datetime.now(timezone.utc).strftime('%Y%m%d')
    with _seen_lock:
        if _seen_day != day:
            _seen.clear()
            _seen_day = day
        if (uid, feature) in _seen:
            return False
        _seen[(uid, feature)] = None
        while len(_seen) > _LOCAL_SEEN_MAX:
            _seen.popitem(last=False)
        return True


def _write(uid: str, feature: str) -> None:
    try:
        activity_db.mark(uid, feature, ACTIVITY_WINDOW_SECONDS)
    except Exception as error:  # noqa: BLE001 - a marker is best effort
        logger.warning('feature_activity mark failed feature=%s error=%s', feature, type(error).__name__)


def note(uid: Optional[str], feature: str) -> None:
    """Record that ``uid`` used ``feature`` now. Best effort, never raises."""
    if not uid or feature not in FEATURES or not _first_today(uid, feature):
        return
    try:
        # Imported at the call: hand-built test stubs of utils.executors load the routers that call note.
        from utils.executors import postprocess_executor, submit_with_context

        submit_with_context(postprocess_executor, _write, uid, feature)
    except Exception as error:  # noqa: BLE001 - a marker is best effort
        logger.warning('feature_activity schedule failed feature=%s error=%s', feature, type(error).__name__)


def recently_active(uid: str, features: Iterable[str], *, now: Optional[float] = None) -> bool:
    """True when any feature is marked, the marker history is younger than the window, or Redis fails."""
    try:
        since, marked = activity_db.read(uid, features)
    except Exception:
        record_fallback(
            component='other',
            from_mode='activity_gate',
            to_mode='admit',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return True
    if marked:
        return True
    current = time.time() if now is None else now
    return since is None or current - since < ACTIVITY_WINDOW_SECONDS
