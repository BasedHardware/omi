"""What a recap may use of a conversation: no more than an app can read of it.

A recap can be shared or sent on, and its text outlives the conversations it was made from.
"""

import time
from typing import Any, Callable, Dict, List, Optional, Set

import database.conversations as conversations_db
from utils.conversations.admission import is_fragment
from utils.conversations.media_consumers import is_excluded
from utils.conversations.media_disclosure import uncut, visible_cards
from utils.conversations.outgoing import ask_again_if_unread
from utils.other.list_budget import LIST_READ_DEFAULT_BUDGET_SECONDS, ListReadBudget

# A day of a thousand conversations takes about three small documents each.
MAX_DOCUMENTS = 10_000


def _read_budget() -> ListReadBudget:
    deadline = time.monotonic() + LIST_READ_DEFAULT_BUDGET_SECONDS
    return ListReadBudget(deadline_monotonic=deadline, max_documents=MAX_DOCUMENTS)


def app_cards(uid: str, rows: List[Dict[str, Any]], budget: Optional[ListReadBudget] = None) -> List[Dict[str, Any]]:
    """The rows as an app could read them now. A row that does not hold its own id is left out.

    Raises ConversationMarkersUnavailable when they cannot be read now, or need too many reads.
    """
    rows = [row for row in rows if row.get('id')]
    with ask_again_if_unread():
        cards = {card['id']: card for card in visible_cards(uid, rows, budget=budget or _read_budget())}

    def usable(row: Dict[str, Any]) -> bool:
        card = cards.get(row['id'])
        if card is None or card is row:
            return card is not None
        # A reduced view does not say what kind of conversation it was, so that is asked of the row.
        if is_excluded(uid, row, consumer='daily_summary'):
            return False
        if row.get('kind') is not None:
            card['kind'] = row['kind']
        if is_fragment(row):
            card['home_hidden_reason'] = row['home_hidden_reason']
        return True

    return [cards[row['id']] for row in rows if usable(row)]


def whole_ids(uid: str, ids: List[str], may_read: Callable[[Dict[str, Any]], bool]) -> Set[str]:
    """Which of the conversations an app could read whole, of those whose stored row ``may_read`` accepts.

    Raises ConversationMarkersUnavailable like ``app_cards``. One limit covers all of its reads.
    """
    if not ids:
        return set()
    budget = _read_budget()
    with ask_again_if_unread():
        rows = conversations_db.get_conversations_by_id_without_photos(
            uid, ids, include_discarded=True, read_budget=budget
        )
    return {str(card['id']) for card in uncut(app_cards(uid, [row for row in rows if may_read(row)], budget))}
