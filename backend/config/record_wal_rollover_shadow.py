"""Temporary read-only sample of refused recording uploads. No admission switch."""

import os


def sampling() -> bool:
    """Whether any refusal may be measured. Selection needs the content digest."""
    return os.getenv('RECORD_WAL_ROLLOVER_SHADOW_PERMILLE') in ('1', '10') and os.getenv('K_SERVICE') == 'backend-sync'


def selected(content_id: object) -> bool:
    """Sample 1 or 10 per thousand by the server's keyed content digest. Default off."""
    if not sampling():
        return False
    if not isinstance(content_id, str) or len(content_id) != 64:
        return False
    try:
        return int(content_id, 16) % 1000 < int(os.environ['RECORD_WAL_ROLLOVER_SHADOW_PERMILLE'])
    except ValueError:
        return False
