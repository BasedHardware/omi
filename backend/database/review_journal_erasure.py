"""Edit-journal entries go with the conversation whose words they hold."""

import logging
from typing import Any, Callable, Iterable, Iterator

from google.api_core.exceptions import InvalidArgument
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from database import review_store as store
from database._client import run_transactional
from models.review import ReviewChange

logger = logging.getLogger(__name__)

# Every conversation whose words an entry holds. Line edits without it are found through the corrections document.
CONVERSATION_IDS = 'conversation_ids'
# Those of them that the entry only quotes: it edits something else, such as a word, a person or a task.
QUOTED_IDS = 'quoted_conversation_ids'
# The one of them that the shown excerpt comes from.
EXCERPT_ID = 'excerpt_conversation_id'
_BATCH = 400
_IDS_PER_QUERY = 30


class MergedCardGone(Exception):
    """The merged card disappeared before it took over the entries, and its owner did not delete it."""


def stored_ids(change: ReviewChange, edited: Iterable[str] = ()) -> dict[str, list[str] | str]:
    edited = set(edited)
    quoted = sorted(change.cited_conversation_ids - edited)
    named = sorted(edited | set(quoted))
    return {
        **({CONVERSATION_IDS: named} if named else {}),
        **({QUOTED_IDS: quoted} if quoted else {}),
        **({EXCERPT_ID: change.excerpt_conversation_id} if change.excerpt_conversation_id in named else {}),
    }


def _corrected_entries(uid: str, owner: Any, conversation_id: str, *, found: set[str], client: Any) -> list[Any]:
    """Entries named by the transcript corrections. A merge has already given its entries to the merged conversation."""
    corrections = owner.collection('transcript_corrections').document(conversation_id).get().to_dict()
    try:
        rows = list((store.decode_doc(uid, corrections) or {}).get('source') or [])
    except (AttributeError, TypeError, ValueError) as error:
        _unreadable(error)
        return []
    ids = set()
    for row in rows:
        try:
            ids.add(store.safe_id(str(row['change_id'])))
        except (KeyError, TypeError, ValueError) as error:
            _unreadable(error)
    refs = [owner.collection('review_changes').document(name) for name in sorted(ids)]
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


def _damaged(row: dict) -> bool:
    return not isinstance(row.get(QUOTED_IDS) or [], list)


def _ids(row: dict, field: str) -> set[str]:
    stored = row.get(field) or []
    if not isinstance(stored, list):
        _unreadable(TypeError())
        return set()
    return {name for name in stored if isinstance(name, str)}


def _page(owner: Any, conversation_ids: list[str], after: Any = None, transaction: Any = None) -> list[Any]:
    query = owner.collection('review_changes').where(
        filter=FieldFilter(CONVERSATION_IDS, 'array_contains_any', conversation_ids)
    )
    query = query.select([CONVERSATION_IDS, QUOTED_IDS, EXCERPT_ID, 'overlay_merged_from']).limit(_BATCH)
    if after is not None:
        query = query.start_after(after)
    return list(query.stream(**({'transaction': transaction} if transaction is not None else {})))


def _pages(owner: Any, conversation_ids: list[str], transaction: Any = None) -> Iterator[list[Any]]:
    for start in range(0, len(conversation_ids), _IDS_PER_QUERY):
        ids, page = conversation_ids[start : start + _IDS_PER_QUERY], []
        while True:
            page = _page(owner, ids, page[-1] if page else None, transaction)
            if page:
                yield page
            if len(page) < _BATCH:
                break


def _sorted_out(entries: list[Any], conversation_ids: list[str]) -> tuple[list[Any], list[Any], list[Any]]:
    """The entries that go, that lose a quote, and that belong to a merged conversation now."""
    gone, quoting, moved = [], [], []
    for snapshot in entries:
        row = snapshot.to_dict()
        edited = _ids(row, CONVERSATION_IDS) - _ids(row, QUOTED_IDS)
        if _damaged(row) or not edited & set(conversation_ids):
            quoting.append(snapshot.reference)  # Read in full there, which settles a damaged one.
        elif row.get('overlay_merged_from') in conversation_ids:
            # Moved by a server that did not change the id.
            moved.append(snapshot.reference)
        else:
            gone.append(snapshot.reference)
    return gone, quoting, moved


