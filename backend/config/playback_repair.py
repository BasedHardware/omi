"""Settings and hard spending limits of the playback repair job. The limits are approved numbers, not tuning."""

import os

MAX_DAILY_READS = 5_000_000
MAX_TOTAL_USD = 35.0
READ_USD = 0.2375 / 1_000_000
LISTING_USD = 8.85 / 1_000_000


def mode() -> str:
    """``apply`` repairs; ``count`` classifies markers and writes nothing but its own position."""
    value = os.getenv('PLAYBACK_REPAIR_MODE', 'apply').strip().lower()
    if value not in {'count', 'apply'}:
        raise ValueError('invalid playback repair mode')
    return value


def marker_limit() -> int:
    """Stop after this many markers in the current mode; 0 means no limit."""
    value = int(os.getenv('PLAYBACK_REPAIR_MARKER_LIMIT', '0'))
    if value < 0:
        raise ValueError('invalid playback repair marker limit')
    return value
