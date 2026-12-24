"""Kill switch for relevance-ranked keyword recall and the chat answer rules (SCA-8709).

Lifecycle: ops_kill; owner Goal: Churn; on unless explicitly off, read per call.
"""

import os

_FALSE_WORDS = frozenset({'false', '0', 'off', 'no'})


def lexical_recall_enabled() -> bool:
    """OMI_LEXICAL_RECALL_ENABLED=false restores newest-first single-query keyword search,
    zero-scored memory hits and the previous chat mount."""
    return os.getenv('OMI_LEXICAL_RECALL_ENABLED', 'true').strip().lower() not in _FALSE_WORDS
