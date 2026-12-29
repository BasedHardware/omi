"""Single-account internal first-hour assignment, decision and next-day receipt."""

from datetime import datetime, timedelta, timezone
import hashlib

from google.cloud.firestore_v1 import transactional

from database._client import get_firestore_client, run_transactional
from database.conversation_effect_fence import require_active_account
from database.device_pairing_state import earliest_account_pairing
from models.pre_pairing_quarantine import hash_device_key

FIELD = 'first_hour_v1'
DAY = timedelta(days=1)


def _arm(uid: str) -> str:
    # Must agree with FirstHour.assignment across reinstalls and independent paywall strata.
    digest = hashlib.sha256(f'first-hour-v1:{uid}'.encode()).digest()
    return 'usualHome' if int.from_bytes(digest[:2], 'big') < 6554 else 'invitation'


def apply(
    uid: str,
    action: str,
    *,
    baseline: bool,
    device_id: str | None = None,
    paywall: str | None = None,
    session_started_at: datetime | None = None,
    firestore_client=None,
    now: datetime | None = None,
) -> dict | None:
    """A read never assigns. Mutations return the committed state even on a duplicate or conflicting tap."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    if getattr(client, 'project', None) != 'based-hardware-dev':
        return None
    ref = client.collection('users').document(uid)
    device_hash = hash_device_key(device_id)[:16] if device_id and device_id.strip() else None

    @transactional
    def update(transaction):
        require_active_account(transaction, client, uid)
        row = ref.get(transaction=transaction).to_dict() or {}
        state = row.get(FIELD)
        instant = now or datetime.now(timezone.utc)
        if state is None:
            if action != 'assign' or not device_hash or not paywall:
                return None
            paired = earliest_account_pairing(row)
            if not paired or not timedelta(0) <= instant - paired < DAY:
                return None
            state = {
                'assigned_at': instant,
                'first_paired_at': paired,
                'device_hash': device_hash,
                'arm': _arm(uid),
                'paywall': paywall,
                'baseline': baseline,
                'decision': 'pending',
                'started_at': None,
                'returned_at': None,
            }
        elif action in ('start', 'decline'):
            if (
                state['decision'] != 'pending'
                or state['arm'] != 'invitation'
                or state['baseline']
                or not timedelta(0) <= instant - state['assigned_at'] < DAY
            ):
                return state
            state['decision'] = 'started' if action == 'start' else 'declined'
            if action == 'start':
                state['started_at'] = instant
        elif action == 'return':
            # The client checks the speech source. Late uploads keep their original session start.
            if (
                state['returned_at'] is not None
                or device_hash != state['device_hash']
                or session_started_at is None
                or session_started_at > instant
                or not DAY <= session_started_at - state['assigned_at'] < 2 * DAY
            ):
                return state
            state['returned_at'] = session_started_at
        else:
            return state
        transaction.update(ref, {FIELD: state})
        return state

    return run_transactional(client, update, transient=True)
