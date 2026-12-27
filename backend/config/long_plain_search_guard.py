"""Kill switch for typo and prefix limits on long plain conversation searches."""

import os

_FALSE_WORDS = frozenset({'false', '0', 'off', 'no'})


def long_plain_search_guard_enabled() -> bool:
    """Read per call so an explicit false restores Typesense defaults immediately."""
    return os.getenv('OMI_LONG_PLAIN_SEARCH_GUARD_ENABLED', 'true').strip().lower() not in _FALSE_WORDS
