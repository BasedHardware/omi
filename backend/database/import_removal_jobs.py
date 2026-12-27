"""The rest of an import removal that one commit cannot take.

An imported conversation with more journal entries than one commit takes is hidden first. The same commit
stores one job here, so that a request that dies later is finished by the periodic erasure pass. There is no
deletion record: removing imports leaves tasks and memories as they are, and what was removed can be imported
again. The job deletes only the row that it hid.
"""

import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from database import review_journal_erasure
from database._client import get_firestore_client, run_transactional
from database.account_deletion_projection_fence import read_account_deletion_projection_fence
from database.legal_holds import LegalHoldActive, assert_account_deletion_permitted

COLLECTION = 'import_removal_jobs'
# On the hidden row: the job that may delete it. A row that was imported again does not have it.
HIDDEN_BY = 'import_removal_job'
# The request itself finishes the removal. The pass looks only after the request's own limit of 600 s.
FIRST_LOOK = timedelta(seconds=900)
LATER_LOOK = timedelta(hours=1)


class _Stopped(Exception):
    """The account is being deleted, or a legal hold keeps its data."""


class _NotOurs(Exception):
    """The row is gone, or it is not the one that this job hid."""


def _job(client: Any, uid: str, conversation_id: str) -> Any:
    return client.collection(COLLECTION).document(hashlib.sha256(f'{uid}\x00{conversation_id}'.encode()).hexdigest())


def _row(client: Any, uid: str, conversation_id: str) -> Any:
    return client.collection('users').document(uid).collection('conversations').document(conversation_id)


def hide(uid: str, conversation: Any, *, client: Any) -> None:
    """Hide the row and owe the rest of its removal, in one commit."""
    job = _job(client, uid, conversation.id)
    batch = client.batch()
    batch.update(conversation, {'deleted': True, HIDDEN_BY: job.id})
    batch.set(job, {'uid': uid, 'conversation_id': conversation.id, 'due_at': datetime.now(timezone.utc) + FIRST_LOOK})
    batch.commit()


def _check(client: Any, uid: str, conversation_id: str, transaction: Any = None) -> None:
    row = _row(client, uid, conversation_id).get(field_paths=[HIDDEN_BY], transaction=transaction)
    if not row.exists or (row.to_dict() or {}).get(HIDDEN_BY) != _job(client, uid, conversation_id).id:
        raise _NotOurs()
    try:
        assert_account_deletion_permitted(uid, firestore_client=client)
    except LegalHoldActive as held:
        raise _Stopped() from held
    if read_account_deletion_projection_fence(uid, db_client=client, transaction=transaction).blocks_projection_writes:
        raise _Stopped()


def finish(uid: str, conversation_id: str, *, client: Any) -> str:
    """Remove the entries and then the row with its job: ``done``, ``not_ours`` or ``stopped``.

    The caller holds the account's deletion gate. Each page of entries is checked again, so an account
    deletion that starts meanwhile gets the rest.
    """
    job = _job(client, uid, conversation_id)

    @firestore.transactional
    def last(transaction) -> None:
        _check(client, uid, conversation_id, transaction)
        transaction.delete(_row(client, uid, conversation_id))
        transaction.delete(job)

    try:
        review_journal_erasure.release_conversations(
            uid, [conversation_id], client=client, before_page=lambda: _check(client, uid, conversation_id)
        )
        run_transactional(client, last, transient=True)
    except _Stopped:
        return 'stopped'
    except _NotOurs:
        job.delete()
        return 'not_ours'
    return 'done'


def still_hidden(uid: str, conversation_id: str, *, client: Any) -> bool:
    """Whether there is something left to remove. Otherwise the job goes, also after an account deletion."""
    try:
        _check(client, uid, conversation_id)
    except _NotOurs:
        _job(client, uid, conversation_id).delete()
        return False
    except _Stopped:
        pass
    return True


def due(*, limit: int, client: Any = None, now: datetime | None = None) -> list[Any]:
    client = client if client is not None else get_firestore_client()
    query = client.collection(COLLECTION).where(filter=FieldFilter('due_at', '<=', now or datetime.now(timezone.utc)))
    return list(query.order_by('due_at').limit(limit).stream())


def look_later(job: Any) -> None:
    job.reference.update({'due_at': datetime.now(timezone.utc) + LATER_LOOK})
