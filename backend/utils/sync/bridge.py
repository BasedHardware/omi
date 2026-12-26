"""Replayable external bridge effects, always outside assignment transactions.

Ancestry is persisted with the transcript. Donor retraction that collides with
the exclusive destructive-operation gate is deferred onto the revision-fenced
receipt and retried on a later append; original audio and redirect tombstones
are never removed. Copy and checkpoint failures still propagate to the job
retry path. A lineage entry that no longer redirects at its survivor (missing,
hard-deleted, or no longer a tombstone) is terminal: it is counted and logged as
``outcome=source_terminal`` and skipped, never raised into the enrichment resume,
because no writer repairs it and no effect is safe for it. That disposition ships
behind ``SYNC_FINALIZE_TARGET_RECOVERY_ENABLED`` (default on); an explicit off
restores the strict ``source_rejected`` failure.
"""

from __future__ import annotations

import logging
from _thread import LockType
from typing import Callable, NotRequired, TypedDict

from config.conversation_smart_merge import smart_merge_flatten_chain_repair_enabled, smart_merge_flatten_enabled
from config import merge_ancestry, merge_before_processing
from config import sync_operation_snapshot
from config.firestore_read_levers import lever_enabled
from config.sync_bridge_containment import (
    CONTAINMENT_TOLERANCE_SECONDS,
    MODE_OFF,
    MODE_SHADOW,
    contained_donor_merge_enabled,
    contained_donor_merge_mode,
)
from config.sync_finalize import custody_keep_admission, sync_finalize_target_recovery_enabled
from models.finalization_owner import python_owns_finalization
from google.api_core.exceptions import ServiceUnavailable
from prometheus_client import Counter
from utils.conversations.recorded_time import segment_span, segment_span_is_exact
from utils.conversations.smart_merge_policy import user_managed as _policy_user_managed
from database.action_item_refresh import RefreshConversationUnavailable
from database import conversations as conversations_db
from database.firestore_read_origin import read_origin
from database.legal_holds import (
    DestructiveOperationInProgress,
    LegalHoldActive,
    LegalHoldAuthorityUnavailable,
    read_legal_hold,
)
from database.sync_bridges import mark_sync_bridge_cleaned
from utils.conversations.action_item_refresh import transfer_donor
from utils.conversations.merge_conversations import copy_sync_bridge_audio, retract_sync_bridge_source
from utils.metrics import OMI_SYNC_BRIDGE_CONTAINED_DONOR_SHADOW_TOTAL, OMI_SYNC_BRIDGE_RETRACTION_TOTAL
from utils.sync.custody_keep_metrics import record_custody_keep
from utils.observability.fallback import record_fallback
from utils.observability.reasons import (
    ContainedDonorShadowOutcome,
    ReasonFamily,
    SyncBridgeTerminalOutcome,
    reason_label,
)
from utils.sync.assignment import auto_mergeable
from utils.sync.assignment_errors import (
    SyncAssignmentConflict,
    SyncAssignmentConflictReason,
    SyncAssignmentSuperseded,
)
from utils.sync.telemetry import bounded_exception_reason, bounded_exception_type
from utils.sync.fsr_metadata import read_bridge_target, read_metadata
from utils.sync import bridge_pending, capture_deadline, processing_hold
from utils.sync.live_overlap import choose_live_overlap, span_contained
from utils.conversations.fragment_visibility import is_user_curated

logger = logging.getLogger(__name__)

OMI_SYNC_BRIDGE_TERMINAL_TOTAL = Counter(
    'omi_sync_bridge_terminal_total',
    (
        'Sync-bridge donors left terminally unresolved because they no longer redirect at the survivor. '
        'Labels are a closed set: '
        'outcome=missing|not_tombstone|redirect_elsewhere|chain|chain_broken. '
        'The bridge skips them, leaves both rows untouched, and counts them instead of failing the '
        'enrichment resume. Never labeled by uid, conversation id, or content.'
    ),
    ['outcome'],
)

_DEFERRED_RETRACTION_REASONS: dict[type[BaseException], str] = {
    DestructiveOperationInProgress: 'gate_busy',
    LegalHoldActive: 'hold_active',
    LegalHoldAuthorityUnavailable: 'authority_unavailable',
}


class SyncBridgeAssignment(TypedDict):
    id: str
    sync_relevance: str
    sync_merged_from: NotRequired[list[str]]
    private_cloud_sync_enabled: NotRequired[bool]


