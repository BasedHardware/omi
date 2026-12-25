"""Kill switch for the conversation search-index retry worker.

Lifecycle: ops_kill; on unless explicitly off, read on every worker tick.
"""

import os

_FALSE_WORDS = frozenset({'false', '0', 'off', 'no'})


def conversation_search_index_retry_enabled() -> bool:
    """CONVERSATION_SEARCH_INDEX_RETRY_ENABLED=false stops retries. Failed writes are still recorded."""
    return os.getenv('CONVERSATION_SEARCH_INDEX_RETRY_ENABLED', 'true').strip().lower() not in _FALSE_WORDS
