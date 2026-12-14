"""Recently updated memories as search candidates.

Keyword and vector entries are written after the commit, so a memory can be
listed before either index has it. One bounded newest-updated scan page
supplies those rows as candidate ids; the caller's hydration decides what a
search returns.
"""

import re
from datetime import datetime
from typing import Any, List, Optional

from utils.client_device import DeviceScopeRequest
from utils.other.list_budget import ListReadBudget

_WORD_RE = re.compile(r"[^\W_]+")
_MIN_WORD_LENGTH = 3
RECENT_SCAN_LIMIT = 100


def recent_exact_word_memory_ids(
    uid: str,
    query: str,
    *,
    limit: int,
    db_client: Any,
    device_scope_request: Optional[DeviceScopeRequest] = None,
    budget: Optional[ListReadBudget] = None,
    as_of: Optional[datetime] = None,
) -> List[str]:
    """Ids of recently updated memories whose text contains every word of the query."""
    from utils.memory import canonical_memory_adapter

    words = {word for word in _WORD_RE.findall(query.casefold()) if len(word) >= _MIN_WORD_LENGTH}
    if not words:
        return []
    slots, _exhausted = canonical_memory_adapter.read_canonical_scan_page(
        uid,
        limit=RECENT_SCAN_LIMIT,
        db_client=db_client,
        device_scope_request=device_scope_request,
        budget=budget,
        as_of=as_of,
    )
    memory_ids: List[str] = []
    for memory, _cursor in slots:
        if memory is None or not words.issubset(_WORD_RE.findall((memory.content or "").casefold())):
            continue
        memory_ids.append(memory.id)
        if len(memory_ids) >= limit:
            break
    return memory_ids
