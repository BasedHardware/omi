"""Enrichment callback: re-run conversation processing after new segments land (plan C2).

Extracted verbatim from ``utils/sync/pipeline.py:_reprocess_conversation_after_update`` so the
``sr-`` outbox no longer imports legacy transcription. The legacy copy stays for the non-coalescing
direct path until pipeline.py is unfrozen (#21932/#20662) or deleted (C11);
``tests/unit/test_enrichment_callback_parity.py`` keeps the two bodies identical until then.
"""

from __future__ import annotations

from utils.observability.delivery import observe_sync_failures, sync_result, sync_refreshed, sync_done

from utils.enrichment.admission import SyncConversationPersistenceFenced
from utils.enrichment.admission import require_current_persistence as _require_current_conversation_persistence
from utils.enrichment.admission import require_transcript_decoded
from utils.enrichment.admission import run_created_webhook as _run_conversation_created_webhook

import logging
import re
import time
from functools import partial

from google.api_core.exceptions import InvalidArgument

from config.occasion_relevance import enabled as occasion_relevance_enabled
from database import conversations as conversations_db
from database._client import get_firestore_client
from database import summary_processing
from utils.conversations import lifecycle as lifecycle_service
from utils.conversations.factory import deserialize_conversation
from utils.conversations.fragment_visibility import is_user_curated
from utils.conversations.process_conversation import process_conversation
from utils.sync import processing_hold, bridge_pending, bridge, capture_deadline
from database import capture_end as capture_end_db
from utils.enrichment import card_read, recording_source
from utils.enrichment.smart_refresh import settle_survivor
from utils.conversations.smart_merge_policy import refresh_owed
from utils.enrichment.admission import ConversationAbsorbed
from utils.conversations.silent_redrive import is_silent_redrive
from utils.conversations.relevance import sync_intake_decision
from utils.conversations.summary_delivery import (
    PROCESS_CONTEXT,
    REPAIR_CONTEXT,
    SummaryRepairSuperseded,
    present as summary_output_present,
    refusal as summary_repair_refusal,
    repair_fenced,
)
from utils.executors import postprocess_executor, submit_with_context
from utils.journey_metrics_contract import resolve_client_kind
from utils.metrics import record_conversation_relevance
from utils.observability.journeys import record_client_journey_accepted, record_client_journey_terminal
from utils.sync.assignment import fragment_rule

logger = logging.getLogger(__name__)

# Shared with legacy sync's lineage retry intents; the stored row's language wins.
_LINEAGE_RETRY_LANGUAGE = '__stored_conversation_language__'


class SummaryClaimTooLarge(Exception):
    """Only the enrichment consumer can acknowledge a rejected claim as a dormant obligation."""


def claim_from_snapshot(client, uid: str, conversation_id: str, row: dict) -> bool:
    try:
        return summary_processing.claim_from_snapshot(client, uid, conversation_id, row)
    except InvalidArgument as error:
        context = PROCESS_CONTEXT.get()
        if not context or not context.get('hold_oversized_claim'):
            raise
        # A headroom transaction can also write parts. Only the parent document's
        # explicit 1 MiB rejection makes retrying this claim futile.
        path = re.escape(f'users/{uid}/conversations/{conversation_id}')
        if not re.fullmatch(
            rf"Document '(?:projects/[^/]+/databases/[^/]+/documents/)?{path}' cannot be written "
            r"because its size \([0-9,]+ bytes\) exceeds the maximum allowed size of (?:1,048,576|1048576) bytes\.?",
            error.message,
        ):
            raise
        raise SummaryClaimTooLarge from None


