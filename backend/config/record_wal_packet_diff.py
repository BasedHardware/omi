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
import re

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


def selected_s1_owner(uid: str) -> bool:
    """Extend a running enforce cohort by one owner for signed S1 rollover proof only."""
    return _selected_owner(uid, os.getenv('RECORD_WAL_ROLLOVER_S1_OWNER_KEY', ''))


def selected_unsigned_owner(uid: str) -> bool:
    """Select only the explicit QA owner for unsigned S1 proof. No packet cohort inheritance."""
    return _selected_owner(uid, os.getenv('RECORD_WAL_UNSIGNED_ROLLOVER_OWNER_KEY', ''))


def _selected_owner(uid: str, key: str) -> bool:
    return (
        re.fullmatch('[0-9a-f]{64}', key) is not None
        and key == hashlib.sha256(uid.encode()).hexdigest()
        and os.getenv('K_SERVICE') == 'backend-sync'
        and os.getenv(PACKET_DIFF_MODE_ENV, '').strip().lower() == 'enforce'
        and _percent() > 0
    )


def selected_original_owner(uid: str) -> bool:
    """Separate opt-in for the signed QA owner. No percent or unsigned inheritance."""
    return selected_s1_owner(uid) and _selected_owner(uid, os.getenv('RECORD_WAL_RETAIN_ORIGINAL_OWNER_KEY', ''))


def selected_old_original_owner(uid: str) -> bool:
    """Require the same QA owner on both custody gates. Never authorize unsigned replay."""
    return (
        _selected_owner(uid, os.getenv('RECORD_WAL_RETAIN_UNSIGNED_ORIGINAL_OWNER_KEY', ''))
        and selected_original_owner(uid)
        and not os.getenv('RECORD_WAL_UNSIGNED_ROLLOVER_OWNER_KEY', '')
    )


def selected_python_record_owner(uid: str) -> bool:
    """Extend old-original custody only to completed Python recordings after a route change."""
    return _selected_owner(
        uid, os.getenv('RECORD_WAL_RETAIN_PYTHON_RECORD_OWNER_KEY', '')
    ) and selected_old_original_owner(uid)
