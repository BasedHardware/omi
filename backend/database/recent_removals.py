"""Whether the owner removed a conversation lately, in one short query.

A text can only hold a conversation that was still there when it was written. So a text needs a look at its own
sources only if something was removed since, and most accounts are done after one read.
"""

from datetime import datetime, timedelta
from typing import Any, Optional

from google.cloud.firestore_v1 import FieldFilter

from database.conversation_markers import ConversationMarkersUnavailable
from database.conversation_tombstones import COLLECTION
from database.firestore_retry import FIRESTORE_NO_RETRY

# A record is stamped just before it commits, on another server's clock.
STAMP_MARGIN = timedelta(minutes=10)
# An answer can be dated by a phone or a Mac whose clock is wrong, or finish just after the removal.
ANSWER_MARGIN = timedelta(days=1)
# Records the server writes on its own: a merge keeps the words under another conversation, and an empty
# recording never had any. The same list is in backend-go/internal/platform/docstore/gone_conversations.go.
AUTOMATIC_FIELDS = (
    'sync_merged_into',
    'kept_by_merge',
    'empty_recording',
    'absorbed_by_refinement',
    'removed_by_backfill_rederive',
    'retired_by_repair',
    'removed_by_undo',
)
# After this many automatic records the answer is yes, and the caller looks at its own sources.
MAX_RECORDS = 20


def removed_since(
    uid: str,
    since: datetime,
    *,
    committed: Optional[datetime] = None,
    client: Any,
    timeout: float = 2.0,
    budget: Any = None,
) -> bool:
    """Whether a conversation was removed at or after ``since``, or that can't be told in a few reads.

    ``committed`` leaves out what the database had stored before that time.
    """
    query = client.collection('users').document(uid).collection(COLLECTION)
    query = query.where(filter=FieldFilter('deleted_at', '>=', since)).select(list(AUTOMATIC_FIELDS))
    read = 0
    try:
        if budget is not None:
            timeout = min(timeout, budget.rpc_timeout() / 2)  # Half, so a slow read leaves time for another try.
        for snapshot in query.limit(MAX_RECORDS).stream(retry=FIRESTORE_NO_RETRY, timeout=timeout):
            read += 1
            if committed is not None and snapshot.create_time < committed:
                continue
            if not any(map((snapshot.to_dict() or {}).get, AUTOMATIC_FIELDS)):
                return True
        return read == MAX_RECORDS
    except Exception as error:
        raise ConversationMarkersUnavailable('Deletions unavailable') from error
    finally:
        if budget is not None:
            budget.charge(max(1, read))
