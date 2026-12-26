"""The read behind ``utils/conversations/v3/watch_live_count.py``: live Apple Watch conversations of given minutes.

Read-only and bounded in rows and time. An answer that may be incomplete is None, never a shorter list, so the count
cannot take a missing recording for one that was not there.
"""

from datetime import datetime, timedelta

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from database._client import get_firestore_client
from database.conversations_v3 import user_conversations
from database.conversations_v3_row_codec import decode_row
from database.firestore_retry import FIRESTORE_NO_RETRY

# A live row is created when its recording starts, so one that started this long before may still be running.
LOOKBACK = timedelta(hours=6)
LIMIT = 8
QUERY_SECONDS = 2.0
# Already a builder source or card, or gone: not a live conversation standing beside the file.
_NOT_STANDING = ('recording', 'v3_derived', 'deleted', 'discarded', 'sync_merged_into')


def meeting(uid: str, left: datetime, right: datetime, *, firestore_client=None) -> list[dict] | None:
    """The live Watch conversations whose time meets ``[left, right]``, decoded. None when there are more than
    ``LIMIT`` rows to look at, or when one of them cannot be read."""
    client = firestore_client or get_firestore_client()
    snapshots = list(
        user_conversations(client, uid)
        .where(filter=FieldFilter('source', '==', 'apple_watch'))
        .where(filter=FieldFilter('created_at', '>=', left - LOOKBACK))
        .where(filter=FieldFilter('created_at', '<=', right))
        .order_by('created_at', direction=firestore.Query.DESCENDING)
        .limit(LIMIT + 1)
        .stream(retry=FIRESTORE_NO_RETRY, timeout=QUERY_SECONDS)
    )
    if len(snapshots) > LIMIT:
        return None
    rows = []
    for snapshot in snapshots:
        data = snapshot.to_dict() or {}
        started, finished = data.get('started_at'), data.get('finished_at')
        if any(data.get(field) for field in _NOT_STANDING) or not started or started > right:
            continue
        if finished and finished < left:
            continue
        row = None if data.get('data_protection_level') == 'private' else decode_row(uid, snapshot, data=data)
        if row is None or row.get('_v3_unreadable'):
            return None
        rows.append(row)
    return rows
