"""Read-only settle-proof shadow cohort (SCA-5807); Release sets it, 0 is the stop condition."""

import os

SETTLE_SHADOW_STEPS = frozenset({1, 10, 50, 100})


def settle_shadow_percent() -> int:
    """``RECORD_WAL_SETTLE_SHADOW_PERCENT``: uid cohort for the read-only v1/v2 settle-proof shadow.

    Default 0 (no shadow fetch at all). backend-sync only; anything other than
    1/10/50/100 is 0. Release sets it; percent 0 is the stop condition.
    """
    if os.getenv('K_SERVICE') != 'backend-sync':
        return 0
    try:
        percent = int(os.getenv('RECORD_WAL_SETTLE_SHADOW_PERCENT', '0'))
    except ValueError:
        return 0
    return percent if percent in SETTLE_SHADOW_STEPS else 0
