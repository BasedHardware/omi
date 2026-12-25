"""Which moments belong to something on the recordings that a builder pass did not load.

``conversations_v3.load`` follows the links of living conversations. A recording whose only conversation was deleted
has none, so before a card borrows sound (``utils/conversations/v3/card_sound.py``) this asks for the recordings of that
time directly.
"""

from datetime import timedelta

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from database._client import get_firestore_client
from database.firestore_retry import FIRESTORE_NO_RETRY

LONGEST = timedelta(hours=6)  # A recording that began earlier than this before the moment is not looked for.
LIMIT = 300
FIELDS = ('client_device_id', 'started_at', 'finished_at', 'claims', 'deleted_spans')
TIMEOUT = 5.0  # seconds, one attempt: a builder pass waits for this


def nearby(uid, left, right, loaded, *, firestore_client=None) -> list[dict] | None:
    """The ``FIELDS`` of the recordings around ``left`` to ``right`` that are not in ``loaded``; None past ``LIMIT``."""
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
    return [doc.to_dict() or {} for doc in snapshots if doc.id not in loaded]
