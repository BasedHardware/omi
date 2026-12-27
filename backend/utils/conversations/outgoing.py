"""What of a conversation is sent to an app or a webhook: no more than an app can read of it."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from database import conversations as conversations_db
from database.conversation_markers import ConversationMarkersUnavailable, deleted_ids
from models.conversation import Conversation
from utils.conversations.factory import deserialize_conversation
from utils.conversations.media_disclosure import READ_ERRORS, visible_cards
from utils.other.list_budget import ListReadBudgetExhausted

# A conversation that became one of these while its send waited is announced to nobody.
_TAKEN_BACK = {
    'discarded': True,
    'home_hidden': True,
    'v3_quiet_repair': True,
    'status': 'failed',
    'data_protection_level': 'private',
    'processing_tier': 'historical',
}


@contextmanager
def ask_again_if_unread() -> Iterator[None]:
    """A read that failed says nothing about the conversation. It raises ConversationMarkersUnavailable."""
    try:
        yield
    except (
        *READ_ERRORS,
        conversations_db.transcript_pointer.TranscriptPointerFetchError,
        ListReadBudgetExhausted,
    ) as error:
        raise ConversationMarkersUnavailable('Conversation unavailable') from error


def as_sent(
    uid: str, conversation: Conversation, *, still_owed: Callable[[dict[str, Any]], bool] | None = None
) -> Conversation | None:
    """The stored conversation as an app could read it now. None: nothing of it may be sent, and that does not change.

    The one the caller holds only names it: it may be older. Ask right before each send, because a send can wait.
    ``still_owed`` is the caller's own rule for the stored row. Raises ConversationMarkersUnavailable when the
    conversation cannot be read.
    """
    with ask_again_if_unread():
        row = conversations_db.get_conversation(uid, conversation.id)
        if row is None:
            if deleted_ids(uid, [conversation.id]):
                return None
            # The caller has seen it, so this is a failed read.
            raise ConversationMarkersUnavailable('Conversation unreadable')
    if still_owed is not None and not still_owed(row):
        return None
    if row.get('is_locked') or any(
        row.get(field) == value and getattr(conversation, field, None) != value for field, value in _TAKEN_BACK.items()
    ):
        return None
    row.setdefault('id', conversation.id)
    cards = visible_cards(uid, [row])
    return deserialize_conversation(cards[0]) if cards else None