@observe_sync_failures
def enrich_conversation(
    uid: str, conversation_id: str, language: str, *, user_selected: bool = False, first_week_forced: bool = False
):
    """Reassess relevance and regenerate notes after sync appends."""
    from models.finalization_owner import REFUSAL as FINALIZATION_OWNER_REFUSAL
    from models.finalization_owner import FinalizationOwnedElsewhere, NotesHandbackUnavailable, python_owns_finalization
    from database.conversation_effect_fence import ConversationEffectFenced
    from utils.sync import go_finalization
    from utils.conversations.processing_trigger import REPROCESS_TRIGGERS, reprocess_trigger

    force = user_selected or first_week_forced
    conversation_data, go_completed, render_title = go_finalization.hold_source(uid, conversation_id, force=force)
    context = PROCESS_CONTEXT.get()
    if go_completed and conversation_data is not None:
        return sync_result('no_op', deserialize_conversation(render_title(conversation_data)))
    if conversation_data and conversation_data.get('deleted') and conversation_data.get('sync_merged_into'):
        if context is not None:
            try:
                canonical = conversations_db.resolve_sync_conversation_redirect(uid, conversation_id)
            except Exception as error:
                from utils.enrichment.consumer import transient_dependency

                if transient_dependency(error):
                    raise  # A transient Firestore fault keeps the consumer's quick retry.
                # A persistent resolver failure is unresolved custody, not a queue-cadence retry: the outbox's
                # redirect_unresolved deferral backs a long-stuck episode off to hourly polls.
                logger.warning(
                    'event=sync_reprocess outcome=redirect_unresolved exception_type=%s', type(error).__name__
                )
                canonical = None
            # The outbox transfers custody atomically before acknowledging this donor.
            context['redirect_to' if canonical else 'defer_reason'] = canonical or 'redirect_unresolved'
            return sync_result('deferred')
        conversation_data = conversations_db.get_sync_redirected_conversation(
            uid, conversation_id, include_transcript_decode_status=True
        )
        if conversation_data:
            if not python_owns_finalization(conversation_data):
                raise processing_hold.finalization_owner_deferral()
            conversation_id = conversation_data['id']
    if not conversation_data or conversation_data.get('deleted'):
        if context is not None:
            if conversation_data and conversation_data.get('deleted'):
                context['discarded'] = True  # A real deletion is terminal, never regenerated.
            else:
                context['defer_reason'] = 'conversation_missing'
        logger.info('event=sync_reprocess_callback outcome=unavailable')
        return sync_result('no_op' if conversation_data and conversation_data.get('deleted') else 'deferred')

    require_transcript_decoded(conversation_data)
    if conversation_data.get(bridge_pending.FIELD):
        conversation_data = render_title(conversation_data)
        conversation_id, conversation_data = bridge.resume_pending(uid, conversation_id, conversation_data, context)
        if conversation_data is None:
            return sync_result('deferred')
        if not python_owns_finalization(conversation_data):
            raise processing_hold.finalization_owner_deferral()

        require_transcript_decoded(conversation_data)

    if repair_fenced(conversation_data):
        raise SummaryRepairSuperseded(
            'summary repair ownership changed',
            retry_revision=(
                conversation_data.get('sync_content_revision')
                if summary_repair_refusal(conversation_data) is None
                else None
            ),
        )
    if bridge_pending.live_finalization_owns(conversation_data):
        # The live finalizer would skip speech added after a sync completion, so
        # it keeps ownership while it can still run.
        return capture_deadline.wait(uid, conversation_id, conversation_data, context)

    # An ordinary retry for a settled Go revision has no new notes debt.
    if go_finalization.completed_notes_for_current_revision(uid, conversation_id, conversation_data, force=force):
        return sync_result('no_op', deserialize_conversation(render_title(conversation_data)))

    if context is not None and (context.get('sync_hold') or processing_hold.FIELD in conversation_data):
        context['sync_hold'] = True
        hold_enabled = processing_hold.enabled_for(context)
        # Rollback bypasses admission, but still settles stored hold metadata
        # after success so lazy effects do not remain fenced indefinitely.
        outcome, due = (
            processing_hold.admission(
                conversation_data,
                context,
                now=time.time(),
                end_proven=partial(capture_end_db.proven, uid, conversation_data),
            )
            if hold_enabled
            else ('ready', None)
        )
        processing_hold.record(outcome)
        context['hold_outcome'] = outcome
        if due is not None:
            context.update(defer_reason=outcome, defer_until=due)
            return sync_result('deferred')
        if outcome in {'unchanged', 'late_cap', 'immaterial'}:
            if (conversation_data.get('smart_merge') or {}).get('role') == 'survivor' and refresh_owed(
                conversation_data
            ):
                settle_survivor(uid, conversation_id, owner=context['owner'], skip_processing=True)
            if not conversations_db.complete_sync_processing_hold(
                uid, conversation_id, conversation_data.get('sync_content_revision'), None
            ):
                raise SyncConversationPersistenceFenced('hold completion snapshot changed')
            context['hold_skipped'] = True
            return sync_result('no_op')
        context['hold_snapshot'] = processing_hold.content_snapshot(conversation_data)

    conversation_data = render_title(conversation_data)
    # Rule-settled fragments skip processing. SYNC_UPDATE reassesses the whole
    # merged transcript so later speech can promote a previously discarded row.
    segments = conversation_data.get('transcript_segments', [])
    status = getattr(conversation_data.get('status'), 'value', conversation_data.get('status'))
    if (
        status == 'completed'
        and not occasion_relevance_enabled()
        and conversation_data.get('sync_relevance') == 'review'
        and not is_user_curated(conversation_data)
    ):
        verdict, rule = fragment_rule(segments)
        if verdict == 'discard':
            outcome = lifecycle_service.rule_discard_outcome(
                uid,
                conversation_id,
                sync_intake_decision(rule),
                expected_sync_content_revision=conversation_data.get('sync_content_revision'),
            )
            if outcome == FINALIZATION_OWNER_REFUSAL:
                raise processing_hold.finalization_owner_deferral()
            if outcome == 'discarded':
                record_conversation_relevance(trigger='sync_intake', verdict='discard', decided_by='rule', reason=rule)
            if outcome in ('discarded', 'already_discarded'):
                # The read predicate derives `discarded` for review rows, so only
                # the write's outcome can tell a stored discard from a refused one.
                context = PROCESS_CONTEXT.get()
                if context is not None:
                    context['discarded'] = True
            return sync_result('no_op' if outcome in ('discarded', 'already_discarded') else 'deferred')

    if PROCESS_CONTEXT.get() is not None and not claim_from_snapshot(
        get_firestore_client(), uid, conversation_id, conversation_data
    ):
        raise SyncConversationPersistenceFenced('summary processing snapshot changed')

    if (
        context is not None
        and context.get('sync_hold')
        and (conversation_data.get('smart_merge') or {}).get('role') == 'survivor'
        and refresh_owed(conversation_data)
    ):
        # Preserve the smart-merge refresh lease/checkpoints and its vector work.
        settle_survivor(uid, conversation_id, owner=context['owner'])
        if context.get('hold_budget_denied_at_max'):
            if not conversations_db.complete_sync_processing_hold(
                uid, conversation_id, conversation_data.get('sync_content_revision'), None
            ):
                raise SyncConversationPersistenceFenced('hold completion snapshot changed')
            context['hold_skipped'] = True
            return sync_result('no_op')
        refreshed = conversations_db.get_conversation(uid, conversation_id)
        if (
            refreshed
            and (refreshed.get('discarded') or summary_output_present(refreshed.get('structured')))
            and context.get('hold_snapshot') is not None
            and not conversations_db.complete_sync_processing_hold(
                uid,
                conversation_id,
                conversation_data.get('sync_content_revision'),
                context['hold_snapshot'] if summary_output_present(refreshed.get('structured')) else None,
            )
        ):
            raise SyncConversationPersistenceFenced('hold completion snapshot changed')
        return sync_refreshed(refreshed, deserialize_conversation, summary_output_present)

    conversation = deserialize_conversation(conversation_data)
    # Use the same model defaults on both sides; retain fields the wire model omits.
    if language == _LINEAGE_RETRY_LANGUAGE:
        language = conversation.language or 'en'

    silent_redrive = is_silent_redrive(conversation_data)
    was_discarded = conversation.discarded
    prior_decision = conversation_data.get('relevance_decision')
    # process_conversation persists relevance_decision.trigger == 'sync_update'.
    # Intake only writes 'sync_intake' (or nothing). A later WAL segment re-enters
    # this function; that stored trigger is the already-processed signal.
    already_sync_processed = isinstance(prior_decision, dict) and prior_decision.get('trigger') in REPROCESS_TRIGGERS
    # Visible rows must not accept again. A prior discard is not a visible
    # finalization, so discarded -> visible still accepts once.
    already_visible_finalized = already_sync_processed and not was_discarded
    # SCA-3508 (c'): privacy pre-call check right before the summary LLM work
    # (BPP_CERT_MODE off: no read, unchanged). A refusal sends nothing to the model.
    from database import batch_privacy_cert
    from database.batch_pipeline_privacy import BatchPrivacyBlocked

    try:
        before_persist = card_read.before_save(uid, conversation_id, conversation_data)
    except card_read.REFUSALS as error:
        return card_read.refused(uid, conversation_id, conversation_data, error, context)
    try:
        # The client factory is called only when BPP_CERT_MODE is not off.
        permit = batch_privacy_cert.authorize_precall(get_firestore_client, uid, (conversation_id,), 'summary_precall')
    except BatchPrivacyBlocked as error:
        if context is not None:
            context['defer_reason'] = 'privacy_blocked'
        logger.info('event=sync_reprocess_callback outcome=privacy_blocked reason=%s', error.reason.value)
        return sync_result('deferred')
    started = time.monotonic()
    try:
        with permit, go_finalization.notes_for_processing(uid, conversation_id, conversation_data):
            processed_conversation = process_conversation(
                uid=uid,
                language_code=language or 'en',
                conversation=conversation,
                trigger=reprocess_trigger(user_selected=user_selected, first_week_forced=first_week_forced),
                defer_derived_effects=silent_redrive or first_week_forced,
                first_party_only=first_week_forced,
                user_kept=is_user_curated(conversation_data) or REPAIR_CONTEXT.get() is not None,
                persistence_observer=_require_current_conversation_persistence,
                before_persist=before_persist,
                # Deserialize drops relevance_decision. The raw row still has it:
                # sync_update means a previous enrichment, sync_intake or absence does not.
                prior_relevance_decision=prior_decision if isinstance(prior_decision, dict) else None,
            )
    except BatchPrivacyBlocked as error:
        if error is not permit.denied:
            raise
        if context is not None:  # refused at a model request: that request was never sent
            context['defer_reason'] = 'privacy_blocked'
        return sync_result('deferred')
    except card_read.REFUSALS as error:
        return card_read.refused(uid, conversation_id, conversation_data, error, context)
    except (NotesHandbackUnavailable, ConversationEffectFenced, FinalizationOwnedElsewhere) as error:
        raise processing_hold.finalization_owner_deferral() from error
    except ConversationAbsorbed as absorbed:
        if context is not None:
            context['redirect_to'] = absorbed.canonical_id
            return sync_result('deferred')
        canonical = conversations_db.get_sync_redirected_conversation(uid, conversation_id)
        if canonical is not None and not python_owns_finalization(canonical):
            raise processing_hold.finalization_owner_deferral()
        return sync_result('deferred', deserialize_conversation(canonical) if canonical else None)

    if recording_source.settled_by_short_path(conversation_data, context):
        return sync_result('no_op')
    if context is not None and context.get('hold_budget_denied_at_max'):
        if not conversations_db.complete_sync_processing_hold(
            uid, conversation_id, conversation_data.get('sync_content_revision'), None
        ):
            raise SyncConversationPersistenceFenced('hold completion snapshot changed')
        context['hold_skipped'] = True
        return sync_result('no_op')

    if (
        context is not None
        and context.get('hold_snapshot') is not None
        and (processed_conversation.discarded or summary_output_present(processed_conversation.structured))
        and not conversations_db.complete_sync_processing_hold(
            uid,
            conversation_id,
            conversation_data.get('sync_content_revision'),
            context['hold_snapshot'] if summary_output_present(processed_conversation.structured) else None,
        )
    ):
        raise SyncConversationPersistenceFenced('hold completion snapshot changed')
    elapsed = time.monotonic() - started
    # Persistence is guaranteed here: a fenced write raises before return.
    # client_platform is the Conversation field set at sync intake; None -> unknown.
    client_kind = resolve_client_kind(x_app_platform=getattr(conversation, 'client_platform', None), user_agent=None)
    if processed_conversation.discarded:
        if not already_sync_processed:
            record_client_journey_terminal('conversation_finalization', client_kind, 'cancelled', elapsed)
    elif not already_visible_finalized:
        record_client_journey_accepted('conversation_finalization', client_kind)
        record_client_journey_terminal('conversation_finalization', client_kind, 'success', elapsed)

    # Conversations (such as Limitless or Omi pendants with custom STT / WAL uploads)
    # commonly begin as a short discarded fragment and only become a real conversation
    # after later segments are merged. The initial discarded pass is not a useful creation
    # event, while the generic reprocess path deliberately suppresses webhooks. Emit exactly
    # at the discarded -> visible transition so conversations reach developer integrations
    # without duplicating events on ordinary later reprocessing.
    if not silent_redrive and was_discarded and not processed_conversation.discarded:
        submit_with_context(postprocess_executor, _run_conversation_created_webhook, uid, processed_conversation)

    logger.info('event=sync_reprocess_callback outcome=processed')
    return sync_done(processed_conversation)
