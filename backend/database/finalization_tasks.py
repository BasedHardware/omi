"""Consume the first task capture owed by a completed conversation."""

from typing import Any, cast

from database._client import get_firestore_client
from database.action_item_refresh import Rewrite, stage_rewrite
from database.ports.base import SpaceTx
from database.space_store import FirestoreSpaceStore, FirestoreSpaceTx

PENDING_JOB = 'task_capture_pending_job_id'
CAPTURE_OWNER = 'task_capture_owner_job_id'


def commit_capture(
    uid: str, conversation_id: str, job_id: str, items: list[dict[str, Any]], *, firestore_client: Any = None
) -> Rewrite:
    """Write tasks and consume the notes' marker in one commit, even for an empty result.

    Task existence cannot serve as a receipt. A user can remove every task between
    this commit and a retry of the remaining fanout. A conversation finished a second
    time already has tasks, so this is the same rewrite as any other.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user = client.collection('users').document(uid)
    ref = user.collection('conversations').document(conversation_id)

    def write(tx: SpaceTx) -> Rewrite:
        transaction = cast(FirestoreSpaceTx, tx).transaction
        snapshot = ref.get(transaction=transaction)
        row: dict[str, Any] = snapshot.to_dict() or {}
        if (
            row.get(PENDING_JOB) != job_id
            or row.get('finalization_job_id') != job_id
            or row.get('deleted')
            or row.get('discarded')
        ):
            return Rewrite()
        return stage_rewrite(tx, user, snapshot, items, {PENDING_JOB: None})

    return FirestoreSpaceStore(uid, firestore_client=client).run(write)
