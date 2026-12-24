"""Temporary read-only sample of refused recording uploads. No admission switch."""

import os


def selected(content_id: object) -> bool:
    """Sample 1 or 10 per thousand by the server's keyed content digest. Default off."""
    rate = os.getenv('RECORD_WAL_ROLLOVER_SHADOW_PERMILLE')
    if rate not in ('1', '10') or os.getenv('K_SERVICE') != 'backend-sync':
        return False
    if not isinstance(content_id, str) or len(content_id) != 64:
        return False
    try:
        return int(content_id, 16) % 1000 < int(rate)
    except ValueError:
        return False
