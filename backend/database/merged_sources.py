"""Which conversations go along when a conversation that lists them is erased.

A merged conversation lists its sources in ``sync_merged_from``, and erasing it erases them. A source can move on
while that list stays: a merge that stops half way has already pointed it at the next conversation. Its files, its
row and the pointer then belong to that living conversation.
"""

from datetime import datetime, timezone
import logging
from typing import Any, Iterable

from google.cloud import firestore
from prometheus_client import Counter

from database import _client
from database.conversation_tombstones import COLLECTION as TOMBSTONES
from database.conversation_tombstones import deletion_metadata
from database.go_conversation_purge import GO_SESSION_BINDING, arm, merge_end

logger = logging.getLogger(__name__)
SOURCES = Counter(
    'omi_conversation_merge_sources_kept_total',
    'Sources that stayed when a conversation listing them was erased: they moved on, or their pointers break off',
    ['reason'],
)
for _reason in ('moved', 'unproven'):
    SOURCES.labels(_reason)
# On the source's deletion mark: which erasure it goes with, so that a repeat finds it after the rows between are gone.
ERASED_WITH = 'erased_with'
FIELDS = (
    'deleted',
    'sync_merged_into',
    'sync_merged_from',
    'created_at',
    'started_at',
    'external_data',
    GO_SESSION_BINDING,
)


def claim(uid: str, conversation_id: str, source_ids: Iterable[Any], *, merged_into: str | None = None) -> list[str]:
    """The sources to erase with this conversation. Each is marked deleted in the transaction that proves it.

    No merge moves a source that has the mark, so what is returned stays true. Every reader of the list must use
    this answer before it marks, fences or erases a source. A failed read raises: nothing is erased, and the delete
    is repeated. ``merged_into``: a merge removes the conversation, not its owner, and the mark says where to, so that
    a late upload for the source can follow. A source that Go published to is then not marked, because the merge moves
    it on instead.
    """
    listed = [
        cid
        for cid in dict.fromkeys(source_ids)
        if isinstance(cid, str) and cid and '/' not in cid and cid != conversation_id
    ]
    if not listed:
        return []
    client = _client.db
    user = client.collection('users').document(uid)

    @firestore.transactional
    def decide(tx: Any, source: str) -> str | None:
        def read(cid: str) -> dict[str, Any]:
            found = user.collection('conversations').document(cid).get(field_paths=list(FIELDS), transaction=tx)
            return found.to_dict() or {}

        row, own = read(source), user.collection(TOMBSTONES).document(source).get(transaction=tx)
        with_this = (own.to_dict() or {}).get(ERASED_WITH) == conversation_id
        if not row:
            # A removal erases the files first and the row last. Its mark says that it was one.
            return None if own.exists else 'unproven'
        end = merge_end(source, row, read, stop=conversation_id)
        if end is None and not with_this:
            return 'unproven'
        if end not in (None, conversation_id):
            return 'moved'
        if with_this or (merged_into and row.get(GO_SESSION_BINDING)):
            return None
        ref, now = user.collection(TOMBSTONES).document(source), datetime.now(timezone.utc)
        if own.exists:
            tx.update(ref, {ERASED_WITH: conversation_id})
        else:
            session = (row.get('external_data') or {}).get('from_segments_client_session_id')
            mark = {**deletion_metadata(source, row, now), 'client_session_id': session, ERASED_WITH: conversation_id}
            tx.create(ref, {**mark, 'sync_merged_into': merged_into} if merged_into else mark)
        if not merged_into:
            arm(tx, client, uid, source, row)
        return None

    claimed: list[str] = []
    for source in listed:
        reason = _client.run_transactional(client, decide, source, transient=True)
        if reason is None:
            claimed.append(source)
            continue
        SOURCES.labels(reason).inc()
        logger.info('event=conversation_merge_source outcome=kept reason=%s', reason)
    return claimed
