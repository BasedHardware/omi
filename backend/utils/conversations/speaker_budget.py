"""How long speaker resolution may run, and which processing path asked for it.

``CONVERSATION_SPEAKER_RESOLUTION_BUDGET_SECONDS`` is a ceiling. Time above the 45 s
default is granted only while the caller's own budget (an active v3 pass, or a request
deadline) still keeps ``NOTES_RESERVE_SECONDS`` for the notes that follow, and never on
a user's End: a person is waiting for that summary. No path gets less than before.
"""

import logging
import math
import os
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator, Optional

from config.owner_recognition_diagnostics import RESOLVER_PATHS
from utils.conversations.v3 import pass_budget
from utils.other.request_deadline import request_deadline_absolute

logger = logging.getLogger(__name__)

DEFAULT_SECONDS = 45.0
NOTES_RESERVE_SECONDS = 45.0

_PATH: ContextVar[str] = ContextVar('speaker_resolution_path', default='other')
_warned = False


@contextmanager
def path(name: str) -> Iterator[None]:
    token = _PATH.set(name if name in RESOLVER_PATHS else 'other')
    try:
        yield
    finally:
        _PATH.reset(token)


def current_path() -> str:
    return _PATH.get()


def configured_seconds() -> float:
    """An empty or unparsable value falls back to the default instead of failing every run."""
    global _warned
    raw = os.getenv('CONVERSATION_SPEAKER_RESOLUTION_BUDGET_SECONDS')
    if raw is None:
        return DEFAULT_SECONDS
    try:
        value = float(raw)
    except ValueError:
        value = math.nan
    if math.isfinite(value) and value >= 0:
        return value
    if not _warned:
        _warned = True
        logger.warning('event=speaker_resolution_budget outcome=invalid_config fallback_seconds=%s', DEFAULT_SECONDS)
    return DEFAULT_SECONDS


def limit_seconds(now: float, budget_seconds: Optional[float] = None) -> float:
    configured = configured_seconds()
    limit = min(configured, DEFAULT_SECONDS)
    if configured > DEFAULT_SECONDS and current_path() != 'end':
        outer = [deadline for deadline in (pass_budget.deadline(), request_deadline_absolute()) if deadline is not None]
        room = min(outer) - NOTES_RESERVE_SECONDS - now if outer else configured
        limit = max(limit, min(configured, room))
    return limit if budget_seconds is None else min(limit, budget_seconds)
