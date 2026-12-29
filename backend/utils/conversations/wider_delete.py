"""A repeated delete that covers more than the one on record, also when the conversation itself is gone."""

from __future__ import annotations

from database import conversation_tombstones as tombstones, review_history
from database.conversation_tombstones import DeleteScope
from database.legal_holds import LegalHoldActive, destructive_gate_active
from database.merged_sources import erased_with, merged_from


def _went_with(uid: str, conversation_id: str) -> list[str]:
    """The sources that were deleted with the conversation: by the delete itself, or by a merge that ended after it."""
    return list(dict.fromkeys([*erased_with(uid, conversation_id), *merged_from(uid, conversation_id)]))


def adds(uid: str, conversation_id: str, scope: DeleteScope) -> bool:
    """Whether this delete still has something to add, to the conversation or to a source that went with it."""
    if tombstones.adds_to_delete(uid, conversation_id, scope):
        return True
    return any(tombstones.adds_to_delete(uid, source, scope) for source in _went_with(uid, conversation_id))


def accept(uid: str, conversation_id: str, scope: DeleteScope) -> None:
    """Widen the record and owe the erasure, in one commit. Under a legal hold it waits for the release."""
    try:
        tombstones.accept_deletion(uid, conversation_id, owes=scope)
    except LegalHoldActive:
        tombstones.accept_deletion(uid, conversation_id, owes=scope, legal_hold_deferred=True)


def accept_sources(uid: str, conversation_id: str, scope: DeleteScope) -> None:
    """The sources that were deleted with this conversation follow it.

    Call it after the conversation's own record is wider. A merge that deletes them later reads that one.
    A source that a living conversation uses is left out. The others follow, and the delete is not finished.
    """
    in_use = False
    for source in _went_with(uid, conversation_id):
        if tombstones.adds_to_delete(uid, source, scope):
            try:
                accept(uid, source, scope)
            except tombstones.RecordingInUse:
                in_use = True
    if in_use:
        raise tombstones.SourcesUndecided(conversation_id)


def clear_history_and_get_scope(uid: str, conversation_id: str, sources: list[str]) -> DeleteScope | None:
    """Use only sources claimed by this delete, including an interrupted attempt."""
    cascade = destructive_gate_active(uid, kind='explicit_memory_deletion')
    if not sources and not cascade:
        return None
    scope = tombstones.owner_scope(uid, conversation_id, firestore_client=tombstones.db)
    if cascade and scope in (DeleteScope.EVERYTHING, DeleteScope.WITH_MEMORIES):
        review_history.clear(uid, {conversation_id, *sources, *erased_with(uid, conversation_id)})
    return scope


def finish_history(uid: str, conversation_id: str, scope: DeleteScope) -> bool:
    """A replay with no parent may still cover Review receipts. Merge redirects are never deletes."""
    if tombstones.deletion_of(tombstones.db, uid, conversation_id) is None:
        return False
    try:
        return bool(review_history.clear(uid, {conversation_id, *erased_with(uid, conversation_id)}))
    except LegalHoldActive:
        accept(uid, conversation_id, scope)
        return True
