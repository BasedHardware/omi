"""Final in-app/channel answers share the conversation-card citation contract."""

import re
from typing import Any

from utils.conversation_helpers import extract_memory_ids
from utils.messaging.adapters.rendering import CITATION_PATTERN, strip_citations


def resolve_conversation_citations(text: str, conversations: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """Strip source markers and select their supplied one-based conversation cards.

    Preserve first mention order so the bounded card list is deterministic. A set of
    the same indices iterates in hash order, so the five-card cap would keep a
    different subset. Numeric Markdown links remain links; channel adapters
    separately own Markdown rendering. Unknown markers are stripped too, without
    inventing a source.
    """
    indices = dict.fromkeys(
        int(index) for marker in re.finditer(CITATION_PATTERN, text) for index in re.findall(r'\d+', marker.group(0))
    )
    return strip_citations(text), [conversations[index - 1] for index in indices if 0 < index <= len(conversations)]


def cited_conversations(memories: list[Any]) -> dict[str, list[str]]:
    """Every conversation an answer cites, stored with it so a later deletion finds the answer.

    ``memories_id`` stops at the cards a client shows. Empty when those already name them all.
    """
    ids = extract_memory_ids(memories, limit=len(memories))
    return {'cited_conversation_ids': ids} if len(ids) > len(extract_memory_ids(memories)) else {}
