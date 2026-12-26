"""Edit-journal entries go with the conversation whose words they hold."""

import logging
from typing import Any, Iterable

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from database import review_store as store
from models.review import ReviewChange

logger = logging.getLogger(__name__)

# Every conversation whose words an entry holds. Line edits without it are found through the corrections document.
CONVERSATION_IDS = 'conversation_ids'
# Those of them that the entry only quotes: it edits something else, such as a word, a person or a task.
QUOTED_IDS = 'quoted_conversation_ids'
_BATCH = 400
_IDS_PER_QUERY = 30


def stored_ids(change: ReviewChange, edited: Iterable[str] = ()) -> dict[str, list[str]]:
    edited = set(edited)
    quoted = sorted(change.cited_conversation_ids - edited)
    named = sorted(edited | set(quoted))
    return {**({CONVERSATION_IDS: named} if named else {}), **({QUOTED_IDS: quoted} if quoted else {})}


def _corrected_entries(uid: str, owner: Any, conversation_id: str, *, found: set[str], client: Any) -> list[Any]:
    """Entries named by the transcript corrections. A merge has already given its entries to the merged conversation."""
    corrections = owner.collection('transcript_corrections').document(conversation_id).get().to_dict()
    try:
        rows = (store.decode_doc(uid, corrections) or {}).get('source') or []
        ids = {str(row['change_id']) for row in rows}
    except (KeyError, TypeError, ValueError) as error:
        _unreadable(error)
        return []
    refs = [owner.collection('review_changes').document(name) for name in sorted({store.safe_id(i) for i in ids})]
    refs = [ref for ref in refs if ref.path not in found]
    named = []
    for snapshot in client.get_all(refs, field_paths=['transcript_overlay']) if refs else ():
        try:
            entry = store.decode_doc(uid, snapshot.to_dict()) or {}
            if (entry.get('transcript_overlay') or {}).get('conversation_id') == conversation_id:
                named.append(snapshot.reference)
        except (AttributeError, TypeError, ValueError) as error:
            _unreadable(error)
    return named


def _unreadable(error: Exception) -> None:
    # Unreadable content would fail every retry too, and must not keep the conversation from being deleted.
    logger.error('Edit journal entry of a deleted conversation unreadable (%s)', type(error).__name__)


def _named(owner: Any, conversation_ids: list[str]) -> list[Any]:
    query = owner.collection('review_changes').where(
        filter=FieldFilter(CONVERSATION_IDS, 'array_contains_any', conversation_ids)
    )
    return list(query.select([CONVERSATION_IDS, QUOTED_IDS, 'overlay_merged_from']).stream())


def _renamed(conversation_ids: set[str], old: str, new: str) -> set[str]:
    return {new if name == old else name for name in conversation_ids}


def _write(client: Any, entries: list[Any], write: Any) -> None:
    for start in range(0, len(entries), _BATCH):
        batch = client.batch()
        for entry in entries[start : start + _BATCH]:
            write(batch, entry)
        batch.commit()


def _without_quote(uid: str, row: dict, conversation_ids: list[str]) -> dict:
    """The entry without what it took from these conversations. Its own edit stays, and so does its Undo."""
    content = store.require_doc(uid, {key: row[key] for key in ('change', 'memory_hygiene') if key in row})
    change = content['change']
    edited = set(row[CONVERSATION_IDS]) - set(row[QUOTED_IDS])
    change.update(
        context=None,
        reason=None,
        snippet=None,
        refs=[ref for ref in change.get('refs') or [] if ref['type'] != 'conversation' or ref['id'] in edited],
    )
    if change.get('edit_kind') == 'merge_conversations':
        change['after'] = None  # The title of the other conversation.
    if 'memory_hygiene' in content:
        content['memory_hygiene']['edit']['reason'] = ''
    gone = firestore.ArrayRemove(conversation_ids)
    return {**store.encode_doc(uid, content), CONVERSATION_IDS: gone, QUOTED_IDS: gone}


def _remove_quotes(uid: str, refs: list[Any], conversation_ids: list[str], client: Any) -> None:
    @firestore.transactional
    def commit(transaction, ref):
        row = ref.get(transaction=transaction).to_dict()
        if row is None or not set(conversation_ids) & set(row.get(QUOTED_IDS) or []):
            return
        try:
            transaction.update(ref, _without_quote(uid, row, conversation_ids))
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            # Neither the change list nor Undo can read such an entry, so only its words would stay.
            _unreadable(error)
            transaction.delete(ref)

    for ref in refs:
        commit(client.transaction(), ref)


def _delete_named(uid: str, owner: Any, conversation_ids: list[str], client: Any) -> set[str]:
    gone, quoting, moved = [], [], []
    for snapshot in _named(owner, conversation_ids):
        row = snapshot.to_dict()
        edited = set(row[CONVERSATION_IDS]) - set(row.get(QUOTED_IDS) or [])
        if not edited & set(conversation_ids):
            quoting.append(snapshot.reference)
        elif row.get('overlay_merged_from') in conversation_ids:
            # Moved by a server that did not change the id. It belongs to the merged conversation.
            moved.append(snapshot.reference)
        else:
            gone.append(snapshot.reference)
    _write(client, gone, lambda batch, ref: batch.delete(ref))
    _remove_quotes(uid, quoting, conversation_ids, client)
    return {ref.path for ref in [*gone, *moved]}


def release_conversations(uid: str, conversation_ids: list[str], *, client: Any) -> None:
    """Remove the words of deleted conversations that have no transcript corrections."""
    owner = client.collection('users').document(uid)
    for start in range(0, len(conversation_ids), _IDS_PER_QUERY):
        _delete_named(uid, owner, conversation_ids[start : start + _IDS_PER_QUERY], client)


def release_conversation(uid: str, conversation_id: str, *, merged_into: str | None, client: Any) -> None:
    """Remove the words of a deleted conversation, or give its entries to the one it was merged into.

    An entry that edits the conversation is deleted. One that only quotes it loses the quote.
    """
    owner = client.collection('users').document(uid)
    if not merged_into:
        found = _delete_named(uid, owner, [conversation_id], client)
        old = _corrected_entries(uid, owner, conversation_id, found=found, client=client)
        _write(client, old, lambda batch, ref: batch.delete(ref))
        return

    # In the merged conversation an entry can edit one source and quote another. Then it goes with its edit.
    moved = {}
    for snapshot in _named(owner, [conversation_id]):
        row = snapshot.to_dict()
        quoted = set(row.get(QUOTED_IDS) or [])
        edited = _renamed(set(row[CONVERSATION_IDS]) - quoted, conversation_id, merged_into)
        moved[snapshot.reference.path] = (snapshot.reference, edited, _renamed(quoted, conversation_id, merged_into))
    for ref in _corrected_entries(uid, owner, conversation_id, found=set(moved), client=client):
        moved[ref.path] = (ref, {merged_into}, set())

    def give(batch, entry):
        ref, edited, quoted = entry
        quoted = sorted(quoted - edited)
        batch.update(
            ref, {CONVERSATION_IDS: sorted(edited | set(quoted)), QUOTED_IDS: quoted or firestore.DELETE_FIELD}
        )

    _write(client, list(moved.values()), give)
