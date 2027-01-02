"""Collect bounded, content-free evidence only during owner memory verification."""

from contextlib import contextmanager
from contextvars import ContextVar
import logging
import re

from google.api_core.exceptions import DeadlineExceeded

from database.conversation_markers import ConversationMarkersUnavailable, MarkerReadUnavailable
from database.transcript_multipart import MissingTranscriptPart, MultipartReadExpired
from utils.log_sanitizer import hash_log_identifier
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted

logger = logging.getLogger(__name__)
_Failures = dict[str, tuple[str | None, str | None]]
_failures: ContextVar[_Failures | None] = ContextVar('memory_source_failures', default=None)
_UUID = re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', re.I)


def note(reason: str, cid: str | None = None, *, exception_class: str | None = None) -> None:
    """One example per fixed reason. Never guess an ID from the rest of a failed batch."""
    failures = _failures.get()
    if failures is not None and (reason not in failures or not failures[reason][0]):
        failures[reason] = cid, exception_class


def active() -> bool:
    return _failures.get() is not None


def note_read(error: BaseException, cid: str | None = None) -> None:
    """Follow typed causes through marker, card and transcript wrappers. Never inspect their text."""
    if not active():
        return
    for _ in range(5):
        if isinstance(error, ListReadBudgetExhausted):
            return note('budget_exhausted', cid)
        if isinstance(error, MarkerReadUnavailable) and error.missing_id:
            return note('short_read', error.missing_id)
        if isinstance(error, MissingTranscriptPart):
            return note('short_read', cid)
        if isinstance(error, (DeadlineExceeded, TimeoutError, MultipartReadExpired)):
            return note('timeout', cid)
        if error.__cause__ is None:
            break
        error = error.__cause__
    note('read_unavailable', cid, exception_class=type(error).__name__)


@contextmanager
def observe(budget: object):
    if not isinstance(budget, ListReadBudget) or budget.route != 'memories':
        yield
        return
    failures: _Failures = {}
    token = _failures.set(failures)
    try:
        yield
    except ConversationMarkersUnavailable as error:
        if not failures:
            note_read(error)
        for reason, (cid, exception_class) in failures.items():
            # Legacy keys can be arbitrary user text. Never log paths, payloads or exception messages.
            identifier = 'conversation_id=unknown'
            if isinstance(cid, str) and cid:
                identifier = (
                    'conversation_id=' + cid
                    if _UUID.fullmatch(cid)
                    else 'conversation_id_hash=' + hash_log_identifier(cid)
                )
            detail = f' exception_class={exception_class}' if exception_class else ''
            logger.warning('memory source verification failure=%s %s%s', reason, identifier, detail)
        raise
    finally:
        _failures.reset(token)
