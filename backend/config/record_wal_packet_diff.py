"""Packet-hash WAL coverage verdict (SCA-5807): mode and uid cohort, read per call.

``RECORD_WAL_PACKET_DIFF_MODE``: ``off`` | ``shadow`` | ``enforce``; code default
``shadow``, any other value ``off``. ``shadow`` counts the verdict beside today's
answer and changes nothing; ``enforce`` lets a ``matched`` verdict answer like
proven coverage. ``RECORD_WAL_PACKET_DIFF_PERCENT``: uid cohort 0-100, code default
10, any other value 0. backend-sync only. Like every registry ``*_MODE`` shadow, a
``shadow`` binding reads as ``off`` once ``config/shadow_expiry.py`` says it expired.
"""

from datetime import date, datetime, timezone
import hashlib
import os

from config.shadow_expiry import SHADOW_EXPIRES

PACKET_DIFF_MODE_ENV = 'RECORD_WAL_PACKET_DIFF_MODE'
PACKET_DIFF_PERCENT_ENV = 'RECORD_WAL_PACKET_DIFF_PERCENT'
_MODES = frozenset({'off', 'shadow', 'enforce'})


def _percent() -> int:
    try:
        percent = int(os.getenv(PACKET_DIFF_PERCENT_ENV, '10'))
    except ValueError:
        return 0
    return percent if 0 <= percent <= 100 else 0


def packet_diff_mode(uid: str) -> str:
    """This uid's mode: ``off`` outside backend-sync, outside the cohort, or on a bad value."""
    if os.getenv('K_SERVICE') != 'backend-sync':
        return 'off'
    mode = os.getenv(PACKET_DIFF_MODE_ENV, 'shadow').strip().lower()
    if mode not in _MODES or mode == 'off':
        return 'off'
    expires = SHADOW_EXPIRES.get(PACKET_DIFF_MODE_ENV)
    if mode == 'shadow' and expires and datetime.now(timezone.utc).date() >= date.fromisoformat(expires):
        return 'off'
    bucket = int.from_bytes(hashlib.sha256(f'record-wal-packet-diff:{uid}'.encode()).digest()[:8], 'big') % 100
    return mode if bucket < _percent() else 'off'


def unsigned_rollover_enabled(uid: str) -> bool:
    """Independent, default-off switch. Never extend the packet proof cohort."""
    return os.getenv('RECORD_WAL_UNSIGNED_ROLLOVER_ENABLED') == 'true' and packet_diff_mode(uid) == 'enforce'
