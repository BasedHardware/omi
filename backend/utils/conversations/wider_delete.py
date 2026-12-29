"""A repeated delete that covers more than the one on record, also when the conversation itself is gone."""

from __future__ import annotations

from database import conversation_tombstones as tombstones
from database.conversation_tombstones import DeleteScope
from database.legal_holds import LegalHoldActive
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
