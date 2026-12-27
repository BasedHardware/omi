"""The owner's conversations for the chat, each as its own page shows it."""

import time
from typing import Any, Dict, Iterable, List

from utils.conversations.media_disclosure import visible_cards
from utils.other.list_budget import LIST_READ_DEFAULT_BUDGET_SECONDS, ListReadBudget

MAX_DOCUMENTS = 10_000


def page_rows(uid: str, stored: Iterable[Dict[str, Any]], kept: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The ``kept`` ones of the ``stored`` rows as their pages show them: without what was deleted beside them.

    Only a conversation of recordings costs a read. Raises when these cannot be read now, or need too many reads.
    """
    recorded = {row.get('id'): row for row in stored if row.get('v3_recording_ids')}
    asked = [recorded[row['id']] for row in kept if row.get('id') in recorded]
    if not asked:
        return kept
    deadline = time.monotonic() + LIST_READ_DEFAULT_BUDGET_SECONDS
    budget = ListReadBudget(deadline_monotonic=deadline, max_documents=MAX_DOCUMENTS)
    cards = {card['id']: card for card in visible_cards(uid, asked, owner=True, budget=budget)}
    rows = [cards.get(row['id']) if row.get('id') in recorded else row for row in kept]
    return [row for row in rows if row is not None]
