"""The off switch for removing copies a stopped merge left behind (SCA-11150)."""

import os


def enabled() -> bool:
    """``ops_kill``, default on: ``MERGE_LEFTOVER_CLEANUP_ENABLED=false`` deletes nothing. Jobs stay owed."""
    return os.getenv('MERGE_LEFTOVER_CLEANUP_ENABLED', 'true').strip().lower() not in {'false', '0', 'off', 'no'}
