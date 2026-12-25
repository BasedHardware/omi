"""Remove the generated AI profile when a conversation it may be written from is deleted."""

from datetime import datetime, timezone
from typing import Any, Optional

from google.cloud import firestore

from database._client import get_data_plane_firestore_client, run_transactional
from database.conversation_tombstones import COLLECTION as TOMBSTONES

# On the account, beside ``ai_user_profile``: when a deletion last reached the profile.
DELETION_MARK = 'ai_profile_deletion_at'


def deletion_mark(uid: str, *, firestore_client: Any = None) -> Optional[datetime]:
    client = firestore_client if firestore_client is not None else get_data_plane_firestore_client()
    snapshot = client.collection('users').document(uid).get([DELETION_MARK])
    return (snapshot.to_dict() or {}).get(DELETION_MARK) if snapshot.exists else None


def _written_at(profile: dict) -> Optional[datetime]:
    try:
        written = datetime.fromisoformat(str(profile.get('refreshed_at')).replace('Z', '+00:00'))
    except ValueError:
        return None
    return written if written.tzinfo else written.replace(tzinfo=timezone.utc)


def forget_profile(uid: str, conversation_id: str, *, firestore_client: Any = None) -> bool:
    """Drop the stored profile after a deletion; True when a new one has to be written.

    Every reader (this backend, the Go services, MCP, the note writer) reads the one stored
    field, so removing it closes them all at once. What stays:

    - a profile written after the deletion, whose sources already left the conversation out;
    - a profile written before the conversation began, which can't contain it;
    - the person's own edit, which is their text.

    The mark is written in every case but the first, so a refresh that read its sources
    before the deletion can't store its result.
    """
    client = firestore_client if firestore_client is not None else get_data_plane_firestore_client()
    user_ref = client.collection('users').document(uid)
    tombstone_ref = user_ref.collection(TOMBSTONES).document(conversation_id)

    @firestore.transactional
    def forget(transaction) -> bool:
        tombstone = tombstone_ref.get(transaction=transaction).to_dict() or {}
        user = user_ref.get(['ai_user_profile', DELETION_MARK], transaction=transaction)
        if not user.exists:
            return False
        row = user.to_dict() or {}
        profile = row.get('ai_user_profile') or {}
        written, deleted_at = _written_at(profile), tombstone.get('deleted_at')
        if written and deleted_at and written > deleted_at:
            return False
        updates: dict[str, Any] = {DELETION_MARK: datetime.now(timezone.utc)}
        times = [tombstone.get('created_at'), tombstone.get('started_at')]
        begun_later = (
            written is not None
            and not tombstone.get('has_merged_sources')
            and all(at is not None and at > written for at in times)
        )
        if profile.get('profile_text'):
            owed = not begun_later and profile.get('source') != 'user_edit'
            if owed:
                updates['ai_user_profile'] = firestore.DELETE_FIELD
        else:
            # Removed by an earlier deletion; the refresh that was running for it is void now.
            owed = row.get(DELETION_MARK) is not None
        transaction.update(user_ref, updates)
        return owed

    return run_transactional(client, forget, transient=True)