class SyncSegmentResponse(TypedDict):
    new_memories: set[str]
    updated_memories: set[str]
    _merged: NotRequired[dict[str, str | None]]


def _record_bridge_retraction(outcome: str, reason: str = 'none') -> None:
    try:
        OMI_SYNC_BRIDGE_RETRACTION_TOTAL.labels(outcome=outcome, reason=reason).inc()
    except Exception:
        pass


def _record_bridge_source_terminal(kind: str) -> None:
    """Count one donor that can never redirect at its survivor; never raises."""
    try:
        OMI_SYNC_BRIDGE_TERMINAL_TOTAL.labels(
            outcome=reason_label(ReasonFamily.SYNC_BRIDGE_TERMINAL, kind, SyncBridgeTerminalOutcome)
        ).inc()
    except Exception:
        pass


def _deferred_retraction_reason(error: BaseException) -> str | None:
    for error_type, reason in _DEFERRED_RETRACTION_REASONS.items():
        if isinstance(error, error_type):
            return reason
    return None


def _record_refresh_deferred(reason: str, error: BaseException | None = None) -> None:
    _record_bridge_retraction('deferred', reason)
    logger.warning(
        'event=sync_bridge_refresh outcome=deferred reason=%s exception_type=%s',
        reason,
        bounded_exception_type(error) if error is not None else 'none',
    )
    record_fallback(
        component='sync_dispatch',
        from_mode='retract',
        to_mode='deferred',
        reason='other',
        outcome='degraded',
        log=logger,
    )


def _bridge_source_defect(
    source: dict | None, survivor_id: str, lineage: list[str], load: Callable[[str], dict | None]
) -> str | None:
    """Bounded reason a smart survivor's bridge source does not redirect at it, else ``None``.

    Ordinary sync absorbs leave ancestors redirecting at an intermediate hop of
    the same lineage. With chain repair on, a chain of tombstones that stays in
    the survivor's ``sync_merged_from`` and ends at the survivor is accepted:
    every hop's content already belongs to the survivor, and the next flatten
    re-points the hops. Anything leaving the lineage still conflicts.
    """
    if not source or not source.get('deleted') or not source.get('sync_merged_into'):
        return None
    target = source['sync_merged_into']
    if target == survivor_id:
        return None
    if target not in lineage:
        return 'redirect_elsewhere'
    if not smart_merge_flatten_chain_repair_enabled():
        return 'chain'
    # Same hop shape the flatten planner accepts: a plain sync tombstone that is
    # not user-managed. A hop that is not discarded, has no revision, carries
    # smart-merge state, or is starred or otherwise user-managed stays a
    # conflict, so finalize never cleans up a row the planner would refuse.
    if not merge_ancestry.plain_chain_hop(source) or _policy_user_managed(source):
        return 'chain_broken'
    members = set(lineage)
    for _ in range(len(members)):
        hop = load(target)
        if not hop or not merge_ancestry.plain_chain_hop(hop) or _policy_user_managed(hop):
            return 'chain_broken'
        target = hop['sync_merged_into']
        if target == survivor_id:
            return None
        if target not in members:
            return 'chain_broken'
    return 'chain_broken'


def _record_contained_donor_shadow(outcome: ContainedDonorShadowOutcome) -> None:
    """Count one closed shadow outcome through the reason ratchet; never raises."""
    try:
        OMI_SYNC_BRIDGE_CONTAINED_DONOR_SHADOW_TOTAL.labels(
            outcome=reason_label(ReasonFamily.SYNC_BRIDGE_CONTAINMENT, outcome, ContainedDonorShadowOutcome)
        ).inc()
    except Exception:
        pass


