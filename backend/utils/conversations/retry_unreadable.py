"""The answer to a conversation that could not be read. The apps take a 404 as "it is gone"."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import HTTPException

from database.conversation_markers import ConversationMarkersUnavailable
from utils.conversations.media_disclosure import READ_ERRORS, CardUnreadable
from utils.conversations.pre_pairing_quarantine import AccountDateUnavailable
from utils.llm.gateway_error_contract import (
    RETRYABLE_CONVERSATION_PROCESSING_ERROR_DETAIL,
    RETRYABLE_CONVERSATION_PROCESSING_RETRY_AFTER_SECONDS,
)
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)


UNREADABLE = (*READ_ERRORS, CardUnreadable, ConversationMarkersUnavailable)


@contextmanager
def retry_if_unreadable(part: str, errors: tuple[type[Exception], ...] = UNREADABLE) -> Iterator[None]:
    """Turn a failed read into the retryable 503 and count which ``part`` failed. An answer passes through."""
    try:
        yield
    except HTTPException:
        raise
    except errors as error:
        record_fallback(
            component='firestore_read',
            from_mode='account_date' if isinstance(error, AccountDateUnavailable) else part,
            to_mode='retryable_503',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        raise HTTPException(
            status_code=503,
            detail=RETRYABLE_CONVERSATION_PROCESSING_ERROR_DETAIL,
            headers={'Retry-After': RETRYABLE_CONVERSATION_PROCESSING_RETRY_AFTER_SECONDS},
        ) from error