def _write(client: Any, entries: list[Any], write: Any) -> None:
    for start in range(0, len(entries), _BATCH):
        batch = client.batch()
        for entry in entries[start : start + _BATCH]:
            write(batch, entry)
        batch.commit()


def _edited(content: dict) -> set[str]:
    """The conversations that this entry changed, from its own record of the edit."""
    edits = {edit['document_id'] for edit in content.get('edits') or [] if edit['collection'] == 'conversations'}
    line_edit = (content.get('transcript_overlay') or {}).get('conversation_id')
    return edits | ({line_edit} if line_edit else set())


def _without_quote(uid: str, row: dict, conversation_ids: list[str]) -> dict | None:
    """The entry without what it took from these conversations, or None if it edited one of them.

    Its own edit stays, and so do its Undo and an excerpt from another conversation. Nothing records
    where the words of a reason come from, so they go with any of the quoted conversations.
    """
    content = store.require_doc(uid, {key: row[key] for key in ('change', 'memory_hygiene') if key in row})
    change, gone = content['change'], set(conversation_ids)
    change['reason'] = None
    left_named = _ids(row, CONVERSATION_IDS) - gone
    change['refs'] = [r for r in change.get('refs') or [] if r['type'] != 'conversation' or r['id'] in left_named]
    if change.get('edit_kind') == 'merge_conversations':
        change['after'] = None  # The title of the other conversation.
    if 'memory_hygiene' in content:
        content['memory_hygiene']['edit']['reason'] = ''
    left: dict[str, Any] = {field: firestore.ArrayRemove(conversation_ids) for field in (CONVERSATION_IDS, QUOTED_IDS)}
    if _damaged(row):
        edited, named = _edited(store.require_doc(uid, row)), _ids(row, CONVERSATION_IDS)
        if edited & gone:
            return None
        left = {CONVERSATION_IDS: sorted(named - gone), QUOTED_IDS: sorted(named - gone - edited)}
    if row.get(EXCERPT_ID) is None or row[EXCERPT_ID] in gone:
        change.update(context=None, snippet=None)
        left[EXCERPT_ID] = firestore.DELETE_FIELD
    return {**store.encode_doc(uid, content), **left}


def _remove_quote(transaction: Any, uid: str, snapshot: Any, conversation_ids: list[str]) -> None:
    row = snapshot.to_dict()
    if row is None or not (_damaged(row) or set(conversation_ids) & _ids(row, QUOTED_IDS)):
        return
    try:
        update = _without_quote(uid, row, conversation_ids)
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        # Neither the change list nor Undo can read such an entry, so only its words would stay.
        _unreadable(error)
        update = None
    if update is None:
        transaction.delete(snapshot.reference)
    else:
        transaction.update(snapshot.reference, update)


def _remove_quotes(uid: str, refs: list[Any], conversation_ids: list[str], client: Any) -> None:
    @firestore.transactional
    def commit(transaction, ref):
        _remove_quote(transaction, uid, ref.get(transaction=transaction), conversation_ids)

    for ref in refs:
        commit(client.transaction(), ref)


def _delete_named(
    uid: str, owner: Any, conversation_ids: list[str], client: Any, before_page: Callable[[], None] | None = None
) -> set[str]:
    done = set()
    for page in _pages(owner, conversation_ids):
        if before_page is not None:
            before_page()
        gone, quoting, moved = _sorted_out(page, conversation_ids)
        _write(client, gone, lambda batch, ref: batch.delete(ref))
        _remove_quotes(uid, quoting, conversation_ids, client)
        done |= {ref.path for ref in [*gone, *moved]}
    return done


def release_conversations(
    uid: str, conversation_ids: list[str], *, client: Any, before_page: Callable[[], None] | None = None
) -> None:
    """Remove the words of deleted conversations that have no transcript corrections."""
    _delete_named(uid, client.collection('users').document(uid), conversation_ids, client, before_page)