def _shadow_contained_donor(uid: str, source: dict, target_id: str) -> None:
    """Count what the merge would do, then refuse; never assign or emit identity.

    The counter and the log line carry only a closed outcome token. No uid,
    conversation id, transcript text or note content is read into either.

    A target read can raise (transcript decode, list read budget, decryption), so
    the whole body is guarded: a shadow read failure counts ``outcome=error`` and
    refuses, exactly where ``off`` would have returned the donor id.
    """
    try:
        target = conversations_db.get_conversation(uid, target_id)
        if not target or target.get('status') == 'in_progress':
            outcome = ContainedDonorShadowOutcome.OPEN_TARGET
        elif choose_live_overlap([target], source, uid=uid, record_comparison=False) != target_id:
            outcome = ContainedDonorShadowOutcome.NO_OVERLAP
        elif not auto_mergeable(source) or source.get('manual_speaker_assignments'):
            # The transaction refuses a user-managed anchor or a manual speaker
            # receipt before planning the merge. Counting it as would_absorb
            # would overstate the shadow-to-on ramp, so classify it separately.
            outcome = ContainedDonorShadowOutcome.DONOR_INELIGIBLE
        elif segment_span(source) is None or segment_span(target) is None:
            outcome = ContainedDonorShadowOutcome.NO_SEGMENT_SPAN
        elif not segment_span_is_exact(source):
            # The donor carries speech the extent cannot place, so absorbing it
            # would lose that remainder. The predicate refuses it; count the
            # refusal class separately from a genuine partial overlap.
            outcome = ContainedDonorShadowOutcome.UNPLACED_DONOR
        elif span_contained(source, target, tolerance_seconds=CONTAINMENT_TOLERANCE_SECONDS):
            outcome = ContainedDonorShadowOutcome.WOULD_ABSORB
        else:
            outcome = ContainedDonorShadowOutcome.PARTIAL_OVERLAP
    except Exception:
        outcome = ContainedDonorShadowOutcome.ERROR
    _record_contained_donor_shadow(outcome)
    logger.info('event=sync_bridge_contained_donor_shadow outcome=%s', outcome.value)


# One attempt: a failed read is raised, so the caller retries it as an outage.
HOLD_READ_SECONDS = 3


def _custody_keep_admission(uid: str) -> str | None:
    """The admitting entry, after a live legal-hold read. An active hold keeps the refusal.

    A failed read is raised as an outage, which every caller waits out. As a refusal, a notes job would give up
    for good after the third one; as any other error, projection would park the unit.
    """
    admission = custody_keep_admission(uid)
    if admission is None:
        return None
    try:
        hold = read_legal_hold(uid, timeout=HOLD_READ_SECONDS)
    except Exception as error:
        raise ServiceUnavailable('legal hold unreadable') from error
    return admission if hold is None or hold.get('active') is False else None


def _finish_pending_live_bridge(
    uid: str,
    conversation_id: str,
    *,
    require_python_owner: bool = False,
    on_custody_keep: Callable[[], None] | None = None,
) -> str:
    """Retry the ordinary assignment transaction once live recording proof lands.

    A pending hint never authorizes a merge by itself. Re-read both records;
    assignment repeats all identity, privacy, revision and size fences.
    """
    source = conversations_db.get_conversation(uid, conversation_id)
    if not source or source.get('deleted') or not source.get(bridge_pending.FIELD):
        return conversation_id
    if require_python_owner and not python_owns_finalization(source):
        raise processing_hold.finalization_owner_deferral()
    target_id = source[bridge_pending.FIELD].get('target_id')
    if not isinstance(target_id, str) or target_id == conversation_id or is_user_curated(source):
        return conversation_id
    mode = contained_donor_merge_mode()
    processed = merge_before_processing.already_processed(source)
    if processed and mode == MODE_OFF:
        # Pre-change refusal, byte for byte: a processed donor is never absorbed,
        # no span is compared, and the target is not even read.
        return conversation_id
    if processed and mode == MODE_SHADOW:
        _shadow_contained_donor(uid, source, target_id)
        return conversation_id
    target = read_bridge_target(conversations_db, uid, target_id, wait_only=False)
    if target is not None and require_python_owner and not python_owns_finalization(target):
        raise processing_hold.finalization_owner_deferral()
    if not target or target.get('status') == 'in_progress':
        return conversation_id
    if choose_live_overlap([target], source, uid=uid) != target_id:
        return conversation_id
    if processed and not span_contained(source, target, tolerance_seconds=CONTAINMENT_TOLERANCE_SECONDS):
        # A processed donor is absorbed only when the target already covers its
        # whole recorded span. Partial overlap keeps the standalone row.
        return conversation_id
    try:
        # Only the processed-donor exception passes the absorb flag; every other
        # call is the pre-change call, so off never names the absorb path. The
        # irreversible effect is guarded locally by the same parser that selects
        # the mode, so the guard and the parser cannot drift.
        if processed and contained_donor_merge_enabled():
            assigned, _, _ = conversations_db.assign_sync_conversation(
                uid, source, target_id=target_id, absorb_contained_processed_donor=True
            )
        else:
            assigned, _, _ = conversations_db.assign_sync_conversation(uid, source, target_id=target_id)
    except SyncAssignmentSuperseded:
        # User authority owns the pending source row, so the bridge can never
        # fold it into the target. That is terminal for this attempt: keep the
        # source as its own record (the pending marker expires on its own) and
        # never replay the assignment or fail the caller's request.
        logger.debug('event=sync_bridge outcome=superseded reason=pending_live_anchor')
        return conversation_id
    except SyncAssignmentConflict as error:
        # A kept source must not charge the upload it lets through, so only a caller that records
        # that (or has nothing left to charge) may keep. Everyone else retains the refusal.
        may_keep = on_custody_keep is not None and error.subtype == SyncAssignmentConflictReason.V3_CUSTODY
        admission = _custody_keep_admission(uid) if may_keep else None
        if admission is not None and on_custody_keep is not None:
            # Custody refuses to fold this source into the target (any CustodyBlocked
            # reason; most repeat on every retry). Keep the source as its own record, as
            # assignment already does without an explicit target (#28140). The pending
            # marker stays, so a later bridge can still fold it while custody allows.
            on_custody_keep()
            # Counted before the sampled log line: one increment per keep, by admitting entry.
            record_custody_keep(admission)
            logger.info('event=sync_bridge outcome=kept_source reason=v3_custody admission=%s', admission)
            return conversation_id
        if error.subtype != SyncAssignmentConflictReason.CONTAINED_DONOR_NOT_CONTAINED:
            raise
        # The donor grew past the target between this read and the transaction.
        return conversation_id
    donor = conversations_db.get_conversation(uid, conversation_id)
    return assigned['id'] if donor and donor.get('sync_merged_into') == assigned['id'] else conversation_id


