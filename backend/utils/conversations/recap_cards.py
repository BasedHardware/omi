"""What a recap may use of a conversation: no more than an app can read of it.

A recap can be shared or sent on, and its text outlives the conversations it was made from.
"""

import time
from typing import Any, Dict, List, Set

from database.conversation_markers import ConversationMarkersUnavailable
from utils.conversations.media_consumers import is_excluded
from utils.conversations.media_disclosure import uncut, visible_cards
from utils.other.list_budget import LIST_READ_DEFAULT_BUDGET_SECONDS, ListReadBudget, ListReadBudgetExhausted

# A day of a thousand conversations takes about three small documents each.
MAX_DOCUMENTS = 10_000


def app_cards(uid: str, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The rows as an app could read them now.

    Raises ConversationMarkersUnavailable when they cannot be read now, or need too many reads.
    """
    deadline = time.monotonic() + LIST_READ_DEFAULT_BUDGET_SECONDS
    try:
        budget = ListReadBudget(deadline_monotonic=deadline, max_documents=MAX_DOCUMENTS)
        cards = {card['id']: card for card in visible_cards(uid, rows, budget=budget)}
    except ListReadBudgetExhausted as error:
        raise ConversationMarkersUnavailable('Too much to read at once') from error

    def usable(row: Dict[str, Any]) -> bool:
        card = cards.get(row['id'])
        # A reduced view does not say what kind of conversation it was, so that is asked of the row.
        return card is not None and (card is row or not is_excluded(uid, row, consumer='daily_summary'))

    return [cards[row['id']] for row in rows if usable(row)]


def whole_ids(uid: str, rows: List[Dict[str, Any]]) -> Set[str]:
    """The ids of the rows an app could read whole."""
    return {str(card['id']) for card in uncut(app_cards(uid, rows))}
