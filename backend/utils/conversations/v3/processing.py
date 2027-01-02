"""Fenced v3 reprocess/merge lifecycle; explicit Retry always owns its copied window."""

import logging
from datetime import datetime, timedelta, timezone
from time import monotonic

from google.api_core.exceptions import NotFound

from database import conversations_v3_fence as fence, conversations_v3_leases as leases
from database.conversation_revisions import SyncConversationPersistenceFenced
from database.conversations_v3_fence import ProcessingPersistenceFenced
from database import conversations_v3_processing as writers
from database import recording_writes
from models.finalization_owner import FinalizationOwnedElsewhere
from utils.conversations.media_disclosure import PIECE_DELETED
from utils.conversations.processing_retry import ProcessingNotCompleted
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.conversations.summary_delivery import present
from utils.conversations.v3 import Conflict, models, policy
from utils.conversations.v3.triggers import enqueue, enqueue_memory
from utils.llm.notes_observability import notes_stage
from utils.other.request_deadline import RequestDeadlineExceeded
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)


def _not_completed_stage(persisted) -> str:
    """The bounded point that stopped completion, for the one refusal line."""
    decline = fence.persistence_declined()
    if decline is not None:
        return decline.reason
    if not persisted or not persisted[-1]:
        return 'summary_not_persisted'
    return 'status_not_completed'


def _not_completed(persisted, elapsed_seconds: float) -> ProcessingNotCompleted:
    stage = _not_completed_stage(persisted)
    lane = notes_stage()
    logger.warning(
        'event=v3_processing_not_completed stage=%s notes_stage=%s elapsed_seconds=%.3f',
        stage,
        lane,
        elapsed_seconds,
    )
    return ProcessingNotCompleted(stage, elapsed_seconds=elapsed_seconds, notes_stage=lane)


def settle_deleted_text(uid, row, token):
    """Settle a card whose text holds a deleted piece: no notes, and nothing to retry.

    The settle is refused when other text landed meanwhile, which still owes its own notes.
    """
    # Imported here: lifecycle also calls this package at intake.
    from utils.conversations import lifecycle

    try:
        lifecycle.complete(uid, row['id'])
    except NotFound:
        return  # The owner deleted the whole card meanwhile.
    content_hash = writers.processing_hash(row)
    writers.settle_processing(
        uid, row['id'], token, row.get('sync_content_revision'), None, skipped=True, content_hash=content_hash
    )


def run_external(fn, uid, language, conversation, *args, **kwargs):
    started = monotonic()
    token = leases.acquire(uid, 'summary-' + conversation.id)
    if not token:
        raise ProcessingNotCompleted('summary_busy', elapsed_seconds=monotonic() - started)
    row = conversation.model_dump()
    if getattr(conversation, 'v3_quiet_repair', False) is True:
        row['v3_quiet_repair'] = True
    revision, content_hash = row.get('sync_content_revision'), writers.processing_hash(row)
    backfilled = bool(row.get('backfilled'))
    backfill_prior: dict | None = {} if backfilled else None
    persisted = []
    armed = quiet = False
    observer = kwargs.pop('persistence_observer', None)

    def observed(current):
        persisted.append(current)
        if observer:
            observer(current)

    try:
        retry = policy.explicit_retry(row, kwargs.get('trigger'))
        # A merge that starts with a desktop row can wait, deferred, for the owner to open it.
        requested = kwargs.get('trigger') in (ProcessingTrigger.MERGE, ProcessingTrigger.FIRST_OPEN) or (
            retry and not kwargs.get('automatic_retry')
        )
        with leases.keepalive(uid, 'summary-' + conversation.id, token), fence.writer(
            uid, conversation.id, token, requested
        ):
            outcome = writers.begin_processing(uid, row, token, force=retry, backfill_prior=backfill_prior)
            if outcome is not True:
                # A locked row is owned elsewhere and an exhausted row is already terminal: both are
                # settled no-ops, so the outbox acknowledges them instead of looping on a 500.
                if conversation.is_locked or outcome is writers.TERMINAL:
                    return conversation
                raise RuntimeError('v3_processing_unavailable')
            conversation.tile_state = 'writing'
            conversation.summary_retryable = False
            try:
                with models.notes_mode(uid, foreground=retry, backfilled=backfilled):
                    result = fn(uid, language, conversation, *args, persistence_observer=observed, **kwargs)
                if not persisted or not persisted[-1] or getattr(result.status, 'value', result.status) != 'completed':
                    raise _not_completed(persisted, monotonic() - started)
                # The custom-STT budget stop stores the transcript only: no notes, and coverage stays open.
                transcript_only = bool(row.get('uses_custom_stt')) and not present(result.structured)
            except (models.BackfillNotesDeletionBlocked, models.BackfillNotesAdmissionTimeout):
                if backfill_prior is not None:
                    writers.park_backfill_processing(uid, conversation.id, token, backfill_prior)
                raise
            except (FinalizationOwnedElsewhere, recording_writes.SourceChanged, SyncConversationPersistenceFenced):
                raise
            except Exception as error:
                if isinstance(error, RequestDeadlineExceeded) and persisted and persisted[-1]:
                    # The canonical summary is already committed. Settle that
                    # write as successful, but preserve the request's retryable
                    # timeout for the caller if post-commit work missed its budget.
                    try:
                        armed = writers.settle_processing(
                            uid,
                            conversation.id,
                            token,
                            revision,
                            conversation.finished_at,
                            notes=True,
                            content_hash=content_hash,
                        )
                        quiet = fence.persisted_quietly()
                    except Conflict as settle_error:
                        raise error from settle_error
                    raise
                try:
                    if isinstance(error, ProcessingPersistenceFenced) and str(error) == PIECE_DELETED:
                        settle_deleted_text(uid, row, token)
                    else:
                        writers.fail_processing(uid, conversation.id, token, revision, content_hash=content_hash)
                except Conflict as settle_error:
                    if isinstance(
                        error, (ProcessingNotCompleted, ProcessingPersistenceFenced, RequestDeadlineExceeded)
                    ):
                        raise error from settle_error
                    raise
                raise
            try:
                armed = writers.settle_processing(
                    uid,
                    conversation.id,
                    token,
                    revision,
                    None if transcript_only else conversation.finished_at,
                    notes=not transcript_only,
                    content_hash=content_hash,
                )
                quiet = fence.persisted_quietly()
            except Conflict as error:
                if str(error) != 'processing_source_changed':
                    raise
                raise ProcessingNotCompleted(
                    'processing_source_changed', elapsed_seconds=monotonic() - started, notes_stage=notes_stage()
                ) from error
            result.tile_state = 'done'
            if not result.home_hidden and result.structured.title:
                result.title_locked = True
            result.summary_retryable = False
            return result
    finally:
        leases.release(uid, 'summary-' + conversation.id, token)
        if quiet:
            # Quiet notes leave their memories to the memory stage, as in the builder's drain.
            try:
                enqueue_memory(uid)
            except Exception as error:
                logger.warning('event=v3_quiet_memory outcome=wake_error exception_type=%s', type(error).__name__)
        if armed:
            # Retry/reprocess settles outside the builder's drain: wake the owner so the drain delivers
            # the conversation-created fanout. A lost wake waits for the owner's next reconcile.
            try:
                enqueue(uid, source='processing_retry', at=datetime.now(timezone.utc) + timedelta(minutes=1))
            except Exception as error:
                logger.warning('event=v3_created_wake outcome=deferred exception_type=%s', type(error).__name__)
                record_fallback(
                    component='other', from_mode='dispatch', to_mode='none', reason='enqueue_failed', outcome='degraded'
                )
