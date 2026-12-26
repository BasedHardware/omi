"""What Go can still charge an owner. Apart from ``go_usage``, whose fair-use meter the GPU worker has no packages for."""

from database._client import get_data_plane_firestore_client
from utils.batch_pipeline import go_session

USAGE_CURSOR = 'go_usage_cursor'  # Kept by ``go_usage``.
CAP_HOLDS = 'stt_cap_hold_reservations'  # Kept by ``utils.sync.cap_hold_reservations``.


class UsageUnknown(Exception):
    """Go did not say what it still has to charge: an older workerd, or an owner it erased."""


def uncounted(uid: str, *, client=None) -> dict[str, float]:
    """The most every month can still get from Go: what it has not settled, and what is settled and not debited.

    In the order the seconds move, so that whatever moves in between is counted twice, never not at all.
    """
    months, reply = go_session.waiting(uid), go_session.usage(uid)
    if months is None or reply is None:
        raise UsageUnknown
    months = dict(months)
    cursors = (client or get_data_plane_firestore_client()).collection('users').document(uid).collection(USAGE_CURSOR)
    for period, settled in reply['periods'].items():
        debited = (cursors.document(period).get().to_dict() or {}).get('seconds')
        debited = debited if type(debited) is int else 0
        months[period] = months.get(period, 0.0) + max(0.0, settled - debited)
    return months


def open_in_go(uid: str, *, client=None) -> bool:
    """Whether Go has audio from over the cap that is not debited yet. No other count shows it."""
    owner = (client or get_data_plane_firestore_client()).collection('users').document(uid)
    entries = (owner.collection(CAP_HOLDS).document('current').get().to_dict() or {}).get('entries') or {}
    return any(str(entry.get('batch_job_id') or '').startswith('bp_go_') for entry in entries.values())
