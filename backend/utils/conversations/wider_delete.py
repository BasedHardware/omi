"""A repeated delete that covers more than the one on record, also when the conversation itself is gone."""

from __future__ import annotations

import logging

from config.conversation_purge_switches import review_history_enabled
from database import conversation_batch_purge_jobs as jobs, legal_holds, review_history, review_store, rpc_deadline
from database import conversation_tombstones as tombstones
from database.conversation_tombstones import DeleteScope
from database.legal_holds import LegalHoldActive
from database.merged_sources import erased_with, merged_from
from utils.conversations.deletion_batch_purge import accepts_conversation_deletes, settle_interrupted_delete
from utils.other.account_gate_http import account_gate_busy_http_exception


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


logger = logging.getLogger(__name__)


def _advance_history(uid: str, conversation_id: str, scope: DeleteScope, *, runner=False, replay=False) -> bool:
    """True when the erasure still owes a pass. Keep each scope's cursor on its own job."""
    if not review_history_enabled():
        return False
    rpc_deadline.bind_firestore_client(review_store.client())
    job = jobs.erasure_job_ref(tombstones.db, uid, conversation_id, collection=scope.collection)
    with rpc_deadline.rpc_deadline(rpc_deadline.now() + 0.25):
        mark = tombstones.deletion_of(tombstones.db, uid, conversation_id)
        observed = job.get().to_dict() or {}
        if not tombstones.covers_history(mark, conversation_id, scope, observed):
            if replay or (mark is None and not observed) or (mark or {}).get('review_history_excluded'):
                # Excluded sources follow a verified claim on the surviving conversation.
                return False
            # A legacy audio-only arm can settle its own revision. It grants no Review authority.
            if (
                not runner
                and mark
                and mark.get('conversation_id') == conversation_id
                and tombstones.DELETE_SCOPE not in mark
                and observed.get('audio_purge_revision')
                and not observed.get('review_history_cursor')
            ):
                return False
            logger.warning('event=review_history_cleanup outcome=undecided_scope')
            raise tombstones.SourcesUndecided(conversation_id)
    if replay and observed and (scope is DeleteScope.EVERYTHING or observed.get('retract_memories') is True):
        # A concurrent request or worker owns this job and its settlement.
        return bool(observed.get('review_history_cursor'))
    prior = observed.get('review_history_cursor')
    cursor = dict(prior or {})
    try:
        review_history.clear(
            uid,
            {conversation_id},
            cursor=cursor,
            runner=runner,
            replay=replay,
            job=job if observed else None,
            transfers=observed.get('review_history_transfers', ()),
        )
    except review_history.ContinueHistory:
        logger.info('event=review_history_cleanup outcome=continued')
    except (
        legal_holds.LegalHoldActive,
        legal_holds.DestructiveGateTakeover,
        legal_holds.LegalHoldAuthorityUnavailable,
    ):
        raise
    except Exception as error:
        logger.warning('event=review_history_cleanup outcome=retry error=%s', type(error).__name__)
    else:
        if not prior:
            return False
        cursor = None
    try:
        tombstones.save_history_cursor(uid, conversation_id, scope, cursor, observed=observed)
    except Exception as error:
        raise tombstones.SourcesUndecided(conversation_id) from error
    return cursor is not None


def scheduled(uid: str, conversation_id: str, scope: DeleteScope, voices=False) -> bool:
    """An accepted cascade may still have a hidden parent. Its job owns the cleanup."""
    if not review_history_enabled():
        return False
    try:
        mark = tombstones.deletion_of(tombstones.db, uid, conversation_id)
        job = jobs.erasure_job_ref(tombstones.db, uid, conversation_id, collection=scope.collection)
        owed = job.get().to_dict() or {}
        return bool(
            owed
            and not owed.get('recording_cut_owed')
            and (scope is DeleteScope.EVERYTHING or owed.get('retract_memories') is True)
            and tombstones.covers_history(mark, conversation_id, scope, owed)
            and (not voices or (mark or {}).get(tombstones.ERASES_VOICE_SAMPLES) is True)
        )
    except Exception as error:
        raise account_gate_busy_http_exception() from error


def finish_history(uid: str, conversation_id: str, scope: DeleteScope) -> bool:
    """Continue Review history for a repeated delete."""
    try:
        return _advance_history(uid, conversation_id, scope, replay=True)
    except Exception as error:
        if scheduled(uid, conversation_id, scope):
            return True
        logger.warning('event=review_history_cleanup outcome=retry_replay error=%s', type(error).__name__)
        raise account_gate_busy_http_exception() from error


def run_history(uid: str, conversation_id: str, scope: DeleteScope) -> None:
    """An erasure runner already holds the memory deletion gate."""
    with rpc_deadline.rpc_deadline(rpc_deadline.now() + 5.0):
        _advance_history(uid, conversation_id, scope, runner=True)


def history_complete(uid: str, conversation_id: str, scope: DeleteScope = DeleteScope.EVERYTHING) -> bool:
    """Only settle the original obligation after a complete, gated pass."""
    if not review_history_enabled():
        return True
    try:
        return not _advance_history(uid, conversation_id, scope)
    except Exception as error:
        logger.warning('event=review_history_cleanup outcome=deferred error=%s', type(error).__name__)
        return False


def _settle_developer(uid: str, conversation_id: str) -> None:
    scope = DeleteScope.WITH_MEMORIES
    if history_complete(uid, conversation_id, scope):
        settle_interrupted_delete(uid, conversation_id, scope)


def finish_developer_history(uid: str, conversation_id: str, background_tasks) -> None:
    """Keep the with-memories job until both the primary delete and Review pass finish."""
    if background_tasks is not None and accepts_conversation_deletes():
        background_tasks.add_task(_settle_developer, uid, conversation_id)
    elif accepts_conversation_deletes():
        _settle_developer(uid, conversation_id)
    elif not history_complete(uid, conversation_id, DeleteScope.WITH_MEMORIES):
        raise account_gate_busy_http_exception()
