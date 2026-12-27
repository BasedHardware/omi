"""Erase what Review kept of a conversation when the conversation itself is deleted.

A change keeps the text it replaced so that it can be undone. Without its conversation it can no
longer be undone, and that text must not outlive the conversation. Review rows are encrypted, so
the owner's rows are read one by one. An owner without them costs one read per collection and pass.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Callable, Collection, Mapping

from google.cloud import firestore

from database import review_store as store
from database.firestore_transaction_retry import run_with_transaction_contention_retry
from database.legal_holds import LegalHoldActive, assert_account_deletion_permitted
from models.agent_refs import base_ref

logger = logging.getLogger(__name__)


def _names(value: Any, ids: Collection[str]) -> bool:
    if isinstance(value, str):
        return base_ref(value).removeprefix('conversations/') in ids
    if isinstance(value, Mapping):
        return any(_names(part, ids) for pair in value.items() for part in pair)
    return isinstance(value, (list, tuple)) and any(_names(part, ids) for part in value)


def _is_about(row: Mapping[str, Any], ids: Collection[str]) -> bool:
    """The change edited one of these conversations. A merge moves a correction, with its words, to the merged one."""
    overlay = row.get('transcript_overlay')
    if overlay:
        return overlay.get('conversation_id') in ids
    return any(
        edit.get('collection') == 'conversations' and edit.get('document_id') in ids for edit in row.get('edits') or []
    )


def _quotes(row: Mapping[str, Any], spoken: Mapping[str, datetime | None]) -> bool:
    """The change edited something else and shows words of one of these conversations.

    It does not always name the conversation it quotes, but it keeps the exact time that one started.
    """
    if row.get('transcript_overlay'):
        return False  # It has no quote, and after a merge it only names the conversation it came from.
    quoted_at = (row['change'].get('context') or {}).get('conversation_date')
    if not _names(row, spoken) and (quoted_at is None or quoted_at not in spoken.values()):
        return False
    return _without_quote(row, spoken)['change'] != row['change']  # False once the quote is gone.


def _without_quote(row: Mapping[str, Any], ids: Collection[str]) -> dict[str, Any]:
    """The conversation's id stays: readers hide a change that names a deleted conversation."""
    change = {**row['change'], 'context': None, 'reason': None, 'snippet': None}
    change['refs'] = [
        {**ref, 'label': ''} if ref['type'] == 'conversation' and ref['id'] in ids else ref
        for ref in change.get('refs') or []
    ]
    if change.get('edit_kind') == 'merge_conversations':
        change['after'] = None  # The title of the conversation that this one repeats.
    return {'change': change}


def _closed_question(row: Mapping[str, Any]) -> dict[str, Any]:
    closed = {'status': 'resolved', 'resolution': 'source_deleted'} if row.get('status') == 'pending' else {}
    return {'item': {}, 'source': {}, **closed}


def _given_answer(row: Mapping[str, Any]) -> dict[str, Any] | None:
    """A repeated answer needs only its receipt. A question still open can no longer be answered, so it goes."""
    return {'item': {}, 'source': {}} if row.get('state') in {'answered', 'uncertain'} else None


def _found(uid: str, collection: str, wanted: Callable[[dict[str, Any]], bool], client: Any) -> list[Any]:
    """The rows to erase. A merge deletes its sources without a hold check, so a held account keeps them all."""
    found, unreadable = [], 0
    for snapshot in client.collection('users').document(uid).collection(collection).stream():
        try:
            if wanted(store.require_doc(uid, snapshot.to_dict())):
                found.append(snapshot.reference)
        except (AttributeError, KeyError, TypeError, ValueError):
            unreadable += 1  # Nobody can read this row, so it must not stop the owner's delete either.
    if unreadable:
        logger.error('event=review_erasure outcome=unreadable collection=%s count=%d', collection, unreadable)
    if not found:
        return []
    try:
        assert_account_deletion_permitted(uid)
    except LegalHoldActive:
        logger.warning('event=review_erasure outcome=held collection=%s count=%d', collection, len(found))
        return []
    logger.info('event=review_erasure outcome=erased collection=%s count=%d', collection, len(found))
    return found


def _rewrite(uid: str, ref: Any, patch: Callable[[dict[str, Any]], dict[str, Any] | None], client: Any) -> None:
    """Patch or delete the row as it is now, so an undo or an answer of this moment is kept."""

    @firestore.transactional
    def rewrite(tx):
        row = store.decode_doc(uid, ref.get(transaction=tx).to_dict())
        if not row:
            return
        fields = patch(row)
        if fields is None:
            tx.delete(ref)
        else:
            tx.update(ref, store.encode_doc(uid, fields))

    run_with_transaction_contention_retry(client.transaction, rewrite, operation_name='review_erasure')


def erase_quotes(uid: str, spoken: Mapping[str, datetime | None], *, firestore_client: Any) -> None:
    """``spoken`` is when each conversation started. Call before they are deleted: a retry after that no longer knows."""
    for ref in _found(uid, 'review_changes', lambda row: _quotes(row, spoken), firestore_client):
        _rewrite(uid, ref, lambda row: _without_quote(row, spoken), firestore_client)


def erase_review(uid: str, spoken: Mapping[str, datetime | None], *, firestore_client: Any) -> None:
    """Call after the conversations are deleted too: no change or question of them can be written from then on.

    A question holds the whole conversation it was asked about. It closes without its text, so it is
    not asked again. Questions go before the offers made from them, or an offer could still copy one.
    """

    def shows(row: Mapping[str, Any]) -> bool:
        return _is_about(row, spoken) or _quotes(row, spoken)

    def left_of_change(row: Mapping[str, Any]) -> dict[str, Any] | None:
        return None if _is_about(row, spoken) else _without_quote(row, spoken)

    def asks(row: Mapping[str, Any]) -> bool:
        return _names([row.get('item'), row.get('source')], spoken)

    for collection, wanted, patch in (
        ('review_changes', shows, left_of_change),
        ('review_proposals', asks, _closed_question),
        ('review_answers', asks, _given_answer),
    ):
        for ref in _found(uid, collection, wanted, firestore_client):
            _rewrite(uid, ref, patch, firestore_client)