@read_origin('job:sync_operation_snapshot')
def finish_sync_bridges(
    uid: str,
    conversation_id: str,
    *,
    audio_source_id: str | None = None,
    silent: bool = False,
    require_python_owner: bool = False,
    on_custody_keep: Callable[[], None] | None = None,
) -> str:
    recovery = sync_finalize_target_recovery_enabled()
    # The legacy hydrated reader can do photo/correction IO after its document
    # snapshot, so only the existing metadata-only path permits this fast path.
    reuse = sync_operation_snapshot.enabled() and lever_enabled('backfill_task_reads', uid)
    visited: set[str] = set()
    while True:
        if conversation_id in visited or len(visited) >= 16:
            raise SyncAssignmentConflict('sync redirect cycle', subtype=SyncAssignmentConflictReason.REDIRECT_CYCLE)
        visited.add(conversation_id)
        row = read_metadata(conversations_db, uid, conversation_id, operation='bridge')
        if not row or (row.get('deleted') and not row.get('sync_merged_into')):
            raise SyncAssignmentSuperseded('sync conversation deleted during bridge')
        if require_python_owner and not python_owns_finalization(row):
            raise processing_hold.finalization_owner_deferral()
        if row.get('sync_merged_into'):
            conversation_id = row['sync_merged_into']
            continue
        if recovery and row.get(bridge_pending.FIELD):
            canonical = _finish_pending_live_bridge(
                uid, conversation_id, require_python_owner=require_python_owner, on_custody_keep=on_custody_keep
            )
            if canonical != conversation_id:
                conversation_id = canonical
                continue
        flatten = smart_merge_flatten_enabled() and (row.get('smart_merge') or {}).get('role') == 'survivor'
        lineage = row.get('sync_merged_from', [])
        sources: dict[str, dict | None] = {}

        def load(source_id: str) -> dict | None:
            if source_id not in sources:
                sources[source_id] = read_metadata(conversations_db, uid, source_id, operation='bridge')
            return sources[source_id]

        redirected = False
        effects_started = False
        for source_id in lineage:
            source = load(source_id)
            kind = _bridge_source_defect(source, conversation_id, lineage, load) if flatten else None
            if not source or not source.get('deleted') or not source.get('sync_merged_into') or kind:
                # The donor no longer redirects at this survivor: it is hard-deleted,
                # its tombstone/redirect was cleared, or a repaired chain left the
                # lineage. Retraction needs the tombstone and late audio copy needs the
                # source row, so there is no safe effect left to run, and no writer
                # repairs this lineage. Raising here escaped enrichment's resume as an
                # unhandled 500 on every append that replayed the bridge (SCA-4336 /
                # error group CKLRpLeLz8KwFA). Record the terminal disposition, leave
                # the row untouched, and still settle the sources that resolve; a later
                # append re-reads this entry, so a donor that does become a tombstone is
                # cleaned up then.
                terminal = kind or ('missing' if not source else 'not_tombstone')
                if not sync_finalize_target_recovery_enabled():
                    # Kill switch: an explicit off restores the pre-SCA-4336 strict
                    # bridge failure for every caller of this helper.
                    logger.warning('event=sync_bridge outcome=source_rejected kind=%s', terminal)
                    raise SyncAssignmentConflict(
                        'sync bridge source missing or not a tombstone',
                        subtype=SyncAssignmentConflictReason.BRIDGE_SOURCE_NOT_TOMBSTONE,
                    )
                _record_bridge_source_terminal(terminal)
                logger.warning(
                    'event=sync_bridge outcome=source_terminal kind=%s uid=%s source_id=%s',
                    terminal,
                    uid,
                    source_id,
                )
                continue
            revision = source['sync_content_revision']
            needs_cleanup = source.get('sync_bridge_cleaned_revision') != revision
            audio_target = conversation_id if row.get('private_cloud_sync_enabled') else None
            needs_copy = audio_target and (
                needs_cleanup or source.get('sync_bridge_audio_target') != audio_target or source_id == audio_source_id
            )
            # Donor task retraction can cancel client reminders. A silent repair
            # preserves that durable cleanup debt for a later normal append.
            cleanup_deferred = bool(silent and needs_cleanup)
            if needs_cleanup and not silent:
                effects_started = True
                _record_bridge_retraction('attempted')
                logger.info('event=sync_bridge outcome=attempted uid=%s source_id=%s', uid, source_id)
                try:
                    try:
                        transfer_donor(uid, source_id, conversation_id)
                    except RefreshConversationUnavailable as error:
                        if not recovery:
                            raise
                        if not error.successor_id:
                            raise SyncAssignmentSuperseded('sync refresh target deleted') from error
                        _record_refresh_deferred('target_redirected', error)
                        conversation_id = error.successor_id
                        redirected = True
                        break
                    except Exception as error:
                        if not recovery:
                            raise
                        # Never retract donor tasks or stamp cleanup after a failed
                        # transfer. Persisted intake can complete; the receipt stays
                        # pending for a later append/reconciliation.
                        _record_refresh_deferred('refresh_failed', error)
                        cleanup_deferred = True
                    if not cleanup_deferred:
                        retract_sync_bridge_source(uid, source_id)
                except SyncAssignmentSuperseded:
                    raise
                except Exception as error:
                    reason = _deferred_retraction_reason(error)
                    if reason is None:
                        _record_bridge_retraction('failed', 'other')
                        logger.error(
                            'event=sync_bridge outcome=failed exception_type=%s reason=%s uid=%s source_id=%s',
                            bounded_exception_type(error),
                            bounded_exception_reason(error),
                            uid,
                            source_id,
                        )
                        raise
                    cleanup_deferred = True
                    _record_bridge_retraction('deferred', reason)
                    logger.info(
                        'event=sync_bridge outcome=deferred reason=%s exception_type=%s uid=%s source_id=%s',
                        reason,
                        bounded_exception_type(error),
                        uid,
                        source_id,
                    )
                    record_fallback(
                        component='sync_dispatch',
                        from_mode='retract',
                        to_mode='deferred',
                        reason='other',
                        outcome='degraded',
                        log=logger,
                    )
            if needs_copy:
                effects_started = True
                # Invalidate an older copy receipt before late audio copying:
                # if copying fails, a retry without this worker's source hint
                # must still see pending audio work.
                if source_id == audio_source_id and source.get('sync_bridge_audio_target') == audio_target:
                    if not mark_sync_bridge_cleaned(uid, source_id, revision, None):
                        raise RuntimeError('sync bridge completion revision changed')
                copy_sync_bridge_audio(uid, source_id, conversation_id)
            if cleanup_deferred:
                continue
            if needs_cleanup or needs_copy:
                effects_started = True
                if not mark_sync_bridge_cleaned(uid, source_id, revision, audio_target):
                    raise RuntimeError('sync bridge completion revision changed')
                if needs_cleanup:
                    _record_bridge_retraction('converged')
                    logger.info('event=sync_bridge outcome=converged uid=%s source_id=%s', uid, source_id)
        if redirected:
            continue
        # Only the no-lineage fast path has no intervening donor reads or
        # effects. Recheck after a lineage traversal, even if cleanup was done,
        # so a redirect during donor reads still updates the returned target.
        if reuse and not effects_started and not lineage:
            current = row
            sync_operation_snapshot.avoided('bridge_no_effect')
        else:
            current = read_metadata(conversations_db, uid, conversation_id, operation='bridge')
        if current is not None and require_python_owner and not python_owns_finalization(current):
            raise processing_hold.finalization_owner_deferral()
        if current and current.get('sync_merged_into'):
            conversation_id = current['sync_merged_into']
            continue
        if not current or current.get('deleted'):
            raise SyncAssignmentSuperseded('sync conversation deleted during bridge')
        return conversation_id


