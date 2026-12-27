"""What of a conversation is sent to an app or a webhook: no more than an app can read of it."""

from database import conversations as conversations_db
from database.conversation_markers import ConversationMarkersUnavailable
from models.conversation import Conversation
from utils.conversations.factory import deserialize_conversation
from utils.conversations.media_disclosure import READ_ERRORS, visible_cards


def as_sent(uid: str, conversation: Conversation) -> Conversation | None:
    """The stored conversation as an app could read it now. None: nothing of it may be sent, and that does not change.

    The one the caller holds only names it: it may be older. Ask right before each send, because a send can wait.
    Raises ConversationMarkersUnavailable when it cannot be read.
    """
    try:
        row = conversations_db.get_conversation(uid, conversation.id)
    except READ_ERRORS as error:
        raise ConversationMarkersUnavailable('Conversation unavailable') from error
    if row is None or row.get('is_locked'):
        return None
    row.setdefault('id', conversation.id)
    cards = visible_cards(uid, [row])
    return deserialize_conversation(cards[0]) if cards else None
