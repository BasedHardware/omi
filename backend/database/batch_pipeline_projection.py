"""Result-log projection receipts sharing the legacy assignment transaction.

No transcript bodies are copied into scheduler metadata. Durable completion is
separate from the Redis client projection, and can repair a lost Redis reply.
"""

from database.batch_coalescing_capabilities import advertise
from database.batch_pipeline_upload_metrics import observe_completion

from contextlib import nullcontext
from datetime import datetime, timezone
import logging
from math import isfinite
from time import time
from typing import Any

from database import archive_links, batch_pipeline_queue_flow as flow
from database.conversation_queue_flow import stage_conversation_flow
from utils.observability.queue_flow_transaction import track_queue_transaction
from google.cloud import firestore

from config.batch_pipeline import projection_followup_page_enabled, projection_source_deleted_enabled
from config.firestore_read_levers import lever_enabled
from config.record_latency import recent_native_record_notes, record_notes_eager_enabled
from config.reliability_experiments import enabled as experiment
from config import held_backlog
from utils.enrichment import outbox as reprocess
from database.outbox_firestore import FirestoreEnrichmentOutbox
from config.sync_reprocess import settle_seconds
from utils.batch_pipeline.held_terminal import assignment_held_without_recovery, held_without_recovery
from config.record_audio import record_identity, require_record_audio_barrier
from config.server_batch import manual_end_marker_enabled
from utils.conversations.v3 import metrics as v3_metrics, triggers as v3_triggers
from utils.conversations.v3.live import (
    FINISH_RECORDING_FIELD,
    FINISH_SOURCE_FIELDS,
)
from utils.batch_pipeline import go_usage
from utils.executors import postprocess_executor
from utils.batch_pipeline.empty_transcription import EMPTY_OUTCOMES
from database.batch_pipeline_policy import load_stage_policy
from database.batch_pipeline_delivered_share import delivery_stamp
from database.batch_pipeline_shadow_hook import mirror_refresh
from config.policy import ProjectionPolicy
from database.monthly_usage_totals import queue_increment
from database.fsr_read_cache import writing
from database.batch_pipeline_store import FirestoreStore
from database import batch_pipeline_coalescing_completion as coalescing_completion
from database import batch_pipeline_projection_outbox as outbox
from database import sync_jobs
from database.batch_pipeline_projection_finish import (
    PROJECTION_FINISH_ASYNC_CLOCK,
    PROJECTION_FINISH_DUE_FIELD,
    PROJECTION_FINISH_STATES,
    projection_finish_state_fields,
    count_hold_field_changes,
    record_hold_field_changes,
    stored_matches,
)
from database.batch_pipeline_privacy import assert_batch_write_allowed, BatchPrivacyBlocked, BatchPrivacyReason
from database.batch_pipeline_projection_privacy import HOLD_REASONS
from database.batch_pipeline_projection_hold import hold_fields
from database.batch_pipeline_artifact_missing import artifact_missing, REASON_CODE as ARTIFACT_MISSING_REASON
from database.sync_ledger_ownership import batch_projection_ledger_owner_matches
from database.sync_ledger import (
    BATCH_PARTIAL_STATUS,
    complete_batch_partial_in_transaction,
    sync_content_ledger_ref,
    is_valid_completed_sync_content_result,
)
from utils.batch_pipeline.correctness_metrics import record as record_correctness
from utils.metrics import OMI_SYNC_SPEECH_DETECTED_NO_TEXT_COMPLETIONS_TOTAL
from utils.batch_pipeline.contracts import ProjectionBinding, text_written_at
from utils.batch_pipeline.projection_hold_observability import log_projection_hold
from utils.batch_pipeline.scheduler import owner_key
from utils.batch_pipeline.speech_steps import record_speech_steps
from utils.sync.processing_hold import MAX_HOLD_SECONDS
from utils.sync import capture_end, processing_hold
from database import batch_pipeline_native_finish as native_finish
from database import native_finish_transcript
from database.batch_pipeline_projection_usage import (
    charge_chain,
    commit_usage,
    extend_chain,
    paid_on_time,
    usage_stamp,
    billing_parts,
)
from database.batch_pipeline_legacy_period import bill_late, late_period, legacy_period, stamped_period
from database.batch_pipeline_projection_protocol import (
    PROJECTION_HEAD_BLOCK_TYPE,
    PROJECTION_HEAD_BLOCKED_SINCE,
    ProjectionBlocked as ProjectionBlocked,
    ProjectionReplay as ProjectionReplay,
    binding_from_hint,
    normalized_binding,
)
from utils.batch_pipeline import late_part, tail_priority_metrics
from utils.conversations.v3.policy import native_manual_binding
from database.batch_pipeline_projection_session import (
    ProjectionSession as ProjectionSession,
    SOURCE_DELETED_JOBS,
    check_retained_target,
)

logger = logging.getLogger(__name__)

# Phone copy retention policy. Vendor recovery may tune its admission floor independently.
_PHONE_RETENTION_MIN_SPEECH_SECONDS = 2.0


