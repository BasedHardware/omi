"""Erase what Review kept of a conversation when the conversation itself is deleted.

A change keeps the text it replaced so that it can be undone. Without its conversation it can no
longer be undone, and that text must not outlive the conversation. Review rows are encrypted, so
the owner's rows are read one by one. An owner without them costs one read per collection and pass.

A row in ``review_erasure_jobs`` owes this erasure from before the conversation goes until it is done.
``reconcile`` finishes what a crash or a legal hold leaves behind.
"""

from __future__ import annotations

import hashlib
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Collection, Iterable, Mapping

from google.api_core.exceptions import FailedPrecondition, NotFound
from google.cloud import firestore

from database import review_store as store
from database.firestore_transaction_retry import run_with_transaction_contention_retry
from database.legal_holds import LegalHoldActive, assert_legal_hold_inactive_transaction
from models.agent_refs import base_ref
from models.review_context import utc_date

logger = logging.getLogger(__name__)

JOBS = 'review_erasure_jobs'
# Later than the end of any request or task that deletes, so ``reconcile`` never runs beside one that still works.
UNFINISHED_AFTER = timedelta(minutes=30)
HOLD_RECHECK = timedelta(hours=1)


def _names(value: Any, ids: Collection[str]) -> bool:
    if isinstance(value, str):
        return base_ref(value).removeprefix('conversations/') in ids
    if isinstance(value, Mapping):
        return any(_names(part, ids) for pair in value.items() for part in pair)
    return isinstance(value, (list, tuple)) and any(_names(part, ids) for part in value)


