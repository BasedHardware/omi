"""When each End request reached the server: one small document per request, for every account.

``users/{uid}/conversation_v3_end_requests/{auto id}`` holds ``at`` (the arrival of the request at the
server), ``tapped_at`` (the tap instant the app sent with it, present only when one was accepted) and
``expires_at`` (the arrival plus ``RETENTION``, the field of the TTL declaration
``deploy/conversations-v3-end-requests-retention.json``). No content. Measurement only: the one caller is
``utils/conversations/v3/end_requests.py`` and nothing in the product reads a document.

Each call is one RPC with a short deadline and no retry. A failure is raised to the caller, which treats
it as "this End is not measured".
"""

from datetime import datetime, timedelta

from google.cloud.firestore_v1 import FieldFilter

from database._client import get_firestore_client
from database.firestore_retry import FIRESTORE_NO_RETRY

COLLECTION = 'conversation_v3_end_requests'
# A summary later than this after its End request is counted as missing the request.
RETENTION = timedelta(days=7)
RPC_TIMEOUT_SECONDS = 1.0


def _requests(client, uid):
    return client.collection('users').document(uid).collection(COLLECTION)


def record(uid, at, tapped_at=None, *, firestore_client=None) -> None:
    """Store one End request that arrived at ``at`` (one write)."""
    client = firestore_client or get_firestore_client()
    row = {'at': at, 'expires_at': at + RETENTION}
    if tapped_at is not None:
        row['tapped_at'] = tapped_at
    _requests(client, uid).document().set(row, timeout=RPC_TIMEOUT_SECONDS, retry=None)


def first_between(uid, low, high, *, firestore_client=None) -> tuple[datetime, datetime | None] | None:
    """The earliest request that arrived in ``[low, high]`` as ``(at, tapped_at)``, or None.

    One single-field range read on the arrival, one row at most: the first request at or after ``low`` is
    the answer when it is not later than ``high``.
    """
    client = firestore_client or get_firestore_client()
    query = _requests(client, uid).where(filter=FieldFilter('at', '>=', low)).order_by('at').limit(1)
    for row in query.stream(retry=FIRESTORE_NO_RETRY, timeout=RPC_TIMEOUT_SECONDS):
        data = row.to_dict() or {}
        at, tapped = data.get('at'), data.get('tapped_at')
        if not isinstance(at, datetime) or at > high:
            return None
        return at, tapped if isinstance(tapped, datetime) else None
    return None