def resume_pending(uid: str, conversation_id: str, row: dict, context: dict | None) -> tuple[str, dict | None]:
    """Wait once for the live target, then let the donor have its own summary.

    None means this callback yielded (or transferred) its obligation. Inside the
    hide window the target's completion wakes it. Past the deadline it keeps
    waiting only while something can still finish the target.
    """
    if not row.get(bridge_pending.FIELD) or is_user_curated(row):
        return conversation_id, row
    canonical = (
        # The upload behind this callback already settled its receipt: nothing is left to charge.
        finish_sync_bridges(uid, conversation_id, require_python_owner=True, on_custody_keep=lambda: None)
        if sync_finalize_target_recovery_enabled()
        else conversation_id
    )
    if canonical != conversation_id:
        if context is not None:
            context['redirect_to'] = canonical
            return canonical, None
        conversation_id = canonical
        current = conversations_db.get_conversation(uid, canonical, include_transcript_decode_status=True)
        if not current or current.get('deleted'):
            return canonical, None
        row = current
    if not row.get(bridge_pending.FIELD):
        return conversation_id, row
    now = bridge_pending.current_time()
    until = row[bridge_pending.FIELD]['expires_at']
    if not bridge_pending.hidden(row, now=now):
        target_id = row[bridge_pending.FIELD]['target_id']
        target = read_bridge_target(conversations_db, uid, target_id, wait_only=True)
        if target is not None and not python_owns_finalization(target):
            raise processing_hold.finalization_owner_deferral()
        if not target or target.get('deleted') or target.get('status') not in ('in_progress', 'processing'):
            return conversation_id, row
        if not capture_deadline.finishing(uid, target_id):
            return conversation_id, row
        until = now + bridge_pending.MAX_WAIT_SECONDS
    if context is not None:
        context.update(defer_reason='pending_live_bridge', defer_until=until)
    return conversation_id, None


