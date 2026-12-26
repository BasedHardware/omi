"""Edit-journal entries go with the conversation whose words they hold."""

import logging
from typing import Any

from google.cloud.firestore_v1.base_query import FieldFilter

from database import review_store as store

logger = logging.getLogger(__name__)

# The conversations an entry edits, by id. Transcript entries are found through the corrections document instead.
CONVERSATION_IDS = 'conversation_ids'


def _corrected_entries(uid: str, owner: Any, conversation_id: str) -> list[Any]:
    """Entries of the transcript corrections. A merge has already given its entries to the merged conversation."""
    corrections = owner.collection('transcript_corrections').document(conversation_id).get().to_dict()
    found = []
    try:
        rows = (store.decode_doc(uid, corrections) or {}).get('source') or []
        for change_id in sorted({row['change_id'] for row in rows}):
            ref = owner.collection('review_changes').document(store.safe_id(change_id))
            entry = store.decode_doc(uid, ref.get().to_dict()) or {}
            if (entry.get('transcript_overlay') or {}).get('conversation_id') == conversation_id:
                found.append(ref)
    except (KeyError, TypeError, ValueError) as error:
        # Unreadable content would fail every retry too, and must not keep the conversation from being deleted.
        logger.error('Edit journal entries of a deleted conversation unreadable (%s)', type(error).__name__)
    return found


def release_conversation(uid: str, conversation_id: str, *, merged_into: str | None, client: Any) -> None:
    """Delete the entries of a deleted conversation, or give them to the conversation it was merged into.

    Runs before the corrections document is deleted: that document is the way back here after a failure.
    """
    owner = client.collection('users').document(uid)
    named = owner.collection('review_changes').where(
        filter=FieldFilter(CONVERSATION_IDS, 'array_contains', conversation_id)
    )
    entries = [snapshot.reference for snapshot in named.select([]).stream()]
    for ref in [*entries, *_corrected_entries(uid, owner, conversation_id)]:
        if merged_into:
            ref.update({CONVERSATION_IDS: [merged_into]})
        else:
            ref.delete()
