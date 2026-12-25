"""Consume the first task capture owed by a completed conversation."""

from typing import Any, cast

from database._client import get_firestore_client
from database.action_item_refresh_policy import RECEIPT, enrolled
from database.ports.action_items import ActionItemDraft
from database.ports.base import SpaceTx
from database.space_store import FirestoreSpaceStore, FirestoreSpaceTx

PENDING_JOB = 'task_capture_pending_job_id'
CAPTURE_OWNER = 'task_capture_owner_job_id'


def commit_capture(
    uid: str, conversation_id: str, job_id: str, items: list[dict[str, Any]], *, firestore_client: Any = None
) -> list[str]:
    """Create tasks and consume the notes' marker in one commit, even for an empty result.

    Task existence cannot serve as a receipt. A user can remove every task between
    this commit and a retry of the remaining fanout.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid).collection('conversations').document(conversation_id)

    def write(tx: SpaceTx) -> list[str]:
        transaction = cast(FirestoreSpaceTx, tx).transaction
        row: dict[str, Any] = ref.get(transaction=transaction).to_dict() or {}
        if (
            row.get(PENDING_JOB) != job_id
            or row.get('finalization_job_id') != job_id
            or row.get('deleted')
            or row.get('discarded')
        ):
            return []
        control = client.collection('users').document(uid).collection('task_intelligence_control').document('state')
        generation = int((control.get(transaction=transaction).to_dict() or {}).get('account_generation', 0))
        ids = tx.action_items.create_batch([ActionItemDraft(data=item) for item in items])
        # Later notes must know these tasks even after a person rewords or deletes them.
        receipt = enrolled(row.get(RECEIPT) or {}, generation, dict(zip(ids, items))) if ids else None
        transaction.update(ref, {PENDING_JOB: None, **({RECEIPT: receipt} if receipt else {})})
        return ids

    return FirestoreSpaceStore(uid, firestore_client=client).run(write)