def finish_sync_segment(
    uid: str,
    assigned: SyncBridgeAssignment,
    response: SyncSegmentResponse,
    lock: LockType,
    language: str | None,
    *,
    audio_source_id: str | None = None,
) -> None:
    """One completion point, after audio persistence; follow a concurrent bridge."""
    if (
        not assigned.get('sync_merged_from')
        and not assigned.get('private_cloud_sync_enabled')
        and not assigned.get(bridge_pending.FIELD)
    ):
        return
    conversation_id = assigned['id']
    try:
        canonical_id = finish_sync_bridges(uid, conversation_id, audio_source_id=audio_source_id)
    except SyncAssignmentSuperseded as error:
        if not sync_finalize_target_recovery_enabled():
            raise
        # This callback alone runs after intake audio/transcript persistence.
        # Shared batch callers retain the helper's existing supersession signal
        # and their own privacy/receipt settlement contract.
        _record_refresh_deferred('target_unavailable', error)
        canonical_id = None
    if canonical_id != conversation_id:
        with lock:
            response['new_memories'].discard(conversation_id)
            response['updated_memories'].discard(conversation_id)
            if canonical_id is not None:
                response['updated_memories'].add(canonical_id)
            merged = response.setdefault('_merged', {})
            merged.pop(conversation_id, None)
            if canonical_id is not None and assigned['sync_relevance'] == 'keep':
                merged[canonical_id] = language