def _object(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _is_about(row: Mapping[str, Any], ids: Collection[str]) -> bool:
    """The change edited one of these conversations. A merge moves a correction, with its words, to the merged one."""
    overlay = _object(row.get('transcript_overlay'))
    if overlay:
        return overlay.get('conversation_id') in ids
    edits = [_object(edit) for edit in row.get('edits') or []]
    return any(edit.get('collection') == 'conversations' and edit.get('document_id') in ids for edit in edits)


def _quotes(row: Mapping[str, Any], spoken: Mapping[str, datetime | None], until: datetime | None = None) -> bool:
    """The change edited something else and shows words of one of these conversations.

    It does not always name the conversation it quotes, but it keeps the exact time that one started. A merged
    conversation starts at the same time, so after a merge a change written later than ``until`` quotes that one.
    """
    if row.get('transcript_overlay'):
        return False  # It has no quote, and after a merge it only names the conversation it came from.
    change = _object(row.get('change'))
    quoted = {
        utc_date(_object(change.get('context')).get('conversation_date')),
        utc_date(_object(change.get('diff')).get('source_started_at')),
    }
    same_start = (quoted & {utc_date(at) for at in spoken.values()}) - {None}
    written = utc_date(row.get('created_at'))
    if not _names(row, spoken) and not (same_start and not (until and written and written > until)):
        return False
    return _without_quote(row, spoken)['change'] != change  # False once the quote is gone.


def _without_quote(row: Mapping[str, Any], ids: Collection[str]) -> dict[str, Any]:
    """The conversation's id stays: readers hide a change that names a deleted conversation."""
    change = {**_object(row.get('change')), 'context': None, 'reason': None, 'snippet': None}
    change['refs'] = [
        {**ref, 'label': ''} if ref.get('type') == 'conversation' and ref.get('id') in ids else ref
        for ref in map(_object, change.get('refs') or [])
    ]
    diff = {key: value for key, value in _object(change.get('diff')).items() if key not in _QUOTED_IN_DIFF}
    if change.get('edit_kind') == 'merge_conversations':
        change['after'] = None  # The title of the conversation that this one repeats.
        diff.pop('after', None)
    if change.get('diff'):
        change['diff'] = diff
    return {'change': change}


# The rest of a diff is the edited record's own text.
_QUOTED_IN_DIFF = frozenset({'source_title', 'source_started_at', 'context_before', 'context_after'})


def _closed_question(row: Mapping[str, Any]) -> dict[str, Any]:
    closed = {'status': 'resolved', 'resolution': 'source_deleted'} if row.get('status') == 'pending' else {}
    return {'item': {}, 'source': {}, **closed}


def _given_answer(row: Mapping[str, Any]) -> dict[str, Any] | None:
    """A repeated answer needs only its receipt. A question still open can no longer be answered, so it goes."""
    return {'item': {}, 'source': {}} if row.get('state') in {'answered', 'uncertain'} else None


def _found(uid: str, collection: str, wanted: Callable[[dict[str, Any]], bool], client: Any) -> list[Any]:
    found, unreadable = [], 0
    for snapshot in client.collection('users').document(uid).collection(collection).stream():
        try:
            row = store.require_doc(uid, snapshot.to_dict())
        except (AttributeError, KeyError, TypeError, ValueError):
            unreadable += 1  # Nobody can read this row, so it must not stop the owner's delete either.
            continue
        if wanted(row):
            found.append(snapshot.reference)
    if unreadable:
        logger.error('event=review_erasure outcome=unreadable collection=%s count=%d', collection, unreadable)
    return found


def _rewrite(uid: str, ref: Any, patch: Callable[[dict[str, Any]], dict[str, Any] | None], client: Any) -> None:
    """Patch or delete the row as it is now, so an undo or an answer of this moment is kept.

    A merge removes its sources without the account gate, so a hold can land at any time: each row asks for itself.
    """

    @firestore.transactional
    def rewrite(tx):
        assert_legal_hold_inactive_transaction(tx, client, uid=uid)
        row = store.decode_doc(uid, ref.get(transaction=tx).to_dict())
        if not row:
            return
        fields = patch(row)
        if fields is None:
            tx.delete(ref)
        else:
            tx.update(ref, store.encode_doc(uid, fields))

    run_with_transaction_contention_retry(client.transaction, rewrite, operation_name='review_erasure')


def job(uid: str, spoken: Mapping[str, datetime | None], client: Any) -> tuple[Any, dict[str, Any]]:
    """The row that owes the erasure for these conversations, to write no later than the commit that deletes them."""
    ref = client.collection(JOBS).document(hashlib.sha256('\x00'.join([uid, *sorted(spoken)]).encode()).hexdigest())
    conversations = [{'id': cid, 'spoken_at': at} for cid, at in spoken.items()]
    until = _now() + UNFINISHED_AFTER
    return ref, {'uid': uid, 'conversations': conversations, 'due_at': until, 'written_until': until}


def owe(uid: str, conversation_id: str, started: datetime | None, *, firestore_client: Any) -> dict[str, Any]:
    """Owe the erasure and return when the conversation started: a repeated delete no longer finds that in its row."""
    ref, row = job(uid, {conversation_id: started}, firestore_client)
    if started is None and (owed := ref.get().to_dict()):
        row['conversations'] = owed['conversations']
    ref.set(row)
    return _spoken(row)


def _spoken(row: Mapping[str, Any]) -> dict[str, Any]:
    return {known['id']: known['spoken_at'] for known in row['conversations']}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _erase(uid: str, spoken: Mapping[str, datetime | None], client: Any, until: datetime | None = None) -> None:
    """A question holds the whole conversation it was asked about. It closes without its text, so it is not asked again.

    Questions go before the offers made from them.
    """

    def shows(row: Mapping[str, Any]) -> bool:
        return _is_about(row, spoken) or _quotes(row, spoken, until)

    def left_of_change(row: Mapping[str, Any]) -> dict[str, Any] | None:
        return None if _is_about(row, spoken) else _without_quote(row, spoken)

    def asks(row: Mapping[str, Any]) -> bool:
        return _names([row.get('item'), row.get('source')], spoken)

    for collection, wanted, patch in (
        ('review_changes', shows, left_of_change),
        ('review_proposals', asks, _closed_question),
        ('review_answers', asks, _given_answer),
    ):
        found = _found(uid, collection, wanted, client)
        for ref in found:
            _rewrite(uid, ref, patch, client)
        if found:
            logger.info('event=review_erasure outcome=erased collection=%s count=%d', collection, len(found))


def erase_review(
    uid: str, spoken: Mapping[str, datetime | None], *, jobs: Iterable[Any] | None = None, firestore_client: Any
) -> None:
    """Call once the conversations are deleted: no change or question of them can be written from then on.

    ``jobs`` are the rows that owe it, by default the one of ``owe``. An account on hold keeps them, and what they owe.
    So does any failure: ``reconcile`` finishes it, and what the caller still has to erase isn't stopped by it.
    """
    try:
        _erase(uid, spoken, firestore_client)
        for ref in [job(uid, spoken, firestore_client)[0]] if jobs is None else jobs:
            ref.delete()
    except LegalHoldActive:
        logger.warning('event=review_erasure outcome=held')
    except Exception as error:
        logger.error('event=review_erasure outcome=owed error_type=%s', type(error).__name__)


def _deleted(uid: str, row: Mapping[str, Any], client: Any) -> dict[str, Any]:
    """The conversations of a job that are gone, or left as an empty redirect to the one they were merged into.

    A delete that stopped before its commit leaves the others. Whoever repeats it owes them again.
    """
    collection = client.collection('users').document(uid).collection('conversations')
    refs = [collection.document(cid) for cid in _spoken(row)]
    stored = client.get_all(refs, field_paths=['sync_merged_into'])
    here = {row.id for row in stored if row.exists and not (row.to_dict() or {}).get('sync_merged_into')}
    return {cid: at for cid, at in _spoken(row).items() if cid not in here}


def reconcile(limit: int = 20, budget_seconds: float = 20) -> int:
    """Finish the erasures that a crash or a hold left. One that fails waits and does not stop the others."""
    from database._client import get_firestore_client

    client = get_firestore_client()
    due = client.collection(JOBS).where(filter=firestore.FieldFilter('due_at', '<=', _now()))
    completed, started = 0, time.monotonic()
    for snapshot in list(due.order_by('due_at').limit(limit).stream()):
        if time.monotonic() - started >= budget_seconds:
            break
        row = snapshot.to_dict()
        wait = None
        try:
            if spoken := _deleted(row['uid'], row, client):
                _erase(row['uid'], spoken, client, row['written_until'])
        except LegalHoldActive:
            wait = HOLD_RECHECK
        except Exception as error:
            logger.error('event=review_erasure outcome=failed error_type=%s', type(error).__name__)
            wait = UNFINISHED_AFTER
        # A delete of this moment has written the row again. Then it still owes.
        version = client.write_option(last_update_time=snapshot.update_time)
        try:
            if wait is None:
                snapshot.reference.delete(option=version)
                completed += 1
            else:
                snapshot.reference.update({'due_at': _now() + wait}, option=version)
        except (FailedPrecondition, NotFound):
            continue
    return completed
