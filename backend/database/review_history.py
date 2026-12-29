"""Conversation-owned Review receipts. Ownership is encrypted, so page by document name."""

import logging
from contextlib import ExitStack

from database import legal_holds, review_store
from database.conversation_markers import valid_marker_id

logger = logging.getLogger(__name__)


def conversation_owner(uid: str, raw: dict) -> str | None:
    """Return a single current owner, None for undecided, or '' outside conversation history."""
    try:
        row = review_store.require_doc(uid, raw)
        if 'item' in row:
            return review_store.question_owner(row['item'], row.get('source') or {})
        edits = row.get('edits') or []
        owners = {edit['document_id'] for edit in edits if edit['collection'] == 'conversations'}
        if 'transcript_overlay' in row:
            # transfer rewrites these anchors and refs together. overlay_merged_from is provenance only.
            receipt = row['transcript_overlay']
            owners.add(receipt['conversation_id'])
            owners.update(c['conversation_id'] for c in receipt['corrections'] if 'conversation_id' in c)
        elif not owners:
            return ''
        if any(edit['collection'] != 'conversations' for edit in edits):
            return None
        owners.update(ref['id'] for ref in row['change']['refs'] if ref['type'] == 'conversation')
        owner = owners.pop() if len(owners) == 1 else None
        return owner if valid_marker_id(owner) else None
    except (ValueError, TypeError, KeyError, AttributeError):
        return None


def clear(uid: str, owners: set[str]) -> int:
    """Run under the cascade gate. A settled replay needs the gate only if there is work."""
    client = review_store.client()
    user = review_store.user(uid)
    undecided = cleared = 0
    with ExitStack() as stack:
        for name in ('review_changes', 'review_answers', 'review_proposals'):
            query = user.collection(name).order_by('__name__')
            while True:
                page = list(query.limit(100).stream())
                pending = []
                for snap in page:
                    owner = conversation_owner(uid, snap.to_dict() or {})
                    if owner is None:
                        undecided += 1
                    elif owner and owner in owners:
                        pending.append(snap)
                if pending:
                    if not cleared:
                        stack.enter_context(legal_holds.destructive_operation_gate(uid, firestore_client=client))
                    legal_holds.assert_destructive_gate_still_ours(
                        uid, 'explicit_memory_deletion', firestore_client=client
                    )
                    batch = client.batch()
                    for snap in pending:
                        batch.delete(snap.reference, option=client.write_option(last_update_time=snap.update_time))
                    batch.commit()
                    cleared += len(pending)
                if len(page) < 100:
                    break
                query = query.start_after(page[-1])
    if undecided:
        logger.warning('event=review_history_cleanup undecided=%d', undecided)
    return cleared
