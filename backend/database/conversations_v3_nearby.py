"""The recordings around a card that its builder pass did not load: which moments belong to something there.

``conversations_v3.load`` follows the links of living conversations. A recording whose only conversation was deleted
has none, so before a card borrows sound (``utils/conversations/v3/card_sound.py``) this asks for the recordings of that
time directly. ``recording`` reads one of them in full, for a card that may play it without naming it.
"""

from datetime import timedelta

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from database import conversations_v3 as store
from database._client import get_firestore_client
from database.firestore_retry import FIRESTORE_NO_RETRY

LONGEST = timedelta(hours=6)  # A recording that began earlier than this before the moment is not looked for.
LIMIT = 300
FIELDS = ('client_device_id', 'source', 'status', 'started_at', 'finished_at', 'claims', 'deleted_spans')
TIMEOUT = 5.0  # seconds, one attempt: a builder pass waits for this
ONE_TIMEOUT = 3.0  # the same for one recording


def nearby(uid, left, right, loaded, *, firestore_client=None) -> list[dict] | None:
    """``id`` and ``FIELDS`` of the recordings around ``left`` to ``right`` that are not in ``loaded``; None past ``LIMIT``."""
    client = firestore_client or get_firestore_client()
    snapshots = list(
        client.collection('users')
        .document(uid)
        .collection('conversations')
        .where(filter=FieldFilter('recording', '==', True))
        .where(filter=FieldFilter('started_at', '>=', left - LONGEST))
        .where(filter=FieldFilter('started_at', '<', right))
        .order_by('started_at', direction=firestore.Query.DESCENDING)
        .order_by('__name__')  # The index that serves this has the ids in ascending order.
        .select(FIELDS)
        .limit(LIMIT + 1)
        .stream(retry=FIRESTORE_NO_RETRY, timeout=TIMEOUT)
    )
    if len(snapshots) > LIMIT:
        return None
    return [{**(doc.to_dict() or {}), 'id': doc.id} for doc in snapshots if doc.id not in loaded]


def recording(uid, rid, *, firestore_client=None) -> dict | None:
    """One recording as a pass loads it, revision and fence included, so the commit can claim time on it."""
    client = firestore_client or get_firestore_client()
    snapshot = store.user_conversations(client, uid).document(rid).get(retry=FIRESTORE_NO_RETRY, timeout=ONE_TIMEOUT)
    row = store.recording_input(uid, snapshot)
    return None if row is None or row.get('_v3_unreadable') or not row.get('recording') else row
