"""Bounded retries and text-free diagnostics for an explicit merge before source cleanup."""

import logging
from collections.abc import Callable
from typing import ParamSpec, TypeVar

from google.api_core.exceptions import InvalidArgument
from starlette.exceptions import HTTPException

from config.firestore_size_limit import firestore_size_limit
from database import legal_holds, rpc_deadline

logger = logging.getLogger(__name__)
P = ParamSpec('P')
T = TypeVar('T')
GATE_RETRIES = 2
GATE_WAIT_SECONDS = 15


def _site(error: BaseException) -> str:
    """Last backend call before a library raises. Never format a traceback, path, source line or locals."""
    site = 'unknown'
    frame = error.__traceback__
    while frame is not None:
        module = frame.tb_frame.f_globals.get('__name__', '')
        if module != __name__ and module.startswith(('utils.', 'database.', 'models.', 'services.')):
            site = f'{module}.{frame.tb_frame.f_code.co_name}:{frame.tb_lineno}'
        frame = frame.tb_next
    return site


def report(error: Exception, outcome: str) -> None:
    cause = error.__cause__
    invalid = cause if isinstance(cause, InvalidArgument) else error
    limit = firestore_size_limit(invalid) if isinstance(invalid, InvalidArgument) else None
    logger.warning(
        'event=conversation_merge outcome=%s exception_type=%s site=%s cause_type=%s cause_site=%s '
        'http_status=%s size_limit=%s',
        outcome,
        type(error).__name__,
        _site(error),
        type(cause).__name__ if cause else 'none',
        _site(cause) if cause else 'none',
        error.status_code if isinstance(error, HTTPException) else 'none',
        limit or 'none',
    )


def run_step(
    uid: str, checkpoint: Callable[[], None] | None, operation: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs
) -> T:
    """Retry only the refused step. Never restart a merge or spend a source-cleanup attempt."""
    if checkpoint is None:
        return operation(*args, **kwargs)
    retries = 0
    until = None
    while True:
        try:
            return operation(*args, **kwargs)
        except (legal_holds.DestructiveOperationInProgress, HTTPException) as error:
            # Summary processing can wrap the gate refusal in its HTTP contract.
            if isinstance(error, HTTPException) and not isinstance(
                error.__cause__, legal_holds.DestructiveOperationInProgress
            ):
                raise
            if retries >= GATE_RETRIES:
                raise
            if until is None:
                until = rpc_deadline.now() + GATE_WAIT_SECONDS
            if not legal_holds.wait_out_running_erase(uid, until=until):
                raise
            checkpoint()
            report(error, 'gate_retry')
            retries += 1
