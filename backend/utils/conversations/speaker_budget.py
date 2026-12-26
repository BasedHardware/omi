"""How long speaker resolution may run, and which processing path asked for it.

``CONVERSATION_SPEAKER_RESOLUTION_BUDGET_SECONDS`` is a ceiling. Time above the 45 s
default goes only to ``EXTRA_TIME_PATHS`` (v3 backfill of historical rows, which sends no
push), and only while the caller's own budget (an active v3 pass, or a request deadline) still
keeps ``NOTES_RESERVE_SECONDS`` for the notes that follow. An End, a v3 summary, a finalization
job, the processing backlog, the summary auto-retry and any untagged path keep 45 s. No path
gets less than before.
"""

import logging
import math
import os
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator, Optional

from config.owner_recognition_diagnostics import RESOLVER_PATHS
from utils.conversations.v3 import pass_budget
from utils.observability.fallback import record_fallback
from utils.other.request_deadline import request_deadline_absolute

logger = logging.getLogger(__name__)

DEFAULT_SECONDS = 45.0
# A value above this is a typo: it would outlive the 1,500 s finalization lease with notes.
MAX_SECONDS = 300.0
# The v3 notes call's own timeout (models.SUMMARY_REQUEST_TIMEOUT_SECONDS): a notes call that
# fits today is never cut by the extra resolver time.
NOTES_RESERVE_SECONDS = 90.0
# Someone may be waiting on a v3 summary, a finalization job (the first summary of a silence-ended conversation), the
# processing backlog (the first summary of a held conversation its owner chose to process) and the auto-retry (whose
# request deadline also covers people, persist and apps after the notes).
# The background labels-only rerun (``speaker_label_rerun``) runs after the summary, nobody waits on it, and it has no
# notes to keep.
LABELS_PATH = 'labels'
EXTRA_TIME_PATHS = frozenset(('backfill', LABELS_PATH))

_PATH: ContextVar[str] = ContextVar('speaker_resolution_path', default='other')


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
    """An empty, unparsable or out-of-range value falls back to the default instead of failing every run."""
    raw = os.getenv('CONVERSATION_SPEAKER_RESOLUTION_BUDGET_SECONDS')
    if raw is None:
        return DEFAULT_SECONDS
    try:
        value = float(raw)
    except ValueError:
        value = math.nan
    if 0 <= value <= MAX_SECONDS:
        return value
    # Recorded on every run, so the fallback reads as a rate.
    record_fallback(
        component='other',
        from_mode='speaker_resolution_budget',
        to_mode='default_45s',
        reason='config_incomplete',
        outcome='degraded',
        log=logger,
    )
    return DEFAULT_SECONDS


def limit_seconds(now: float, budget_seconds: Optional[float] = None) -> float:
    configured = configured_seconds()
    limit = min(configured, DEFAULT_SECONDS)
    if configured > DEFAULT_SECONDS and current_path() in EXTRA_TIME_PATHS:
        outer = [deadline for deadline in (pass_budget.deadline(), request_deadline_absolute()) if deadline is not None]
        reserve = 0.0 if current_path() == LABELS_PATH else NOTES_RESERVE_SECONDS
        room = min(outer) - reserve - now if outer else configured
        limit = max(limit, min(configured, room))
    return limit if budget_seconds is None else min(limit, budget_seconds)
