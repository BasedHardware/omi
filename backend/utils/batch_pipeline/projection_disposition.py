"""No-text dispositions share the ordinary transactional projection fences."""

import logging

from database.batch_pipeline_projection_protocol import DeletedTargetRefused, ProjectionReplay
from utils.observability.fallback import record_fallback
from utils.batch_pipeline.projection_hold_observability import HoldReason, log_projection_hold
from utils.batch_pipeline.projection_hold_policy import log_conflict_hold, quarantines_assignment_conflict
from utils.sync.assignment_errors import SyncAssignmentConflict, bounded_sync_assignment_subtype

logger = logging.getLogger(__name__)


def mirror_assignment(store, session):
    # Assignment writes the watermark outside Store.run. Shadow refresh is
    # idempotent and advisory; never replace the authoritative receipt outcome.
    try:
        mirror = getattr(store, 'mirror_assignment', None)
        if mirror is not None:
            mirror(session)
    except Exception:
        logger.warning('event=jobstore_shadow op=refresh outcome=hook_error site=projection_assignment')


def persist_disposition(
    session,
    *,
    quarantined=False,
    privacy_deleted=False,
    hold_reason: HoldReason = 'ambiguous_generation',
    conflict_subtype: str | None = None,
):
    # Recheck binding, ledger ownership, predecessor and privacy after planning.
    # A competing assignment receipt wins; never replace it with a no-op.
    if quarantined:
        # Stored on the held receipt (closed tokens only) so holds can be told apart.
        session.hold_reason = hold_reason
        session.hold_conflict_subtype = (
            bounded_sync_assignment_subtype(conflict_subtype) if conflict_subtype is not None else None
        )
    try:
        if privacy_deleted:
            receipt = session.persist_empty(superseded=True, privacy_deleted=True)
        else:
            receipt = session.persist_empty(quarantined=True) if quarantined else session.persist_empty(superseded=True)
    except ProjectionReplay as replay:
        return replay.receipt
    if privacy_deleted and receipt.get('disposition') == 'source_deleted':
        logger.info('event=batch_projection action=assignment outcome=source_deleted')
    elif privacy_deleted:
        logger.info(
            'event=batch_projection action=assignment outcome=privacy_terminal fence_reason=conversation_deleted'
        )
    elif quarantined:
        log_projection_hold(hold_reason)
        logger.warning('event=batch_projection action=assignment outcome=ambiguous_generation_quarantined')
        record_fallback(component='sync_dispatch', from_mode='none', to_mode='none', reason='other', outcome='degraded')
    else:
        logger.info('event=batch_projection action=assignment outcome=superseded')
    return receipt


def hold_conflict(session, error, job, now):
    """Hold a conflict the lane no longer retries, storing its subtype; re-raise one it still retries."""
    if not quarantines_assignment_conflict(error, job, now=now):
        raise error
    receipt = persist_disposition(session, quarantined=True, hold_reason='conflict', conflict_subtype=error.subtype)
    if receipt.get('state') == 'quarantined':
        log_conflict_hold(error)
    return receipt


def head_hold(error: BaseException) -> dict:
    """The stored reason of a held chain head: any assignment conflict that reaches ``_hold_failing_head`` stores
    ``conflict`` and its subtype, a writer wait that ran out its bound and an immediately held subtype (such as
    ``record_target_discarded``, which release ignores) alike; anything else is ``poison_head``. Release takes back
    only a live-target subtype."""
    if isinstance(error, SyncAssignmentConflict):
        return {'hold_reason': 'conflict', 'conflict_subtype': error.subtype}
    return {'hold_reason': 'poison_head'}


def settle_deleted(session, error):
    """The no-text deletion disposition for a ``conversation_deleted`` refusal.

    When no input of the row is deleted, the refusing conversation was an output; the
    refusal carries it, and the row's part count, so the head park can recheck that deletion (#28140).
    """
    try:
        return persist_disposition(session, privacy_deleted=True)
    except DeletedTargetRefused as refused:
        refused.conversation_id = error.conversation_id
        refused.part_count = getattr(session, 'part_count', 1)
        raise
