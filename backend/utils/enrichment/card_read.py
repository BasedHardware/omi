"""The card read around the notes of a synced conversation, shared by the callback and its frozen legacy copy."""

from __future__ import annotations

import time
from typing import Any, Callable

from google.api_core.exceptions import NotFound

from database import conversations as conversations_db
from database.conversations_v3_fence import ProcessingPersistenceFenced
from utils.conversations import lifecycle
from utils.conversations.media_disclosure import PIECE_DELETED, CardUnreadable, admit_text, refuse_deleted_text
from utils.conversations.v3 import policy as v3_policy
from utils.enrichment.admission import SyncConversationPersistenceFenced
from utils.enrichment.outbox import CARD_UNREADABLE, LIVE_DEFER_SECONDS, FirstSummaryCallbackPending
from utils.observability.delivery import sync_result

REFUSALS = (CardUnreadable, ProcessingPersistenceFenced)


def before_save(uid: str, conversation_id: str, row: dict[str, Any]) -> Callable[[Any], None] | None:
    """Read the card before its notes and return the same check for the save. A recording gets no notes."""
    if v3_policy.flag(row, 'recording'):
        return None
    return refuse_deleted_text(uid, conversation_id, row, admitted=admit_text(uid, conversation_id, row))


def refused(
    uid: str, conversation_id: str, row: dict[str, Any], error: Exception, context: dict[str, Any] | None
) -> None:
    """Close a row that gets no notes, or keep its obligation when the card could not be read."""
    if isinstance(error, CardUnreadable) or str(error) == 'deletion_state_unreadable':
        if context is None:
            raise FirstSummaryCallbackPending(CARD_UNREADABLE) from error
        context.update(defer_reason=CARD_UNREADABLE, defer_until=time.time() + LIVE_DEFER_SECONDS)
        return sync_result('deferred')
    if str(error) != PIECE_DELETED:
        raise error
    try:
        lifecycle.complete(uid, conversation_id)
    except NotFound:
        pass
    if context is not None:
        if context.get('hold_snapshot') is not None and not conversations_db.complete_sync_processing_hold(
            uid, conversation_id, row.get('sync_content_revision'), None
        ):
            raise SyncConversationPersistenceFenced('hold completion snapshot changed') from error
        context['hold_skipped'] = True
    return sync_result('no_op')
