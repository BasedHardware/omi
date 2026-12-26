"""What Go can still charge an owner. Apart from ``go_usage``, whose fair-use meter the GPU worker has no packages for."""

import math
import re

from database._client import get_data_plane_firestore_client
from utils.batch_pipeline import go_session

USAGE_CURSOR = 'go_usage_cursor'  # Kept by ``go_usage``.
CAP_HOLDS = 'stt_cap_hold_reservations'  # Kept by ``utils.sync.cap_hold_reservations``.
PERIOD = re.compile(r'20[0-9]{2}-(0[1-9]|1[0-2])')


class UsageUnknown(Exception):
    """Go did not say what it still has to charge: an older workerd, an owner it erased, or numbers that are none."""


def _checked(months: dict) -> dict[str, float]:
    """A number below zero, or none, would hide minutes that are still to be charged."""
    for month, seconds in months.items():
        if not (PERIOD.fullmatch(month) and type(seconds) in (int, float) and 0 <= seconds < math.inf):
            raise UsageUnknown
    return months


def uncounted(uid: str, *, client=None) -> dict[str, float]:
    """The most every month can still get from Go: what it has not settled, and what is settled and not debited.

    In the order the seconds move, so that whatever moves in between is counted twice, never not at all.
    """
    months, reply = go_session.waiting(uid), go_session.usage(uid)
    if months is None or reply is None:
        raise UsageUnknown
    months, periods = dict(_checked(months)), _checked(reply['periods'])
    cursors = (client or get_data_plane_firestore_client()).collection('users').document(uid).collection(USAGE_CURSOR)
    for period, settled in periods.items():
        debited = (cursors.document(period).get().to_dict() or {}).get('seconds')
        debited = debited if type(debited) is int else 0
        months[period] = months.get(period, 0.0) + max(0.0, settled - debited)
    return months


def open_in_go(uid: str, *, client=None) -> bool:
    """Whether Go has audio from over the cap that is not debited yet. No other count shows it."""
    owner = (client or get_data_plane_firestore_client()).collection('users').document(uid)
    entries = (owner.collection(CAP_HOLDS).document('current').get().to_dict() or {}).get('entries') or {}
    return any(str(entry.get('batch_job_id') or '').startswith('bp_go_') for entry in entries.values())