class ProjectionStore:
    def __init__(self, store: FirestoreStore):
        self.store = store
        try:
            advertise(store)
        except Exception:
            # Missing capability advertisement keeps producers on legacy packing.
            logger.warning('event=batch_coalescing outcome=capability_unavailable')

    @property
    def client(self):
        return self.store.client

    def ref(self, table: str, key: str):
        return self.client.collection(f'{self.store.namespace}_{table}').document(key)

    def _mirror(self, binding: ProjectionBinding, extra: list[tuple[str, str]] | tuple = ()) -> None:
        # A2 shadow: these transactions write batch docs outside Store.run; no-op unless shadow mode.
        # The owner row too: assignment advances its projection_watermark (staging 10-20: 59 owners rows
        # diverged at rest because no refresh named them).
        namespace = getattr(self.store, 'namespace', '')
        keys = [(t, s) for s in binding.segment_ids for t in ('jobs', 'results')]
        mirror_refresh(namespace, [*keys, ('owners', owner_key(binding.owner_id)), *extra])

    def mirror_assignment(self, session: Any) -> None:
        """After an assignment transaction (``assign_sync_conversation``): re-copy the binding's rows, the
        owner's watermark and the erased predecessors whose ``expires_at`` it stamped. Never raises."""
        try:
            erased = [('results', reference.id) for reference in getattr(session, 'erased_predecessors', ())]
            self._mirror(session.binding, erased)
        except Exception:
            logger.warning('event=jobstore_shadow op=refresh outcome=hook_error site=projection_assignment')

    def _settle_allowance(self, binding: ProjectionBinding, now: float, accounting: dict, segment_ids) -> None:
        """Post-billing shadow settlement; replay repairs a lost observer reply."""
        if accounting.get('source_deleted'):
            return
        try:
            from utils.stt.allowance_batch import observe_billed_batch

            if not isinstance(accounting.get('updates'), dict) or 'seconds' not in accounting:
                return
            observe_billed_batch(
                self.client,
                binding.owner_id,
                binding.content_id,
                accounting.get('billing_generation'),
                segment_ids,
                now,
            )
        except Exception:
            logger.warning('event=free_allowance_lease decision=settlement_unavailable')

    @staticmethod
    def _wake_receipt_waiters(binding: ProjectionBinding, members: list[tuple[str, str]]) -> None:
        """Publish the completed upload's job id, and each coalesced member's own handle.

        Best-effort: the ledger is authoritative and the phone polls as a backstop, so a
        Redis fault must neither fail nor undo a completion that already committed.
        """
        for job_id in (binding.job_id, *(member for _, member in members)):
            try:
                sync_jobs.leave_receipt_note(binding.owner_id, job_id)
                sync_jobs.r.publish(sync_jobs.receipt_channel(binding.owner_id), job_id)
            except Exception as error:
                logger.warning('sync receipt wake unavailable exception_type=%s', type(error).__name__)

    @staticmethod
    def _wake_notes(outbox: FirestoreEnrichmentOutbox, row_id: str, token: str) -> None:
        """Post-commit notes wake. The due row is durable and the outbox sweep repairs a miss: never raise."""
        try:
            outbox.wake(row_id, token)
        except Exception as error:
            logger.warning(
                'event=batch_projection action=notes_wake outcome=error exception_type=%s', type(error).__name__
            )

    def _observe_transcription(self, binding: ProjectionBinding, now: float, accounting: dict, result: dict) -> None:
        """Fail-open C1 transcript-landed write: ``sealed -> transcribed``.

        Runs after the durable completion that published this capture's
        transcript, on the same event clock (``now``) the completion used. Only a
        first completion reaches here: a replay returns an earlier result with
        no write, and a source deletion keeps its erasure fence and gets no new
        durable row. Speech counters come from the immutable completion summary,
        never from a query.
        """
        capture_id = binding.target_conversation_id
        if not isinstance(capture_id, str) or not capture_id:
            return
        if accounting.get('source_deleted') or (result or {}).get('reason_code') == 'source_deleted':
            return
        seconds = accounting.get('seconds')
        speech_seconds = float(seconds) if isinstance(seconds, (int, float)) and not isinstance(seconds, bool) else 0.0
        try:
            from database import pipeline_ledger

            owner_ref = self.client.collection('users').document(binding.owner_id)
            source_ref = owner_ref.collection('conversations').document(capture_id)
            pipeline_ledger.advance(
                binding.owner_id,
                capture_id,
                pipeline_ledger.TRANSCRIBED,
                now=now,
                speech_seconds=speech_seconds,
                has_speech=speech_seconds > 0,
                speech_basis='transcript',
                source_ref=source_ref,
                owner_ref=owner_ref,
                firestore_client=self.client,
            )
        except Exception as error:  # The durable completion is already authoritative.
            logger.warning(
                'event=batch_projection action=ledger outcome=error stage=transcribed exception_type=%s',
                type(error).__name__,
            )

    def read(self, segment_id: str) -> tuple[dict[str, Any], dict[str, Any], ProjectionBinding]:
        # This snapshot is a fetch hint only. Every mutation rereads it atomically.
        job: dict[str, Any] = self.ref('jobs', segment_id).get().to_dict() or {}
        if job.get('projection_binding') and (job.get('policy_parts') or {}).get('projection') is None:
            try:
                job, _ = load_stage_policy(self.store, segment_id, 'projection')
            except BatchPrivacyBlocked as error:
                if error.reason != BatchPrivacyReason.CONVERSATION_DELETED and error.reason not in HOLD_REASONS:
                    raise
                # Deletion may win before the projection policy was first
                # pinned. No policy or source mutation is allowed then. These
                # local code defaults only drive no-text settlement/replay;
                # Projector must never assign a job carrying this hint.
                job = {
                    **job,
                    **(
                        {'_projection_privacy_deleted': True}
                        if error.reason == BatchPrivacyReason.CONVERSATION_DELETED
                        else {'_projection_privacy_refusal': error.reason.value}
                    ),
                    'policy_parts': {**(job.get('policy_parts') or {}), 'projection': ProjectionPolicy().to_dict()},
                }
        entry = self.ref('results', segment_id).get().to_dict() or {}
        return job, entry, binding_from_hint(job, entry)

    def projection_watermark(self, hashed_owner: str) -> str | None:
        # A fetch hint only; assignment rereads the watermark transactionally.
        return (self.ref('owners', hashed_owner).get().to_dict() or {}).get('projection_watermark')

    def policy(self, segment_id: str) -> ProjectionPolicy:
        _, policy = load_stage_policy(self.store, segment_id, 'projection')
        if policy is None:
            raise ProjectionBlocked('durable projection policy required')
        return policy

    def session(self, segment_id: str, binding: ProjectionBinding, now: float, **part):
        return ProjectionSession(self, segment_id, binding, now, **part)

    def ready(self, segment_id: str, binding: ProjectionBinding, now: float, *, part_index=None, policy=None) -> dict:
        """Acknowledge a replayable post-persist mark; never append again."""

        policy = policy or self.policy(segment_id)

        @track_queue_transaction(firestore.transactional)
        def commit(transaction):
            session = self.session(segment_id, binding, now, part_index=part_index, policy=policy)
            session.prepare(transaction, replay=False)
            receipt = dict(session.receipt())
            if not receipt:
                raise ProjectionBlocked('projection must persist before enrichment acknowledgment')
            receipt['state'] = 'ready'
            sibling_held = session.write_receipt(transaction, receipt)
            return receipt, sibling_held

        receipt, sibling_held = self.run(commit, policy=policy)
        if sibling_held:
            log_projection_hold('sibling')
        self._mirror(binding)
        return receipt

    def check(self, session, *, precheck=False):
        @firestore.transactional
        def read(transaction):
            session.prepare(
                transaction,
                lazy_owner=lever_enabled('projection_check_lazy_owner', session.binding.owner_id),
                precheck=precheck,
            )

        self.run(read, policy=session.policy)

    def settle_deleted_output(self, segment_id, binding, now, receipt, *, part_index=None, policy=None):
        """Retire only an already-assigned output, preserving all input speech accounting."""
        output = receipt.get('conversation_id')
        if not output:
            return
        user = self.client.collection('users').document(binding.owner_id)
        candidate = output
        seen = set()
        # Cheap read hint; the mutation below rechecks the complete fence in
        # its transaction. Follow server redirects exactly as the privacy guard.
        while candidate and candidate not in seen and len(seen) < 256:
            seen.add(candidate)
            if user.collection('deleted_conversations').document(candidate).get().exists:
                break
            row = user.collection('conversations').document(candidate).get().to_dict() or {}
            candidate = row.get('sync_merged_into') if row.get('deleted') else None
        else:
            return
        if not candidate or not user.collection('deleted_conversations').document(candidate).get().exists:
            return
        policy = policy or self.policy(segment_id)

        @track_queue_transaction(firestore.transactional)
        def commit(transaction):
            session = self.session(segment_id, binding, now, part_index=part_index, policy=policy)
            session.prepare(transaction, replay=False)
            current = session.receipt()
            if current.get('conversation_id') != output:
                return current, False
            try:
                session.guard(transaction, [output])
            except BatchPrivacyBlocked as error:
                if error.reason != BatchPrivacyReason.CONVERSATION_DELETED or not error.conversation_id:
                    raise
                if (
                    not user.collection('deleted_conversations')
                    .document(error.conversation_id)
                    .get(transaction=transaction)
                    .exists
                ):
                    raise
            else:
                return current, False
            settled = {
                **current,
                'state': 'ready',
                'conversation_id': None,
                'audio_required': False,
                'enrichment_required': False,
                'disposition': 'output_deleted',
            }
            archive_rows = archive_links.prepare(self.client, transaction, binding, session.ledger)
            sibling_held = session.write_receipt(transaction, settled)
            # Preserve the destination before the receipt drops it. A partial
            # link cannot release the waiter for the remaining siblings.
            archive_links.publish(
                transaction, archive_rows, {'updated_memories': [output], 'deleted_output_segments': 1}, partial=True
            )
            return settled, sibling_held

        settled, sibling_held = self.run(commit, policy=policy)
        if sibling_held:
            log_projection_hold('sibling')
        receipt.update(settled)
        self._mirror(binding)

    def retire_async_finish(self, segment_id: str) -> bool:
        """Classify a legacy async receipt; never change its state or obligation.

        The pinned job policy is authoritative. Re-read both documents before
        writing so a concurrent completion or policy pin cannot retire sync work.
        """

        @firestore.transactional
        def commit(transaction):
            job = self.ref('jobs', segment_id).get(transaction=transaction).to_dict() or {}
            ref = self.ref('results', segment_id)
            row = ref.get(transaction=transaction).to_dict() or {}
            raw = (job.get('policy_parts') or {}).get('projection')
            if raw is None or not ProjectionPolicy.from_dict(raw).async_projection:
                return False
            if (
                row.get('projection_state') not in PROJECTION_FINISH_STATES
                or row.get(PROJECTION_FINISH_DUE_FIELD) == PROJECTION_FINISH_ASYNC_CLOCK
            ):
                return False
            transaction.update(ref, {PROJECTION_FINISH_DUE_FIELD: PROJECTION_FINISH_ASYNC_CLOCK})
            return True

        return bool(self.run(commit))

    def note_head_blocked(self, segment_id: str, now: float, block_type: str) -> bool:
        """Stamp a bounded-retry chain head's first failure; one write per episode.

        ``run`` requires a ``@firestore.transactional`` callable. The Projector
        once passed a plain function here, so every read failed with
        ``ValueError('Transaction not in progress')`` and the 24 h head bound
        (``projection_blocked_since``) never started.
        """

        @firestore.transactional
        def commit(transaction):
            ref = self.ref('results', segment_id)
            row = ref.get(transaction=transaction).to_dict() or {}
            if row.get(PROJECTION_HEAD_BLOCKED_SINCE) is not None or row.get('projection_state') not in (
                'pending',
                'persisted',
                'ready',
            ):
                return False
            transaction.update(ref, {PROJECTION_HEAD_BLOCKED_SINCE: now, PROJECTION_HEAD_BLOCK_TYPE: block_type})
            return True

        return self.run(commit)

    def acknowledge(
        self, segment_id: str, binding: ProjectionBinding, now: float, *, policy=None, expire=False
    ) -> bool:
        """Mark one part's terminal projection state; True only on the applied transition."""

        policy = policy or self.policy(segment_id)
        first_applied = False
        touched = []

        @track_queue_transaction(firestore.transactional)
        def commit(transaction):
            nonlocal first_applied
            touched.clear()
            session = self.session(segment_id, binding, now, policy=policy)
            session.prepare(transaction, replay=False, lazy_owner=expire)
            if session.ledger.get('status') != 'completed':
                raise ProjectionBlocked('client publication preceded durable completion')
            first_applied = session.entry.get('projection_state') != 'completed'
            delivered_at, delivered_in_target = delivery_stamp(session.job, now)
            completion = {'projection_state': 'completed', **projection_finish_state_fields('completed', now)}
            # The wake or legacy sweep can finish before the outbox reader claims this row.
            # Retire the due entry in the same write. An in-flight dispatcher settles its own token.
            if session.entry.get(outbox.TOKEN_FIELD) is None and outbox.due_obligation(segment_id, session.entry):
                completion.update(outbox.metadata(None, None, 'completed'))
            delivery = {'delivered_at': delivered_at, 'delivered_in_target': delivered_in_target}
            if expire:
                from utils.batch_pipeline.retention import stage_completion_expiry

                if session.job.get('shadow') or not stage_completion_expiry(
                    self.store,
                    transaction,
                    binding.owner_id,
                    segment_id,
                    datetime.fromtimestamp(now, timezone.utc),
                    session.job,
                    session.entry,
                    delivery,
                    completion,
                    touched,
                ):
                    raise ProjectionBlocked('completion retention receipt unavailable')
            flow.stage_projection(transaction, session.entry, 'completed')
            if not stored_matches(session.entry, completion):
                transaction.update(session.result_ref, completion)
            if not stored_matches(session.job, delivery):
                transaction.update(session.job_ref, delivery)

        self.run(commit, policy=policy)
        self._mirror(binding, touched)
        return first_applied

    def status(self, uid: str, content_id: str) -> dict | None:
        @firestore.transactional
        def read(transaction):
            assert_batch_write_allowed(self.client, transaction, uid)
            row = sync_content_ledger_ref(self.client, uid, content_id).get(transaction=transaction).to_dict() or {}
            if row.get('dispatch_protocol') != 'batch_v1':
                return None
            result = row.get('result')
            completed = row.get('status') == 'completed' and is_valid_completed_sync_content_result(result)
            return {
                'job_id': row['job_id'],
                'status': 'completed' if completed else 'processing',
                'result': result if completed else None,
            }

        return self.run(read)

    def mark_enrichment(
        self,
        segment_id: str,
        binding: ProjectionBinding,
        now: float,
        canonical: str,
        language: str,
        *,
        part_index=None,
        policy=None,
    ):

        if not reprocess.owns_runtime():
            raise RuntimeError('sync reprocess projection requires production or a Firestore emulator')
        policy = policy or self.policy(segment_id)
        outbox = FirestoreEnrichmentOutbox(self.client)

        def commit(transaction):
            session = self.session(segment_id, binding, now, part_index=part_index, policy=policy)
            session.prepare(transaction, replay=False)
            receipt = dict(session.receipt())
            output_ids = [r['conversation_id'] for r in receipt.get('size_rollover_outputs', [])] or [canonical]
            session.guard(transaction, output_ids)
            if receipt.get('state') == 'ready':
                return None
            complete_notes = (
                session.job.get('record_notes_after_complete') is True
                or session.ledger.get('record_notes_after_complete') is True
            )
            if (
                not receipt.get('end_tail')
                and record_notes_eager_enabled()
                and (complete_notes or recent_native_record_notes(session.job, now))
            ):
                # One recording-wide dispatch is owned by complete(), after
                # every sibling receipt is ready in that same transaction.
                # A missing/held sibling must not strand this owner forever.
                # Reuse the normal settle deadline for one durable fallback
                # per canonical output; completion can advance it to now.
                # Do not renew the fallback as each later sibling projects.
                prepared = set(session.ledger.get('record_notes_fallback_outputs') or [])
                remaining = [cid for cid in output_ids if cid not in prepared]
                result = None
                if remaining:
                    output_id = remaining[0]
                    result = outbox.enqueue(
                        reprocess.key(binding.owner_id, output_id),
                        binding.owner_id,
                        {
                            'conversation_id': output_id,
                            'language': language,
                            'record_notes_producer': {
                                'conversation_id': binding.target_conversation_id or canonical,
                                'revision': session.job.get('record_input_upload_revision'),
                            },
                        },
                        now + min(settle_seconds(), MAX_HOLD_SECONDS),
                        tx=_ClientTransaction(self.client, transaction),
                        now=now,
                        coalesce='min',
                        snapshot_summary=True,
                        eager_if_unheld=True,
                        content_at=receipt.get('persisted_at'),
                    )
                    transaction.update(
                        session.ledger_ref,
                        {
                            'record_notes_after_complete': True,
                            'record_notes_fallback_outputs': sorted(prepared | {output_id}),
                        },
                    )
                finished = len(remaining) <= 1
                receipt.update(state='ready' if finished else 'persisted', record_notes_deferred=True)
                return result, finished, session.write_receipt(transaction, receipt)
            # A merge-promoted row keeps its admission class for dispatch and fair-use.
            backfill = session.job.get('admitted_priority', session.job.get('priority')) != 0
            # Commit enrichment and its exactly-once receipt together behind the account deletion fence.
            completed = receipt.get('size_rollover_enriched', [])
            output_id = next(cid for cid in output_ids if cid not in completed)
            payload = {'conversation_id': output_id, 'language': language}
            if not binding.record_origin and not binding.native_record and session.job.get('enqueued_at'):
                payload['batch_rollout_accepted_at'] = session.job['enqueued_at']
            result = outbox.enqueue(
                reprocess.key(binding.owner_id, output_id),
                binding.owner_id,
                held_backlog.mark(payload, receipt, session, binding),
                now + (10 if receipt.get('end_tail') else settle_seconds()),
                processing_hold_deadline=bool(receipt.get('end_tail')),
                tx=_ClientTransaction(self.client, transaction),
                now=now,
                new_dispatch=self._backfill_dispatch if backfill else None,
                snapshot_summary=True,
                content_at=receipt.get('persisted_at'),
            )
            completed = [*completed, output_id]
            finished = len(completed) == len(output_ids)
            if len(output_ids) > 1:
                receipt['size_rollover_enriched'] = completed
            receipt.update(state='ready' if finished else 'persisted', conversation_id=canonical)
            sibling_held = session.write_receipt(transaction, receipt)
            return result, finished, sibling_held

        while True:
            committed = self.run(track_queue_transaction(firestore.transactional)(commit), policy=policy)
            if committed is None:
                break
            result, finished, sibling_held = committed
            if sibling_held:
                log_projection_hold('sibling')
            if result is not None and result.wake_token:
                outbox.wake(result.row_id, result.wake_token)  # Durable before wake; the sweep repairs a miss.
            if finished:
                break
        self._mirror(binding)  # after the wake: the first-summary dispatch path never waits on the shadow

    @staticmethod
    def _backfill_dispatch() -> dict[str, str] | None:
        """A backfill unit keeps the backfill queue binding on a new obligation (None: host binding)."""
        from utils.cloud_tasks import is_sync_backfill_routing_enabled

        if not is_sync_backfill_routing_enabled():
            return None
        import os

        queue = os.getenv('SYNC_BACKFILL_TASKS_QUEUE', '').strip()
        handler = os.getenv('SYNC_BACKFILL_TASKS_HANDLER_URL', '').strip()
        if not queue or not handler:
            raise ProjectionBlocked('backfill enrichment dispatch binding required')
        dispatch = {
            'queue': queue,
            'handler': handler,
            'audience': os.getenv('SYNC_BACKFILL_TASKS_OIDC_AUDIENCE') or handler,
            'invoker_sa': os.getenv('SYNC_TASKS_INVOKER_SA', ''),
        }
        if not reprocess.valid_dispatch_binding(dispatch):
            raise ProjectionBlocked('complete backfill enrichment dispatch binding required')
        return dispatch

    def run(self, operation, *, policy=None):
        # Same bounded opt-in read-contention retry as legacy sync (#21680).
        import os
        from database._client import run_transactional
        from database.firestore_transaction_retry import run_with_transaction_contention_retry

        if (
            not (policy and policy.projection_contention)
            and os.getenv('SYNC_ASSIGNMENT_CONTENTION_RETRY_ENABLED', 'false').strip().lower() != 'true'
        ):
            return run_transactional(self.client, operation)
        return run_with_transaction_contention_retry(
            self.client.transaction,
            # attempts=1: the outer budget owns every attempt, so an expired
            # chain costs one bounded outer retry instead of inner restarts.
            lambda transaction: run_transactional(self.client, operation, initial_transaction=transaction, attempts=1),
            operation_name='batch_projection',
        )

    def hold_for_quarantine(self, segment_id: str, binding: ProjectionBinding, now: float, *, policy=None) -> bool:
        """Stop re-sweeping a persisted sibling; keep ledger/assignment fences intact."""

        policy = policy or self.policy(segment_id)
        group_ready = projection_followup_page_enabled()
        outbox = FirestoreEnrichmentOutbox(self.client)
        notes_wakes: list[tuple[str, str]] = []

        @track_queue_transaction(firestore.transactional)
        def commit(transaction):
            notes_wakes.clear()
            session = self.session(segment_id, binding, now, policy=policy)
            session.prepare(transaction, replay=False)
            if session.receipt().get('state') != 'ready':
                return False, {}
            held = False
            unsettled = False
            ready = []
            for sibling in binding.segment_ids:
                job = self.ref('jobs', sibling).get(transaction=transaction).to_dict() or {}
                result = self.ref('results', sibling).get(transaction=transaction).to_dict() or {}
                quarantined = False
                if (result.get('projection') or {}).get('state') == 'quarantined':
                    if not job.get('projection_binding') or normalized_binding(job['projection_binding']) != binding:
                        raise ProjectionBlocked('quarantined sibling binding mismatch')
                    held = quarantined = True
                if job.get('state') == 'quarantined':
                    if (
                        not job.get('projection_binding')
                        or normalized_binding(job['projection_binding']) != binding
                        or job.get('merge_pending') is not False
                    ):
                        raise ProjectionBlocked('quarantined sibling binding mismatch')
                    held = quarantined = True
                unsettled = unsettled or not (
                    quarantined
                    or result.get('projection_state') == 'erased'
                    or (result.get('projection') or {}).get('state') == 'ready'
                )
                if (
                    group_ready
                    and (result.get('projection') or {}).get('state') == 'ready'
                    and result.get('projection_state') in {'persisted', 'ready'}
                ):
                    if (
                        not job.get('projection_binding')
                        or normalized_binding(job['projection_binding']) != binding
                        or job.get('owner_id') != binding.owner_id
                        or result.get('owner_key') != owner_key(binding.owner_id)
                        or result.get('segment_id') != sibling
                    ):
                        raise ProjectionBlocked('ready sibling binding mismatch')
                    ready.append(
                        (
                            self.ref('results', sibling),
                            ProjectionPolicy.from_dict((job.get('policy_parts') or {}).get('projection') or {}),
                            result,
                        )
                    )
            writes = []
            if (
                held
                and not unsettled
                and capture_end.enabled()
                and binding.record_origin
                and not binding.partial_record
                and binding.target_conversation_id
            ):
                # Every other unit of the record landed; the held ones wait for
                # recovery (about an hour). The sealed record's first notes need
                # not: stamp the seal they cover, then pull the obligation to now.
                target = (
                    self.client.collection('users')
                    .document(binding.owner_id)
                    .collection('conversations')
                    .document(binding.target_conversation_id)
                )
                row = target.get(transaction=transaction).to_dict() or {}
                if capture_end.seal_barrier(row) is None:
                    row_id = reprocess.key(binding.owner_id, binding.target_conversation_id)
                    tx = _ClientTransaction(self.client, transaction)
                    token = outbox.expedite(row_id, now=now, tx=tx, pending_writes=writes)
                    if token:
                        notes_wakes.append((row_id, token))
                    # Only a held row's callback asks for proof; one stamp per seal.
                    if (
                        isinstance(row.get(processing_hold.FIELD), dict)
                        and row.get('record_sealed_at')
                        and not capture_end.units_settled(row)
                    ):
                        field = f'{processing_hold.FIELD}.{capture_end.UNITS_SETTLED_FIELD}'
                        transaction.update(target, {field: row['record_sealed_at']})
            for ref, data in writes:
                transaction.set(ref, data)
            if held:
                # Ready receipts have completed their follow-ups even when a
                # sibling is held. Settle their hints without inventing holds.
                field_diffs: dict[str, int] = {}
                rows = ready if group_ready else [(session.result_ref, policy, session.entry)]
                for ref, ready_policy, before in rows:
                    fields = hold_fields(before, now, async_projection=ready_policy.async_projection)
                    if fields:  # An unchanged ready row keeps its due clock (#27410).
                        transaction.update(ref, fields)
                    count_hold_field_changes(field_diffs, before, fields)
                return held, field_diffs
            return held, {}

        held, field_diffs = self.run(commit, policy=policy)
        record_hold_field_changes(field_diffs)
        for row_id, token in notes_wakes:
            self._wake_notes(outbox, row_id, token)
        self._mirror(binding)
        return held

    def completion_entries(self, binding: ProjectionBinding) -> dict[str, dict]:
        """Read accounting's result rows once to rule out a known-mixed fast attempt.

        These are hints only: completion still verifies every sibling in its
        authorizing transaction. Stop at the same unready row as accounting.
        """
        entries = {}
        for sid in binding.segment_ids:
            entry = self.ref('results', sid).get().to_dict() or {}
            entries[sid] = entry
            if entry.get('projection_state') != 'erased' and (entry.get('projection') or {}).get('state') != 'ready':
                break
        return entries

    def prepare_accounting(
        self, binding: ProjectionBinding, now: float, *, held: bool = False, result_entries: dict | None = None
    ) -> dict | None:
        """Resolve usage attribution outside the retryable completion transaction.

        ``held`` accounts a partial: quarantined siblings without a receipt are
        skipped (their eligibility is rechecked in the partial transaction). A
        partial ledger already charged its projected speech, so only the
        difference is charged again.
        """
        import math

        seconds = 0.0
        idle_seconds: dict[str, float] = {}
        source = 'sync_backfill'
        source_deleted = False
        sibling_jobs = []
        nonidle_seconds: dict[str, float] = {}
        idle_execution_seconds = 0.0
        late_seconds: dict[str, float] = {}
        units: list[tuple[str, dict, float, bool]] = []
        written: dict[str, float | None] = {}
        for sid in binding.segment_ids:
            entry = (
                result_entries[sid] if result_entries is not None else self.ref('results', sid).get().to_dict() or {}
            )
            if entry.get('projection_state') == 'erased':
                continue
            parts = entry.get('projection_parts')
            source_deleted = source_deleted or any(
                part.get('disposition') == 'source_deleted'
                for part in (parts.values() if parts else [entry.get('projection') or {}])
            )
            receipt = entry.get('projection') or {}
            if receipt.get('state') != 'ready':
                # Only a unit nothing automatic will change; an open intent or a
                # recoverable unit means this upload is not a partial yet.
                if held and not entry and held_without_recovery(self.ref('jobs', sid).get().to_dict() or {}):
                    continue
                if held and assignment_held_without_recovery(self.ref('jobs', sid).get().to_dict() or {}, entry):
                    continue
                return None
            value = receipt.get('speech_seconds')
            if not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                raise ProjectionBlocked('validated speech accounting receipt required')
            seconds += value
            job = self.ref('jobs', sid).get().to_dict() or {}
            units.append((sid, job, value, entry.get('backlog_release') is True))
            written[sid] = text_written_at(entry)
            if len(binding.segment_ids) > 1:
                sibling_jobs.append(job)
            if job.get('admitted_priority', job.get('priority')) == 0:
                source = 'sync_fresh'
        ledger = sync_content_ledger_ref(self.client, binding.owner_id, binding.content_id).get().to_dict() or {}
        paid = paid_on_time(
            ledger,
            [
                (sid, written[sid], value)
                for sid, job, value, _ in units
                if not (job.get('idle_backlog') or stamped_period(job) or legacy_period(job))
            ],
        )
        on_time: list[str] = []
        for sid, job, value, released in units:
            marker = job.get('idle_backlog')
            period = stamped_period(job)
            late = None if sid in paid else late_period(job, now)
            if marker or late or released:  # Not speech spoken now: stays out of the live fair-use windows.
                idle_execution_seconds += value
            if marker and period is None:
                period = marker['period']
                if usage_stamp(datetime.fromtimestamp(now, timezone.utc), period).timestamp() >= now:
                    raise ProjectionBlocked('idle billing requires a closed capture month')
                idle_seconds[period] = idle_seconds.get(period, 0.0) + value
            else:
                # Older unmarked admissions may predate legacy stamps. The empty key uses intake attribution.
                period = period or legacy_period(job)
                if not period and not late:
                    on_time.append(sid)
                months = nonidle_seconds if period else late_seconds
                period = period or late or 'intake'
                months[period] = months.get(period, 0.0) + value
        if held and not batch_projection_ledger_owner_matches(
            ledger, binding.job_id, binding.run_token, binding.run_epoch
        ):
            # Charge nothing for a partial that cannot commit.
            return None
        if source_deleted:
            if not projection_source_deleted_enabled():
                raise ProjectionBlocked('privacy disposition requires a source deletion tombstone')
            # Settled deletion receipts are immutable. Suppress pre-completion
            # fair-use dispatch and avoid resolving any new usage attribution.
            # Completion rechecks every part in its transaction before writing.
            return {
                'seconds': seconds,
                'source': source,
                'updates': {},
                'completed': ledger.get('status') == 'completed',
                'source_deleted': True,
            }
        charged = ledger.get('usage_committed_seconds', 0.0) if ledger.get('status') == BATCH_PARTIAL_STATUS else 0.0
        steps, step_times = charge_chain(ledger) if ledger.get('status') == BATCH_PARTIAL_STATUS else ([0.0], [])
        intake = self.ref('intakes', binding.job_id).get().to_dict() or {}
        if binding.native_record and intake.get('server_batch_only') is not True:
            return {
                'seconds': seconds,
                'source': 'realtime',
                'updates': {},
                'hour': '',
                'completed': True,
                'charged': charged,
                'steps': steps,
                'step_times': step_times,
                'billing_generation': (
                    ledger.get('allowance_billing_started_at')
                    if ledger.get('usage_committed_at') is not None
                    else datetime.fromtimestamp(now, timezone.utc)
                ),
            }
        stamp = datetime.fromtimestamp(now, timezone.utc)
        previous_idle = (
            ledger.get('usage_committed_seconds_idle', {}) if ledger.get('status') == BATCH_PARTIAL_STATUS else {}
        )
        previous_nonidle = ledger.get('usage_committed_nonidle_periods') if charged else None
        verdict = None
        if binding.partial_record:
            jobs = [] if held else [job for _, job, _, _ in units]
            verdict = late_part.verdict(self.client, binding, intake, jobs, ledger, now)
        if intake.get('usage_period'):  # The owner chose the month that pays; a late close keeps it.
            late_seconds = {'intake': sum(late_seconds.values())} if late_seconds else {}
        for period, value in bill_late(late_seconds, (previous_nonidle or {}).get('intake', 0.0)).items():
            nonidle_seconds[period] = nonidle_seconds.get(period, 0.0) + value
        deltas = billing_parts(
            stamp,
            intake.get('usage_period'),
            idle_seconds,
            nonidle_seconds,
            previous_idle,
            previous_nonidle,
            seconds,
            charged,
        )
        by_hour = {}
        billing_delta = 0
        idle_billed = {}
        late_charged = None
        if ledger.get('status') != 'completed' and deltas:
            from database.llm_usage import resolve_usage_plan_id
            from database.hourly_usage_updates import prepare_hourly_usage_updates

            plan = (
                'plus' if verdict == 'free' else resolve_usage_plan_id(binding.owner_id, firestore_client=self.client)
            )
            late_charged = ('unproven' if verdict == 'free' else verdict, plan or 'unknown') if verdict else None
            for hour, (delta, idle_delta) in deltas.items():
                key = hour.strftime('%Y-%m-%d-%H')
                updates = prepare_hourly_usage_updates(
                    hour,
                    {'transcription_seconds': delta, 'speech_seconds': delta},
                    plan,
                    usage_metadata={'funding': 'omi', 'provider': 'parakeet', 'source': 'sync_v2'},
                )
                if updates:
                    by_hour[key] = updates
                    billing_delta += delta
                    if idle_delta:
                        idle_billed[key[:7]] = idle_delta
        hour_key = next(iter(by_hour), stamp.strftime('%Y-%m-%d-%H'))
        ordinary = {
            'seconds': seconds,
            'source': source,
            'tail_sibling_order': tail_priority_metrics.sibling_order(sibling_jobs),
            'updates': by_hour.get(hour_key, {}),
            'hour': hour_key,
            'billing_hours': by_hour,
            'billing_delta': billing_delta,
            'idle_billed': idle_billed,
            'late_part_charged': late_charged,
            'late_part_seconds': 0,
            'idle_seconds': idle_seconds,
            'previous_idle': previous_idle,
            'extra_usage': [{'hour': key, 'updates': updates} for key, updates in by_hour.items() if key != hour_key],
            **({'nonidle_periods': nonidle_seconds, 'on_time_segments': on_time} if held else {}),
            'fair_use_seconds': seconds - idle_execution_seconds,
            'completed': ledger.get('status') == 'completed',
            'charged': charged,
            'steps': steps,
            'step_times': step_times,
            'billing_generation': (
                ledger.get('allowance_billing_started_at')
                if ledger.get('usage_committed_at') is not None
                else datetime.fromtimestamp(now, timezone.utc)
            ),
        }

        if verdict != 'free':
            return ordinary
        return {
            **ordinary,
            'billing_hours': {},
            'updates': {},
            'extra_usage': [],
            'billing_delta': 0,
            'idle_billed': {},
            'late_part_charged': None,
            'late_part_seconds': seconds,
            'fair_use_seconds': 0,
            'ordinary': ordinary,
        }

    def complete(
        self, segment_id: str, binding: ProjectionBinding, now: float, accounting: dict | None, *, policy=None
    ) -> dict | None:
        """Complete only after every bound sibling persisted and marked enrichment."""
        policy = policy or self.policy(segment_id)
        completion_accounting = accounting if accounting is not None else {}
        coalescing_receipts: list[tuple[str, str]] = []
        notes_wakes = []
        sealed_proofs: list[str] = []
        native_manual_wakes: list[tuple[str, int]] = []
        delivered_uploads = []
        completion_upload = {}
        finish_resolution: list[tuple[str, str]] = []
        finish_receipt = committed_transaction = None
        landed = False
        committed_steps = None

        @track_queue_transaction(firestore.transactional)
        def commit(transaction):
            nonlocal completion_accounting, finish_receipt, committed_transaction, landed, committed_steps
            committed_steps = None
            landed = False
            finish_receipt = committed_transaction = None
            finish_resolution.clear()
            coalescing_receipts.clear()
            zero_speech = accounting is None
            notes_wakes.clear()
            sealed_proofs.clear()
            native_manual_wakes.clear()
            delivered_uploads.clear()
            session = self.session(segment_id, binding, now, policy=policy)
            session.prepare(transaction, replay=False)
            completion_upload.clear()
            completion_upload.update(session.ledger)
            if zero_speech and (
                binding.record_origin
                or binding.native_record
                or session.ledger.get('status') == BATCH_PARTIAL_STATUS
                or session.ledger.get('usage_committed_seconds', 0) != 0
            ):
                return None, False, 0
            # Use the transaction's billing generation for both the zero-usage
            # stamp and post-commit observers, including settlement on replay.
            completion_accounting = (
                {
                    'seconds': 0.0,
                    'updates': {},
                    'charged': 0.0,
                    'billing_generation': (
                        session.ledger.get('allowance_billing_started_at')
                        if session.ledger.get('usage_committed_at') is not None
                        else datetime.fromtimestamp(now, timezone.utc)
                    ),
                }
                if accounting is None
                else accounting
            )
            members = coalescing_completion.prepare(
                self.client, self.store.namespace, transaction, binding, session.ledger
            )
            archive_rows = archive_links.prepare(self.client, transaction, binding, session.ledger)
            delivered_uploads.extend(member for _, _, member, _ in members)
            coalescing_receipts.extend(
                ('intakes', member['job_id']) for member in (session.ledger.get('coalescing') or {}).get('members', [])
            )
            receipts = []
            live_siblings = []
            late_jobs = []
            sibling_policies = {}
            finish_jobs, speech_jobs = [], []
            erased_count = 0
            captured_seconds = 0.0
            terminal_empty_count = 0
            speech_detected_no_text = False
            target = binding.target_conversation_id
            upload_revision = native_finish.upload_revision(session.job)
            sealed_at = session.job.get('record_sealed_at')
            whole_record = bool(
                target
                and binding.native_record
                and binding.record_origin
                and not binding.partial_record
                and sealed_at
                and session.ledger.get('status') != BATCH_PARTIAL_STATUS
            )
            finish_units_proven = whole_record and upload_revision is not None
            # Recovery has no manual-stop revision. Native intake stamps the seal
            # on every unit, even when token leases are off.
            input_revision = session.job.get('record_input_upload_revision')
            recovery_units_proven = (
                whole_record
                and binding.client_platform in ('ios', 'android')
                and binding.private_cloud_sync_enabled
                and not binding.is_locked
                and (type(sealed_at) is int or type(sealed_at) is float)
                and 0 < sealed_at <= now
            )
            silent_count = 0
            for sibling in binding.segment_ids:
                if zero_speech and sibling == segment_id:
                    job, entry = session.job, session.entry
                else:
                    job = self.ref('jobs', sibling).get(transaction=transaction).to_dict() or {}
                    entry = self.ref('results', sibling).get(transaction=transaction).to_dict() or {}
                if zero_speech and (
                    job.get('shadow')
                    or job.get('owner_id') != binding.owner_id
                    or job.get('privacy_generation') != binding.privacy_generation
                    or job.get('result') != entry.get('result')
                    or entry.get('owner_key') != owner_key(binding.owner_id)
                    or entry.get('segment_id') != sibling
                    or entry.get('result', {}).get('outcome') != 'silence'
                    or entry.get('projection_parts')
                    or entry.get('projection_state') not in {'ready', 'completed'}
                    or (entry.get('projection') or {}).get('state') != 'ready'
                    or (entry.get('projection') or {}).get('speech_seconds') != 0
                    or any(
                        (entry.get('projection') or {}).get(field)
                        for field in (
                            'conversation_id',
                            'disposition',
                            'privacy_reason',
                            'audio_required',
                            'enrichment_required',
                            'size_rollover_outputs',
                        )
                    )
                ):
                    return None, False, 0
                from utils.batch_pipeline.input_retention import input_expiring

                if artifact_missing(job) or input_expiring(job):
                    return None, False, 0
                if entry.get('projection_state') == 'erased':
                    if entry.get('owner_key') != owner_key(binding.owner_id) or entry.get('segment_id') != sibling:
                        raise ProjectionBlocked('erased sibling owner mismatch')
                    receipts.append({'state': 'ready', 'conversation_id': None, 'created': False})
                    erased_count += 1
                    continue
                if finish_units_proven:
                    finish_units_proven = native_finish.unit_matches(
                        job, entry, binding, sibling, upload_revision, sealed_at
                    )
                if recovery_units_proven:
                    recovery_units_proven = (
                        job.get('record_lane_owner') == 'batch_live_v1'
                        and job.get('engine', 'python') == 'python'
                        and not job.get('go_native_record')
                        and not job.get('record_go_handback')
                        and not job.get('recovery_state')
                        and not entry.get('projection_privacy_refusal')
                        and job.get('record_input_upload_revision') == input_revision
                        and entry.get('result', {}).get('outcome') == 'success'
                        and native_finish.sealed_unit_matches(job, entry, binding, sibling, sealed_at)
                    )
                if entry.get('result', {}).get('outcome') in EMPTY_OUTCOMES:
                    silent_count += 1
                if entry.get('result', {}).get('outcome') == 'no_recoverable_speech':
                    terminal_empty_count += 1
                    measured_speech = job.get('measured_held_vad_speech_seconds')
                    speech_detected_no_text |= (
                        isinstance(measured_speech, (int, float))
                        and isfinite(measured_speech)
                        and measured_speech >= _PHONE_RETENTION_MIN_SPEECH_SECONDS
                    )
                if completion_accounting.get('late_part_seconds'):
                    late_jobs.append(job)
                live_siblings.append(sibling)
                sibling_policies[sibling] = ProjectionPolicy.from_dict(
                    (job.get('policy_parts') or {}).get('projection') or {}
                )
                captured_seconds += job.get('duration_seconds', 0.0)
                if not job.get('projection_binding') or normalized_binding(job['projection_binding']) != binding:
                    raise ProjectionBlocked('sibling binding mismatch')
                receipt = entry.get('projection') or {}
                if receipt.get('state') != 'ready':
                    return None, False, 0
                if job.get(native_finish_transcript.UNIT_IDENTITY):
                    finish_jobs.append(job)
                    if receipt.get('speech_seconds', 0) > 0:
                        speech_jobs.append(job)
                parts = entry.get('projection_parts')
                receipts.extend(parts.values() if parts else [receipt])
            # This is a job-wide decision after collecting every sibling/part.
            # A no-text receipt must suppress IDs from parts assigned earlier.
            source_deleted = any(receipt.get('disposition') == 'source_deleted' for receipt in receipts)
            native_silent_finish = bool(
                finish_units_proven
                and not (erased_count or terminal_empty_count)
                and silent_count == len(binding.segment_ids)
                and receipts
                and all(
                    receipt.get('conversation_id') in (None, target)
                    and not any(
                        receipt.get(key)
                        for key in (
                            'disposition',
                            'privacy_reason',
                            'size_rollover_outputs',
                            'speech_seconds',
                        )
                    )
                    for receipt in receipts
                )
            )
            native_manual_candidate = (
                finish_units_proven
                and not (source_deleted or erased_count or terminal_empty_count)
                and native_finish.receipts_match(target, receipts)
            )
            conversation_rows = {}
            new, updated = (
                ([], []) if zero_speech else self._visible(transaction, binding, receipts, rows_out=conversation_rows)
            )
            if native_silent_finish:
                # Silence produces no destination receipt. Re-read the sealed target and its deletion
                # fence before binding the Finish to the same immutable upload revision.
                try:
                    session.guard(transaction, (target,))
                except BatchPrivacyBlocked:
                    native_silent_finish = False
            if native_silent_finish:
                target_ref = (
                    self.client.collection('users')
                    .document(binding.owner_id)
                    .collection('conversations')
                    .document(target)
                )
                conversation_rows[target] = {**(target_ref.get(transaction=transaction).to_dict() or {}), 'id': target}
            superseded_count = sum(receipt.get('disposition') == 'superseded' for receipt in receipts)
            deleted_output_count = sum(receipt.get('disposition') == 'output_deleted' for receipt in receipts)
            # Re-read canonical deletion fences before publishing any visible IDs.
            if not zero_speech:
                session.guard(transaction, (*new, *updated))
            result = {
                'new_memories': new,
                'updated_memories': updated,
                'failed_segments': 0,
                'total_segments': len(receipts),
                'errors': [],
                'outcome': (
                    'success'
                    if new
                    or updated
                    or erased_count
                    or terminal_empty_count
                    or superseded_count
                    or deleted_output_count
                    else 'expected_silence'
                ),
            }
            if len(receipts) > 1 or session.ledger.get('coalescing'):
                result['archive_evidence_version'] = 1
            if erased_count:
                result['erased_segments'] = erased_count
            privacy_deleted = sum(r.get('privacy_reason') == 'conversation_deleted' for r in receipts)
            if privacy_deleted:
                result['privacy_deleted_segments'] = privacy_deleted
            if terminal_empty_count:
                result['no_recoverable_speech_segments'] = terminal_empty_count
                if terminal_empty_count < silent_count == len(binding.segment_ids):
                    result['silent_segments'] = silent_count - terminal_empty_count
            if speech_detected_no_text and not source_deleted:
                result['speech_detected_no_text'] = True
            if superseded_count:
                result['superseded_segments'] = superseded_count
            if deleted_output_count:
                result['deleted_output_segments'] = deleted_output_count
            if source_deleted:
                result['reason_code'] = 'source_deleted'
            elif (
                not new
                and not updated
                and any(receipt.get('privacy_reason') == 'conversation_deleted' for receipt in receipts)
            ):
                result['reason_code'] = 'conversation_deleted'
            if session.ledger.get('status') == 'completed':
                old = session.ledger.get('result')
                if not isinstance(old, dict) or not is_valid_completed_sync_content_result(old):
                    raise ProjectionBlocked('invalid existing ledger completion')
                fresh = {
                    key: result[key]
                    for key in (
                        'erased_segments',
                        'privacy_deleted_segments',
                        'superseded_segments',
                        'deleted_output_segments',
                        'silent_segments',
                        'speech_detected_no_text',
                    )
                    if key in result
                }
                if source_deleted:
                    suppressed = {**old, 'new_memories': [], 'updated_memories': [], 'reason_code': 'source_deleted'}
                    archive_links.publish(transaction, archive_rows, {**suppressed, **fresh}, old)
                    if suppressed != old:
                        # Repair an older completion's output only. Its usage
                        # and original part receipts remain unchanged.
                        transaction.update(session.ledger_ref, {'result': suppressed})
                        for sibling in live_siblings:
                            transaction.update(self.ref('jobs', sibling), {'client_result': suppressed})
                        # This job was already terminated. Repairing its output
                        # is not a new completion and must not count again.
                        coalescing_completion.write(transaction, members, suppressed, now)
                        return suppressed, False, 0
                    coalescing_completion.write(transaction, members, suppressed, now)
                    return suppressed, False, 0
                if deleted_output_count:
                    # Preserve historical usage; publish only destinations that
                    # remain visible after the user's output deletion.
                    old = {
                        **old,
                        'new_memories': new,
                        'updated_memories': updated,
                        'deleted_output_segments': deleted_output_count,
                    }
                archive_links.publish(transaction, archive_rows, {**old, **fresh}, session.ledger.get('result'))
                coalescing_completion.write(transaction, members, old, now)
                return old, False, 0
            # Part-level attribution need not sum to the worker's speech union
            # for older receipts. The immutable result summary owns metering.
            seconds = (
                0.0
                if zero_speech
                else sum(
                    (self.ref('results', sid).get(transaction=transaction).to_dict() or {})
                    .get('projection', {})
                    .get('speech_seconds', 0.0)
                    for sid in live_siblings
                )
            )
            if seconds != completion_accounting['seconds']:
                raise ProjectionBlocked('speech accounting changed during completion')
            if completion_accounting.get('late_part_seconds'):
                late_part.recheck(
                    self.client,
                    binding,
                    self.ref('intakes', binding.job_id),
                    late_jobs,
                    session.ledger,
                    now,
                    transaction,
                )
            cid = binding.target_conversation_id
            silent = silent_count == len(binding.segment_ids) or result['outcome'] == 'expected_silence'
            recording_ref = None
            finish_update = {}
            finish_prior = {}
            finish_outcome = 'whole_record_resolved_empty'
            if (
                cid
                and binding.native_record
                and not binding.partial_record
                and not (result.get('reason_code') or erased_count or superseded_count or deleted_output_count)
                and manual_end_marker_enabled()
            ):
                content, _ = record_identity(binding.owner_id, cid)
                if binding.content_id == content and binding.job_id == 'bp_' + content:
                    collection = self.client.collection('users').document(binding.owner_id).collection('conversations')
                    recording_ref = collection.document(cid)
                    row = conversation_rows.get(cid)
                    if row is None:
                        row = (
                            recording_ref.get(
                                transaction=transaction, field_paths=[*FINISH_SOURCE_FIELDS, 'v3_pending']
                            ).to_dict()
                            or {}
                        )
                    finish_prior = row
                    if silent or len(binding.segment_ids) > 1 or row.get(FINISH_RECORDING_FIELD):
                        finish_update = native_finish.requested_finish_patch(
                            transaction, collection, cid, row, silent, session, now
                        )
                    if finish_update.get('v3_manual_end'):
                        finish_outcome = 'whole_record_consumed'
                    elif row.get('sync_merged_into'):
                        finish_outcome = 'whole_record_redirected'
            recovered_session = None
            if (
                recovery_units_proven
                and target
                and not erased_count
                and seconds > 0
                and set(new + updated) == {target}
                and native_finish.receipts_match(target, receipts)
            ):
                recovered_session = native_finish.prepare_recovery(
                    self.client,
                    transaction,
                    binding,
                    conversation_rows[target],
                    sealed_at,
                    input_revision,
                    datetime.fromtimestamp(now, timezone.utc),
                )
            prepared_finish = None
            if (
                binding.native_record
                and binding.record_origin
                and not binding.partial_record
                and session.ledger.get('status') != BATCH_PARTIAL_STATUS
                and len(finish_jobs) == len(binding.segment_ids)
                and target
                and not source_deleted
            ):
                source = self.client.collection('users').document(binding.owner_id).collection('conversations')
                row = (
                    conversation_rows.get(target)
                    or source.document(target).get(transaction=transaction).to_dict()
                    or {}
                )
                if native_finish_transcript.matches_seal(row, finish_jobs):
                    speech_receipts = [receipt for receipt in receipts if receipt.get('speech_seconds', 0) > 0]
                    valid_source = native_manual_binding(
                        {**row, **native_finish.manual_proof(row, upload_revision, sealed_at)}, recording_id=target
                    )
                    whole_transcript = (
                        finish_units_proven
                        and not (erased_count or terminal_empty_count or superseded_count or deleted_output_count)
                        and set(new + updated) == {target}
                        and seconds > 0
                        and native_finish.receipts_match(target, speech_receipts)
                        and valid_source
                    )
                    if whole_transcript:
                        state = 'transcript'
                    elif native_silent_finish and valid_source:
                        state = 'empty'
                    else:
                        state = 'terminal_failure'
                    prepared_finish = native_finish_transcript.prepare(
                        self.client, transaction, binding, row, finish_jobs, speech_jobs, state
                    )

            if (
                record_notes_eager_enabled()
                and not source_deleted
                and any(receipt.get('record_notes_deferred') for receipt in receipts)
                and (new or updated)
            ):

                outbox = FirestoreEnrichmentOutbox(self.client)
                notes_writes = []
                prepared = set(session.ledger.get('record_notes_prepared_outputs') or [])
                outputs = sorted(set(new + updated) - prepared)
                # Up to 128 siblings also need two completion writes each.
                # Bound output writes so a size rollover cannot exceed the
                # Firestore commit ceiling. Ready receipts remain discoverable.
                for canonical in outputs[:128]:
                    row = conversation_rows.get(canonical) or {}
                    hold = row.get('sync_processing_hold') or {}
                    producer_ready = (
                        bool(row.get('record_audio_closed'))
                        and not row.get('record_audio_partial')
                        and not row.get('record_upload_failed')
                        and (
                            session.job.get('record_input_upload_revision') is None
                            or session.job['record_input_upload_revision'] == row.get('record_upload_revision')
                        )
                    )
                    if producer_ready:
                        try:
                            require_record_audio_barrier(row)
                        except ValueError:
                            producer_ready = False
                    eager = (
                        record_notes_eager_enabled()
                        and recent_native_record_notes(session.job, now)
                        and not hold.get('held')
                        and producer_ready
                    )
                    due_at = now if eager else now + settle_seconds()
                    hold_owns_delay = producer_ready and processing_hold.FIELD in row
                    if hold_owns_delay:

                        def sealed_record(row=row, canonical=canonical):
                            # Every unit of this record is projected by now and this job
                            # carries the row's current upload: the barrier is the proof.
                            proven = bool(
                                capture_end.enabled()
                                and session.job.get('record_input_upload_revision') is not None
                                and capture_end.seal_barrier(row) is None
                            )
                            if proven:
                                sealed_proofs.append(canonical)
                            return proven

                        # The transcript arrival already started this clock.
                        # Do not add another settle after its absolute deadline.
                        # Only clocks are needed here: raw Firestore transcript
                        # fields may be encrypted. The consumer owns fingerprints.
                        _, held_until = (
                            processing_hold.admission(
                                {
                                    'finished_at': row.get('finished_at'),
                                    'smart_merge': row.get('smart_merge') or {},
                                    processing_hold.FIELD: {
                                        key: hold.get(key)
                                        for key in ('pending_since', 'last_content_at', 'upload_watermark_at')
                                    },
                                },
                                {'first_pending_at': now},
                                now=now,
                                end_proven=sealed_record,
                            )
                            if processing_hold.enabled_for(row)
                            else ('ready', None)
                        )
                        due_at = now if held_until is None else held_until
                    wake = outbox.enqueue(
                        reprocess.key(binding.owner_id, canonical),
                        binding.owner_id,
                        {
                            'conversation_id': canonical,
                            'language': binding.language or row.get('language') or 'en',
                            'record_notes_producer': {
                                'conversation_id': binding.target_conversation_id or canonical,
                                'revision': session.job.get('record_input_upload_revision'),
                            },
                            'record_notes_processing_hold': (
                                {'merge_first': bool(hold.get('merge_first'))}
                                if hold_owns_delay and processing_hold.enabled_for(row)
                                else None
                            ),
                        },
                        due_at,
                        tx=_ClientTransaction(self.client, transaction),
                        now=now,
                        coalesce='min' if eager or hold_owns_delay else 'max',
                        snapshot_summary=True,
                        eager_if_unheld=eager,
                        processing_hold_deadline=hold_owns_delay,
                        pending_writes=notes_writes,
                        content_at=max((receipt.get('persisted_at') or 0 for receipt in receipts), default=0),
                    )
                    if wake.wake_token:
                        notes_wakes.append((outbox, wake.row_id, wake.wake_token))
                for ref, row in notes_writes:
                    transaction.set(ref, row)
                if len(outputs) > 128:
                    transaction.update(
                        session.ledger_ref, {'record_notes_prepared_outputs': sorted(prepared | set(outputs[:128]))}
                    )
                    return None, False, 0
            elif capture_end.enabled() and binding.record_origin and not binding.partial_record and not source_deleted:
                # Every unit of the record landed. A sealed live record without
                # notes needs no first-summary deadline: its obligation is due
                # now, and the wake follows the ledger's ``transcribed`` below.
                outbox = FirestoreEnrichmentOutbox(self.client)
                writes = []
                for canonical in sorted(set(new + updated)):
                    if capture_end.seal_barrier(conversation_rows.get(canonical) or {}) is None:
                        row_id = reprocess.key(binding.owner_id, canonical)
                        tx = _ClientTransaction(self.client, transaction)
                        token = outbox.expedite(row_id, now=now, tx=tx, pending_writes=writes)
                        if token:
                            notes_wakes.append((outbox, row_id, token))
                for ref, data in writes:
                    transaction.set(ref, data)
            if (
                (native_manual_candidate or native_silent_finish)
                and target
                and upload_revision is not None
                and (
                    (set(new + updated) == {target} and seconds > 0)
                    or (native_silent_finish and seconds == 0 and set(new + updated) <= {target})
                )
            ):
                ready_patch = native_finish.ready_patch(
                    conversation_rows.get(target) or {}, upload_revision, sealed_at, now
                )
                if ready_patch:
                    ready_ref = (
                        self.client.collection('users')
                        .document(binding.owner_id)
                        .collection('conversations')
                        .document(target)
                    )
                    stage_conversation_flow(transaction, conversation_rows.get(target) or {}, ready_patch)
                    transaction.update(ready_ref, ready_patch)
                    native_manual_wakes.append((target, upload_revision))
            if prepared_finish is not None:
                ref, finish_receipt = prepared_finish
                transaction.update(ref, {native_finish_transcript.FIELD: finish_receipt})
                committed_transaction = transaction
            if finish_update and recording_ref is not None:
                stage_conversation_flow(transaction, finish_prior, finish_update)
                transaction.update(recording_ref, finish_update)
                finish_resolution.append((recording_ref.id, finish_outcome))
            if not source_deleted:
                committed_steps = self._commit_usage(
                    transaction, session.ledger_ref, session.ledger, binding, completion_accounting, seconds, now
                )
            from database.sync_ledger import complete_batch_projection_in_transaction

            archive_links.publish(transaction, archive_rows, result, session.ledger.get('result'), completed_at=now)
            complete_batch_projection_in_transaction(
                transaction,
                session.ledger_ref,
                session.ledger,
                binding.job_id,
                result,
                datetime.fromtimestamp(now, timezone.utc),
                run_token=binding.run_token,
                run_epoch=binding.run_epoch,
            )
            if recovered_session is not None:
                transaction.update(*recovered_session)
            coalescing_completion.write(transaction, members, result, now)
            for sibling in live_siblings:
                # All assignment/enrichment receipts now exist. Wake held
                # siblings in the same durable completion, including a crash
                # before client publication or completion retention.
                transaction.update(
                    self.ref('results', sibling),
                    {
                        'projection_state': 'ready',
                        **projection_finish_state_fields(
                            'ready', now, async_projection=sibling_policies[sibling].async_projection
                        ),
                    },
                )
                transaction.update(self.ref('jobs', sibling), {'client_status': 'completed', 'client_result': result})
            landed_row = conversation_rows.get(cid) if cid else None
            if (
                binding.record_origin
                and not binding.partial_record
                and not source_deleted
                and landed_row is not None
                and sealed_at
                and landed_row.get('record_sealed_at') == sealed_at
                and landed_row.get(capture_end.UNITS_LANDED_FIELD) != sealed_at
            ):
                # Every unit of this seal landed, committed with the sibling completion: the durable proof the v3
                # successor hold releases on (database/conversations_v3._capture_landed); the ledger's transcribed,
                # written after this commit, is best-effort. Last in the transaction: the row was read above.
                recording = self.client.collection('users').document(binding.owner_id).collection('conversations')
                transaction.update(recording.document(cid), {capture_end.UNITS_LANDED_FIELD: sealed_at})
                landed = True
            return result, True, captured_seconds

        with (
            nullcontext()
            if accounting is None or accounting.get('source_deleted')
            else writing('usage_month_cache', binding.owner_id)
        ):
            try:
                result, changed, seconds = self.run(commit, policy=policy)
            except late_part.ProofLost:
                # Leave a timed-out transaction behind. All normal completion fences still run.
                accounting = accounting['ordinary']
                result, changed, seconds = self.run(commit, policy=policy)
        if (
            binding.partial_record
            and 'fair_use_seconds' in completion_accounting
            and result is not None
            and result.get('reason_code') != 'source_deleted'
        ):
            # A replay must follow the winner's ledger even if this worker prepared a different charge.
            steps, times = committed_steps or charge_chain(completion_upload)
            record_speech_steps(binding, completion_accounting['source'], steps, times, now)
        if landed:
            # Only the committed seal can prove a repeat. Never wait for usage on the notes path.
            try:
                postprocess_executor.submit(go_usage.publish_quietly, binding.owner_id)
            except Exception:
                logger.warning('event=go_usage_publish outcome=submit_failed')
        if changed:
            from utils.batch_pipeline.idle_metrics import observe_billing

            observe_billing(completion_accounting, now)
        native_finish_transcript.observe(finish_receipt, committed_transaction)
        if completion_upload.get('end_checkpoint') and is_valid_completed_sync_content_result(result):
            from utils.conversations.end_checkpoint_receipt import batch_completed

            batch_completed(
                dict(
                    uid=binding.owner_id,
                    target_conversation_id=binding.target_conversation_id,
                    **completion_upload['end_checkpoint'],
                ),
                result,
                result['total_segments'],
            )
        # Only a first durable publication owns the upload sample. Observe it
        # before post-commit work that could fail and leave a replay to finish.
        observe_completion(
            completion_upload,
            delivered_uploads,
            merged=bool(coalescing_receipts),
            changed=changed,
            result=result,
            now=now,
            published_at=time(),
        )
        if changed and not binding.native_record and experiment('receipt_long_poll', binding.owner_id):
            # Experiment receipt_long_poll: the upload's durable status just became completed.
            # Wake its waiters now that the ledger is committed, as a finished legacy job does.
            self._wake_receipt_waiters(binding, coalescing_receipts)
        if finish_resolution:
            recording_id, outcome = finish_resolution[0]
            v3_metrics.FINISH_NO_POINTER.labels(outcome).inc()
            if outcome == 'whole_record_consumed':
                v3_triggers.enqueue_pending(binding.owner_id, source='manual_end', manual_end_id=recording_id)
        if changed:
            # Before any notes wake: the woken callback's seal proof reads this stage.
            self._observe_transcription(binding, now, completion_accounting, result)
            order = completion_accounting.get('tail_sibling_order')
            if order and not completion_accounting.get('source_deleted'):
                tail_priority_metrics.SIBLING_ORDER.labels(order).inc()
        if changed and native_manual_wakes:
            from utils.conversations.v3.triggers import wake_native_manual_ready

            for cid, revision in native_manual_wakes:
                wake_native_manual_ready(binding.owner_id, cid, revision)
        for _ in sealed_proofs:
            capture_end.record_proof('sealed')  # Once per committed proof, never per retry.
        for outbox, row_id, token in notes_wakes:
            self._wake_notes(outbox, row_id, token)
        self._mirror(binding, coalescing_receipts)
        if result is not None and result.get('reason_code') != 'source_deleted':
            self._settle_allowance(binding, now, completion_accounting, binding.segment_ids)
        if changed:
            if result.get('reason_code') == 'source_deleted':
                SOURCE_DELETED_JOBS.inc()
                logger.info('event=batch_projection action=completion outcome=source_deleted')
            if result.get('speech_detected_no_text') is True:
                lane = 'backfill' if completion_upload.get('lane') == 'backfill' else 'fresh'
                OMI_SYNC_SPEECH_DETECTED_NO_TEXT_COMPLETIONS_TOTAL.labels('batch', lane).inc()
            record_correctness('projection_completed', seconds=seconds)
        return result

    def _visible(
        self, transaction, binding: ProjectionBinding, receipts, *, source_deleted=False, rows_out=None
    ) -> tuple[list[str], list[str]]:
        """Earlier receipt IDs can have become bridge donors. Follow the same
        server redirects, retaining only visible canonical IDs."""
        # Both full and partial completion pass their aggregated receipts here.
        if source_deleted or any(receipt.get('disposition') == 'source_deleted' for receipt in receipts):
            if not projection_source_deleted_enabled():
                raise ProjectionBlocked('privacy disposition requires a source deletion tombstone')
            return [], []
        mapped = []
        outputs = [output for receipt in receipts for output in (receipt.get('size_rollover_outputs') or [receipt])]
        for receipt in outputs:
            cid = receipt.get('conversation_id')
            original_id = cid
            seen = set()
            while cid:
                if cid in seen or len(seen) >= 128:
                    raise ProjectionBlocked('projection redirect cycle or bound exceeded')
                seen.add(cid)
                row = (
                    self.client.collection('users')
                    .document(binding.owner_id)
                    .collection('conversations')
                    .document(cid)
                    .get(transaction=transaction)
                    .to_dict()
                    or {}
                )
                if not row or (row.get('deleted') and not row.get('sync_merged_into')):
                    raise ProjectionBlocked('projected conversation deleted')
                target = row.get('sync_merged_into')
                if rows_out is not None and (not target or cid == binding.target_conversation_id):
                    rows_out[cid] = row
                if not target:
                    break
                cid = target
            if cid:
                mapped.append((cid, receipt['created'] and cid == original_id))
        new = sorted({cid for cid, created in mapped if created})
        updated = sorted({cid for cid, created in mapped if not created})
        return new, updated

    def _commit_usage(self, transaction, ledger_ref, ledger, binding, accounting, seconds, now):
        return commit_usage(
            self.client, transaction, ledger_ref, ledger, binding, accounting, seconds, now, queue_increment
        )

    def complete_partial(
        self, binding: ProjectionBinding, now: float, accounting: dict
    ) -> tuple[dict, list[float]] | None:
        """Terminal partial once every unprojected unit is held with no recovery path left.

        Projected siblings are published under the completion's redirect and
        privacy fences; held units keep their state, intents and retained audio,
        so a reviewed redrive can still recover them and the ordinary completion
        then upgrades the row. Usage covers projected speech only. Returns the
        result and the durable charge step (previous, committed seconds), the
        same on a replay, or None while any sibling can still change or nothing
        is held.
        """

        finish_receipt = committed_transaction = None

        @firestore.transactional
        def commit(transaction):
            nonlocal finish_receipt, committed_transaction
            finish_receipt = committed_transaction = None
            ledger_ref = sync_content_ledger_ref(self.client, binding.owner_id, binding.content_id)
            ledger = ledger_ref.get(transaction=transaction).to_dict() or {}
            if ledger.get('status') == 'completed':
                return None, False, []
            if (
                ledger.get('dispatch_protocol') != 'batch_v1'
                or ledger.get('batch_pipeline')
                != {
                    'protocol_version': 1,
                    'namespace': self.store.namespace,
                    'segment_ids': list(binding.segment_ids),
                }
                or not batch_projection_ledger_owner_matches(
                    ledger, binding.job_id, binding.run_token, binding.run_epoch
                )
            ):
                raise ProjectionBlocked('content ledger owner lost')
            check_retained_target(self.client, transaction, binding)
            archive_rows = archive_links.prepare(self.client, transaction, binding, ledger)
            receipts, seconds, held = [], 0.0, 0
            settled_ids = []
            finish_jobs = []
            source_deleted = False
            erased_count = terminal_empty_count = missing_count = 0
            for sibling in binding.segment_ids:
                job = self.ref('jobs', sibling).get(transaction=transaction).to_dict() or {}
                entry = self.ref('results', sibling).get(transaction=transaction).to_dict() or {}
                if entry.get('projection_state') == 'erased':
                    if entry.get('owner_key') != owner_key(binding.owner_id) or entry.get('segment_id') != sibling:
                        raise ProjectionBlocked('erased sibling owner mismatch')
                    receipts.append({'state': 'ready', 'conversation_id': None, 'created': False})
                    erased_count += 1
                    continue
                if not job.get('projection_binding') or normalized_binding(job['projection_binding']) != binding:
                    raise ProjectionBlocked('sibling binding mismatch')
                if job.get(native_finish_transcript.UNIT_IDENTITY):
                    finish_jobs.append(job)
                parts = entry.get('projection_parts')
                # A held entry can still contain a settled deletion part. Do
                # not lose its privacy fence when skipping its output below.
                source_deleted = source_deleted or any(
                    part.get('disposition') == 'source_deleted'
                    for part in (parts.values() if parts else [entry.get('projection') or {}])
                )
                if not entry and held_without_recovery(job):
                    held += 1
                    missing_count += artifact_missing(job)
                    continue
                if entry and assignment_held_without_recovery(job, entry):
                    held += 1
                    continue
                receipt = entry.get('projection') or {}
                if receipt.get('state') != 'ready':
                    return None, False, []
                if entry.get('result', {}).get('outcome') == 'no_recoverable_speech':
                    terminal_empty_count += 1
                seconds += receipt.get('speech_seconds', 0.0)
                settled_ids.append(sibling)
                parts = entry.get('projection_parts')
                receipts.extend(parts.values() if parts else [receipt])
            if not held:
                return None, False, []
            new, updated = self._visible(transaction, binding, receipts, source_deleted=source_deleted)
            # Re-read canonical deletion fences before publishing any visible IDs.
            assert_batch_write_allowed(
                self.client,
                transaction,
                binding.owner_id,
                conversation_ids=(*new, *updated),
                expected_generation=binding.privacy_generation,
            )
            result = {
                'new_memories': new,
                'updated_memories': updated,
                'failed_segments': held,
                'held_segments': held,
                'total_segments': len(receipts) + held,
                'errors': [],
                'outcome': 'partial',
            }
            if missing_count:
                # This publishes siblings while keeping the upload unacknowledged.
                result['reason_code'] = ARTIFACT_MISSING_REASON
            if source_deleted:
                result['reason_code'] = 'source_deleted'
            if terminal_empty_count:
                result['no_recoverable_speech_segments'] = terminal_empty_count
            superseded_count = sum(receipt.get('disposition') == 'superseded' for receipt in receipts)
            if superseded_count:
                result['superseded_segments'] = superseded_count
            # Keep the public partial byte-compatible across workers. The
            # waiting row alone needs evidence of suppressed destinations.
            archive_result = {
                **result,
                'erased_segments': erased_count,
                'privacy_deleted_segments': sum(r.get('privacy_reason') == 'conversation_deleted' for r in receipts),
                'deleted_output_segments': sum(r.get('disposition') == 'output_deleted' for r in receipts),
            }
            if ledger.get('status') == BATCH_PARTIAL_STATUS and ledger.get('result') == result:
                return (result, ([0.0], []) if source_deleted else charge_chain(ledger)), False, settled_ids
            if seconds != accounting['seconds']:
                raise ProjectionBlocked('speech accounting changed during completion')
            target = binding.target_conversation_id
            if (
                binding.native_record
                and binding.record_origin
                and not binding.partial_record
                and not source_deleted
                and len(finish_jobs) == len(binding.segment_ids)
                and target
            ):
                source = self.client.collection('users').document(binding.owner_id).collection('conversations')
                row = source.document(target).get(transaction=transaction).to_dict() or {}
                if native_finish_transcript.matches_seal(row, finish_jobs):
                    prepared_finish = native_finish_transcript.prepare(
                        self.client, transaction, binding, row, finish_jobs, (), 'terminal_failure'
                    )
                    if prepared_finish is not None:
                        ref, finish_receipt = prepared_finish
                        transaction.update(ref, {native_finish_transcript.FIELD: finish_receipt})
                        committed_transaction = transaction
            chain = charge_chain(ledger) if ledger.get('status') == BATCH_PARTIAL_STATUS else ([0.0], [])
            if not source_deleted:
                self._commit_usage(transaction, ledger_ref, ledger, binding, accounting, seconds, now)
            archive_links.publish(transaction, archive_rows, archive_result, ledger.get('result'), partial=True)
            complete_batch_partial_in_transaction(
                transaction,
                ledger_ref,
                ledger,
                binding.job_id,
                result,
                datetime.fromtimestamp(now, timezone.utc),
                run_token=binding.run_token,
                run_epoch=binding.run_epoch,
            )
            fair_use = accounting.get('fair_use_seconds', seconds)
            steps = ([0.0], []) if source_deleted else extend_chain(*chain, fair_use, now)
            return (result, steps), True, settled_ids

        with nullcontext() if accounting.get('source_deleted') else writing('usage_month_cache', binding.owner_id):
            outcome, changed, settled_ids = self.run(commit)
        native_finish_transcript.observe(finish_receipt, committed_transaction)
        if outcome is not None and outcome[0].get('reason_code') != 'source_deleted':
            self._settle_allowance(binding, now, accounting, settled_ids)
        if changed:
            from utils.batch_pipeline.idle_metrics import observe_billing

            observe_billing(accounting, now)
            logger.info('event=batch_held_partial outcome=completed held=%d', outcome[0]['held_segments'])
        return outcome


class _ClientTransaction:
    """A raw Firestore transaction with the client that owns it, for ``Outbox.enqueue(tx=...)``."""

    def __init__(self, client, transaction):
        self.client = client
        self.transaction = transaction
