"""Packet-hash WAL coverage verdict (SCA-5807): mode and uid cohort, read per call.

``RECORD_WAL_PACKET_DIFF_MODE``: ``off`` | ``shadow`` | ``enforce``; code default
``shadow``, any other value ``off``. ``shadow`` counts the verdict beside today's
answer and changes nothing; ``enforce`` lets a ``matched`` verdict answer like
proven coverage. ``RECORD_WAL_PACKET_DIFF_PERCENT``: uid cohort 0-100, code default
10, any other value 0. backend-sync only. Like every registry ``*_MODE`` shadow, a
``shadow`` binding reads as ``off`` once ``config/shadow_expiry.py`` says it expired.
"""

from bisect import bisect_left
from datetime import date, datetime, timezone
from functools import lru_cache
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


_OWNERS = 468
_STEPS = {'1': 1, '10': 10, '50': 50, '100': 100}


@lru_cache(maxsize=1)
def _incident_owners(secret: str) -> tuple[str, ...]:
    """One pinned set, ranked by digest. Reject the entire set on any malformed entry."""
    if len(secret) != _OWNERS * 65 - 1:
        return ()
    owners = tuple(secret.split('\n'))
    if len(owners) != _OWNERS or not all(re.fullmatch('[0-9a-f]{64}', key) for key in owners):
        return ()
    if any(a >= b for a, b in zip(owners, owners[1:])):
        return ()
    return owners


def _incident_original(uid: str, *, old: bool) -> bool:
    step = (
        os.getenv('RECORD_WAL_RETAIN_UNSIGNED_ORIGINAL_PERCENT', '0')
        if old
        else os.getenv('RECORD_WAL_RETAIN_ORIGINAL_PERCENT', '0')
    )
    if (
        step not in _STEPS
        or not uid
        or os.getenv('K_SERVICE') != 'backend-sync'
        or os.getenv(PACKET_DIFF_MODE_ENV) != 'enforce'
        or not re.fullmatch(r'[1-9][0-9]?|100', os.getenv(PACKET_DIFF_PERCENT_ENV, ''))
    ):
        return False
    owners = _incident_owners(os.getenv('RECORD_WAL_RETAIN_ORIGINAL_OWNER_SET', ''))
    key = hashlib.sha256(f'record-wal-29267-v1:{uid}'.encode()).hexdigest()
    rank = bisect_left(owners, key)
    return rank < len(owners) * _STEPS[step] // 100 and owners[rank] == key


def selected_original_owner(uid: str, *, old: bool = False) -> bool:
    """Separate original custody only. Keep the QA pins independent of the incident set."""
    qa = selected_s1_owner(uid) and _selected_owner(uid, os.getenv('RECORD_WAL_RETAIN_ORIGINAL_OWNER_KEY', ''))
    if old:
        if os.getenv('RECORD_WAL_UNSIGNED_ROLLOVER_OWNER_KEY', ''):
            return False
        qa = qa and _selected_owner(uid, os.getenv('RECORD_WAL_RETAIN_UNSIGNED_ORIGINAL_OWNER_KEY', ''))
    return qa or _incident_original(uid, old=old)