def delete_with_entries(uid: str, conversations: list[Any], *, client: Any) -> None:
    """Delete these conversations and, in the same commit, their words in the journal.

    While a conversation is there, so are the Undo of its edits and the quotes from it.
    """
    from database import import_removal_jobs
    from database.conversation_batch_purge_jobs import transaction_too_big

    owner = client.collection('users').document(uid)
    ids = [ref.id for ref in conversations]

    @firestore.transactional
    def commit(transaction) -> None:
        entries = {row.reference.path: row for page in _pages(owner, ids, transaction) for row in page}
        gone, quoting, _moved = _sorted_out(list(entries.values()), ids)
        for snapshot in list(client.get_all(quoting, transaction=transaction)) if quoting else ():
            _remove_quote(transaction, uid, snapshot, ids)
        for ref in [*gone, *conversations]:
            transaction.delete(ref)

    try:
        run_transactional(client, commit, transient=True)
    except InvalidArgument as error:
        if not transaction_too_big(error):
            raise
        # Firestore limits a commit by its size, not by the number of its writes.
        if len(conversations) > 1:
            half = len(conversations) // 2
            delete_with_entries(uid, conversations[:half], client=client)
            delete_with_entries(uid, conversations[half:], client=client)
            return
        # Hidden first, so that no visible conversation is without its Undo. The job finishes it if this dies.
        import_removal_jobs.hide(uid, conversations[0], client=client)
        import_removal_jobs.finish(uid, ids[0], client=client)


def has_entries(uid: str, conversation_id: str, *, client: Any) -> bool:
    """Whether entries still name a source of a merge. Its line edits without an id went over with the corrections."""
    return bool(_page(client.collection('users').document(uid), [conversation_id]))


def release_conversation(uid: str, conversation_id: str, *, merged_into: str | None, client: Any) -> None:
    """Remove the words of a deleted conversation, or give its entries to the one it was merged into.

    An entry that edits the conversation is deleted. One that only quotes it loses the quote.
    """
    from database import conversation_tombstones

    owner = client.collection('users').document(uid)
    if not merged_into:
        found = _delete_named(uid, owner, [conversation_id], client)
        old = _corrected_entries(uid, owner, conversation_id, found=found, client=client)
        _write(client, old, lambda batch, ref: batch.delete(ref))
    elif not _give(uid, owner, conversation_id, merged_into, client):
        # The entries hold words of the merged card, so they go with it. The erasure is owed, and waits for a hold.
        if not conversation_tombstones.accept_with_merged_card(uid, conversation_id, merged_into):
            raise MergedCardGone()


def _give(uid: str, owner: Any, conversation_id: str, merged_into: str, client: Any) -> bool:
    """Name the merged card in the entries of its source. False if the card is gone.

    Each commit looks at the card itself, so a deletion comes before it or finds the entries there.
    """
    from database.go_conversation_purge import living_survivor

    def renamed(names: set[str], card: str) -> set[str]:
        return {card if name == conversation_id else name for name in names}

    @firestore.transactional
    def by_id(transaction, after):
        page = _page(owner, [conversation_id], after, transaction)
        if not page:
            return page
        card = living_survivor(transaction, owner, merged_into)
        if card is None:
            return None
        for snapshot in page:
            row = snapshot.to_dict()
            named, quoted = _ids(row, CONVERSATION_IDS), _ids(row, QUOTED_IDS)
            # In the merged conversation an entry can edit one source and quote another. Then it goes with its edit.
            edited = renamed(named - quoted, card.id)
            update: dict[str, Any] = {CONVERSATION_IDS: sorted(renamed(named, card.id))}
            if not _damaged(row):
                update[QUOTED_IDS] = sorted(renamed(quoted, card.id) - edited) or firestore.DELETE_FIELD
            if row.get(EXCERPT_ID) == conversation_id:
                update[EXCERPT_ID] = card.id
            transaction.update(snapshot.reference, update)
        return page

    @firestore.transactional
    def by_correction(transaction, refs):
        card = living_survivor(transaction, owner, merged_into)
        if card is not None:
            for ref in refs:
                transaction.update(ref, {CONVERSATION_IDS: [card.id]})
        return card is not None

    moved, page = set(), None
    while page is None or len(page) == _BATCH:
        page = run_transactional(client, by_id, page[-1] if page else None, transient=True)
        if page is None:
            return False
        moved |= {snapshot.reference.path for snapshot in page}
    old = _corrected_entries(uid, owner, conversation_id, found=moved, client=client)
    for start in range(0, len(old), _BATCH):
        if not run_transactional(client, by_correction, old[start : start + _BATCH], transient=True):
            return False
    return True
