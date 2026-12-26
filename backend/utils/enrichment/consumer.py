"""``QueueConsumer`` for ``OutboxKind.ENRICHMENT`` (contract (a)), served at ``POST /v2/enrichment/run``.

Mirrors ``utils.enrichment.outbox.run`` outcome for outcome, with every settlement going through the
``Outbox`` calls instead of in-line CAS writes:

| ``run`` status | Result | row write (by ``run_push``'s settle, or the consumer where kind-specific) |
|---|---|---|
| processed | DONE processed | ``ack``: retire, dormant receipt (``record_summary``) or re-arm on a newer version |
| superseded, no revision | DISCARDED superseded | ``ack`` (same finish rules) |
| superseded, retry revision | STALE superseded | consumer: ``repair`` re-arms with the repair fence |
| deferred (live target, missing) | DEFERRED not_due | ``defer`` at +120s |
| redirected | STALE redirected | consumer: ``custody.transfer_redirect`` moved the obligation |
| blocked (empty budget spent) | STALE empty_output_blocked | consumer: ``record_empty_failure`` retired it |
| v3 custody conflict | DEFERRED / DISCARDED v3_custody_conflict | ``defer`` twice, then ``ack`` holds the row |
| empty first summary | DEFERRED not_due (``empty_output``) | ``defer`` at +``ENRICHMENT_EMPTY_OUTPUT_BACKOFF_SECONDS`` (120s) |
| unreadable transcript | DISCARDED transcript_unreadable | ``ack`` parks dormant; ciphertext untouched |
| late words, switch off | DISCARDED late_words_off | ``ack``: retire, or keep the earlier summary's receipt |
| late words, over the day's limit | DEFERRED | the claim: due the next day, no lease or attempt (``late_words.admit``) |
| callback pending | RETRY callback_pending | ``release``: 409, the queue retry claims again |
| transient Firestore / gateway fault | RETRY dependency_warming | ``release``: 409, the queue retry claims again |

A consumer-side write leaves nothing for ``run_push`` to settle, so it reports STALE: this delivery no
longer owns a lease. Every lease heartbeats (120s lease, 30s beat), so a long summary never outlives it, up
to a 1500s hold cap after which a hung callback's lease lapses for the sweep to re-wake.
"""

from __future__ import annotations
from utils.observability.delivery import record_delivery

import logging
import re
import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, ClassVar, Iterator

from fastapi import HTTPException

from database.outbox import Claim, OutboxKind, Outcome
from config.sync_reprocess import empty_output_backoff_seconds
from utils.enrichment.outbox import EMPTY_OUTPUT_DEFER_REASON, LIVE_DEFER_SECONDS, V3_CUSTODY_MAX_DEFERS
from utils.observability.reasons import ConsumerReason, RetryReason
from utils.observability import batch_rollout
from utils.workers.consumer import Result, Role, run_push
from utils.sync import processing_hold
from utils.sync.assignment_errors import SyncAssignmentConflict, SyncAssignmentConflictReason
from database.firestore_transaction_retry import is_transaction_retry_failure
from utils.enrichment import early_abort, held_backlog, late_words, tail_refresh
from config import held_backlog as held_backlog_policy
from utils.conversations.processing_trigger import held_summary_authorized
from utils.conversations.summary_delivery import field as summary_field, present as summary_present
from utils.llm import usage_tracker

logger = logging.getLogger(__name__)

_TRANSIENT_HTTP_STATUSES = frozenset({429, 500, 502, 503, 504})


def _transient_dependency(error: BaseException) -> bool:
    """A Firestore or LLM-gateway transport fault (typed, never message text), anywhere in the cause chain.

    Prod 11-03: Firestore ``Aborted`` on the conversation claim and gateway embedding 503s/read timeouts
    answered 500. A 500 keeps the 120s lease, so the queue's own retry is consumed as BUSY and the
    obligation waits for the maintenance sweep; a 409 releases the lease and the retry claims again.
    """
    import httpx
    from google.api_core import exceptions as google_errors

    transient = (
        google_errors.Aborted,
        google_errors.DeadlineExceeded,
        google_errors.InternalServerError,
        google_errors.ServiceUnavailable,
        google_errors.TooManyRequests,
        httpx.TimeoutException,
        httpx.NetworkError,
    )
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if is_transaction_retry_failure(current) or isinstance(current, transient):
            return True
        if isinstance(current, httpx.HTTPStatusError):
            return current.response.status_code in _TRANSIENT_HTTP_STATUSES
        current = current.__cause__ or current.__context__
    return False


# Public name for the age-gate route's dependency-fault check.
transient_dependency = _transient_dependency


def _fenced_redirect(uid: str, conversation_id: str) -> tuple[str, str | None]:
    """How a fenced run with custody settles: ('superseded', None), ('transfer', canonical) or ('defer', None).

    Mirrors the callback's entry rule: a row a merge redirected moves its custody to the canonical conversation,
    and a redirect that cannot be resolved (broken topology, a failed read) keeps the row deferred, never retired.
    A live row or a plain user deletion stays superseded.
    """
    from config.sync_reprocess import fence_redirect_transfer_enabled
    from database import conversations as conversations_db

    if not fence_redirect_transfer_enabled():
        return 'superseded', None
    try:
        row = conversations_db.get_conversation_raw_snapshot(
            uid, conversation_id, field_paths=['deleted', 'sync_merged_into']
        )
        if not row or not (row.get('deleted') and row.get('sync_merged_into')):
            return 'superseded', None
        canonical = conversations_db.resolve_sync_conversation_redirect(uid, conversation_id)
    except Exception as error:
        if _transient_dependency(error):
            raise  # A transient Firestore fault keeps the consumer's quick retry, not the custody backoff.
        logger.warning('event=sync_reprocess outcome=fence_redirect_unresolved exception_type=%s', type(error).__name__)
        return 'defer', None
    if isinstance(canonical, str) and canonical and canonical != conversation_id:
        return 'transfer', canonical
    return 'defer', None


def _cause(error: BaseException) -> str:
    # FirstSummaryCallbackPending carries fixed literals ('redirect target changed'); keep a bounded token.
    return re.sub(r'[^a-z0-9]+', '_', str(error).lower()).strip('_')[:40] or 'unspecified'


def _callback_pending(cause: str, now: float) -> Result:
    """Every callback_pending 409 names its cause: one reason covers four different waits."""
    logger.info('event=enrichment_consumer outcome=retry reason=callback_pending cause=%s', cause)
    return Result(Outcome.RETRY, RetryReason.CALLBACK_PENDING, available_at=now)


def _dependency_retry(error: Exception) -> Result | None:
    if not _transient_dependency(error):
        return None
    logger.warning('event=enrichment_consumer outcome=retry reason=dependency exception_type=%s', type(error).__name__)
    return Result(Outcome.RETRY, RetryReason.DEPENDENCY_WARMING, available_at=time.time())


def _empty_output_deferred(empty_at: float) -> Result:
    """Re-arm an empty first summary instead of letting Cloud Tasks rerun the callback at once.

    The legacy ``sync_handler`` path already waits ``LIVE_DEFER_SECONDS``; the push consumer
    answered 409 with ``available_at=now``, so every empty output cost two immediate callback
    reruns (SCA-3667). ``ENRICHMENT_EMPTY_OUTPUT_BACKOFF_SECONDS=0`` restores that 409.

    ``empty_at`` is when the callback returned the empty result, never the delivery's entry
    clock: a callback that outlives the backoff must still get a full delay before its next
    wake, or the defer lands in the past and the queue retries at once.
    """
    backoff = empty_output_backoff_seconds()
    if backoff <= 0:
        return _callback_pending('empty_output', empty_at)
    logger.info('event=enrichment_consumer outcome=deferred reason=empty_output backoff_s=%d', backoff)
    return Result(
        Outcome.DEFERRED,
        ConsumerReason.NOT_DUE,
        available_at=empty_at + backoff,
        defer_cause=EMPTY_OUTPUT_DEFER_REASON,
    )


@contextmanager
def _beating(
    heartbeat: Callable[[], bool], seconds: float, context: dict[str, Any] | None
) -> Iterator[threading.Event]:
    """Renew the lease until the block exits; ``lost`` is set when a renewal is refused.

    Renewal stops after ``max_hold_seconds``: a callback hung on a dependency then lets its lease lapse, so the
    maintenance sweep fences it and re-wakes the row, instead of heartbeating one obligation forever. A callback
    that finishes before the lease lapses still settles normally.
    """
    stopped, lost = threading.Event(), threading.Event()
    hold_until = time.monotonic() + EnrichmentConsumer.max_hold_seconds

    def renew() -> None:
        while not stopped.wait(seconds):
            if time.monotonic() >= hold_until:
                logger.warning(
                    'event=enrichment_heartbeat outcome=hold_cap max_hold_s=%.0f', EnrichmentConsumer.max_hold_seconds
                )
                return
            try:
                if not heartbeat():
                    lost.set()
                    return
                if context is not None:
                    context['lease_until'] = time.time() + EnrichmentConsumer.lease_seconds
            except Exception as error:
                logger.warning('event=enrichment_heartbeat outcome=error exception_type=%s', type(error).__name__)

    worker = threading.Thread(target=renew, name='enrichment-heartbeat', daemon=True)
    worker.start()
    try:
        yield lost
    finally:
        stopped.set()
        worker.join(timeout=2)


class EnrichmentConsumer:
    kind: ClassVar[OutboxKind] = OutboxKind.ENRICHMENT
    role: ClassVar[Role] = Role.WORKERS
    lease_seconds: ClassVar[float] = 120.0
    heartbeat_seconds: ClassVar[float] = 30.0
    # The 1500s dispatch deadline is the longest any wake may run; past it the callback is treated as hung.
    max_hold_seconds: ClassVar[float] = 1500.0

    def __init__(self, outbox: Any = None, process: Callable[..., Any] | None = None):
        if outbox is None:
            from database.outbox_firestore import ENRICHMENT_OUTBOX

            outbox = ENRICHMENT_OUTBOX
        self.outbox = outbox
        self._process = process

    def _callback(self) -> Callable[..., Any]:
        if self._process is not None:
            return self._process
        from utils.enrichment.callback import enrich_conversation

        return enrich_conversation

    def _held_summary(self, uid: str, conversation_id: str, language: str):
        """The one bounded, summary-only attempt a committed held-backlog charge paid for."""
        try:
            with held_summary_authorized(), usage_tracker.track_usage(uid, usage_tracker.Features.HELD_BACKLOG_SUMMARY):
                output = self._callback()(uid, conversation_id, language)
        except held_backlog_policy.OverBound:
            held_backlog.record('denied', 'too_long')
            raise
        except BaseException:
            held_backlog.record('failed')
            raise
        if output is not None and summary_field(output, 'discarded', False):
            held_backlog.record('discarded')
        elif output is not None and summary_present(summary_field(output, 'structured')):
            held_backlog.record('persisted')
        else:
            held_backlog.record('failed')
        return output

    def run_push(self, row_id: str, wake_token: str, *, now: float) -> Result:
        return run_push(self, self.outbox, row_id, wake_token, now=now)

    def process(self, claim: Claim, heartbeat: Callable[[], bool]) -> Result:
        token = batch_rollout.SUMMARY_SOURCE.set(batch_rollout.summary_source(claim.payload))
        try:
            with tail_refresh.track(claim.payload.get('tail_start_at')) as attempt:
                result = self._process_claim(claim, heartbeat)
            if attempt and not attempt.writing and result.reason == RetryReason.DEPENDENCY_WARMING:
                return Result(
                    Outcome.DEFERRED,
                    ConsumerReason.NOT_DUE,
                    available_at=attempt.retry_at,
                    defer_cause=tail_refresh.WARMING,
                )
            return result
        finally:
            batch_rollout.SUMMARY_SOURCE.reset(token)

    def _process_claim(self, claim: Claim, heartbeat: Callable[[], bool]) -> Result:
        # Covers every store/gateway call below, including the effects-only path and the empty-output strike.
        # A consumer-side write that already moved ownership makes the release refuse, so that settles STALE.
        row = {**claim.payload, 'uid': claim.owner_id}
        try:
            if late_words.switched_off(row):
                # Settle as before late words asked for notes: a delivered summary keeps its receipt.
                if row.get('summary_seen') and not self.outbox.record_summary(claim):
                    return Result(Outcome.STALE, ConsumerReason.STALE_TOKEN)
                return Result(Outcome.DISCARDED, ConsumerReason.LATE_WORDS_OFF)
            with late_words.applied(row):
                return self._deliver(claim, heartbeat)
        except Exception as error:
            if isinstance(error, SyncAssignmentConflict) and error.subtype == SyncAssignmentConflictReason.V3_CUSTODY:
                reason = ConsumerReason.V3_CUSTODY_CONFLICT
                if (claim.payload.get('v3_custody_defers') or 0) >= V3_CUSTODY_MAX_DEFERS:
                    return Result(Outcome.DISCARDED, reason)
                return Result(Outcome.DEFERRED, reason, available_at=time.time() + LIVE_DEFER_SECONDS)
            retry = _dependency_retry(error)
            if retry is None:
                raise
            return retry

    def _deliver(self, claim: Claim, heartbeat: Callable[[], bool]) -> Result:
        from config.summary_guarantee import ADMITTED_OWNER, preserves_admitted
        from database._client import get_firestore_client
        from database.summary_processing import record_empty_failure, EmptyFailureOutcome
        from utils.conversations import summary_delivery
        from utils.enrichment import outbox as rows
        from config.action_item_identity import enrichment_revision_race_retry_enabled
        from database.action_item_refresh import RefreshRevisionChanged
        from utils.enrichment.callback import SummaryClaimTooLarge, SyncConversationPersistenceFenced

        now = time.time()
        row: dict[str, Any] = {**claim.payload, 'uid': claim.owner_id, 'document_id': claim.row_id}
        uid, conversation_id, language = claim.owner_id, row['conversation_id'], row['language']

        from config.summary_guarantee import FIRST_WEEK_FORCED_POLICY_FIELD, FIRST_WEEK_FORCED_POLICY_ID

        first_week_forced = row.get(FIRST_WEEK_FORCED_POLICY_FIELD) == FIRST_WEEK_FORCED_POLICY_ID
        if first_week_forced:
            from config.summary_guarantee import first_week_forced_close_enabled

            if not first_week_forced_close_enabled():
                return Result(
                    Outcome.DEFERRED,
                    ConsumerReason.NOT_DUE,
                    available_at=now + LIVE_DEFER_SECONDS,
                    defer_cause='first_week_forced_close_disabled',
                )

        if row.get('effects_only'):
            from utils.conversations.lazy_enrichment import enrich_settled

            with _beating(heartbeat, self.heartbeat_seconds, None) as lost:
                try:
                    if 'go_eager_revision' in row:
                        enrich_settled(
                            uid,
                            conversation_id,
                            language,
                            eager_revision=row['go_eager_revision'],
                            source_snapshot=getattr(claim, 'held_source', None),
                        )
                    else:
                        enrich_settled(uid, conversation_id, language)
                except processing_hold.ProcessingDeferred as error:
                    if error.reason == rows.FINALIZATION_OWNER_REFUSAL:
                        return Result(
                            Outcome.DEFERRED,
                            ConsumerReason.NOT_DUE,
                            available_at=error.available_at,
                            defer_cause=error.reason,
                        )
                    return Result(Outcome.DEFERRED, ConsumerReason.NOT_DUE, available_at=error.available_at)
            if lost.is_set():
                return Result(Outcome.STALE, ConsumerReason.STALE_TOKEN)
            return Result(Outcome.DONE, ConsumerReason.PROCESSED)

        # Only a claim transaction that committed a prepaid charge sets this (database.outbox_firestore).
        held_grant = None if first_week_forced else getattr(claim, 'held_summary', None)
        summary_policy = rows.summary_policy_for(row)
        context: dict[str, Any] | None = (
            {'owner': claim.lease_token, 'lease_until': claim.lease_until}
            if (summary_policy and not row.get('summary_seen')) or row.get('sync_hold')
            else None
        )
        if context is not None:
            context.update(
                hold_oversized_claim=True,
                sync_hold=bool(row.get('sync_hold')),
                merge_hold=bool(row.get('merge_hold')),
                sync_hold_requested=bool(row.get('sync_hold_requested')),
                first_pending_at=row['first_pending_at'],
            )
            if row.get('deferred_reason') == 'open_live_target':
                context['deferred_since'] = row.get('deferred_since')
            held_source = getattr(claim, 'held_source', None)
            if self._process is None and held_source is not None and not first_week_forced:
                context['held_source_snapshot'] = held_source
        summary_seen = superseded = empty_blocked = False
        retry_revision = None
        lost = threading.Event()
        tokens = (
            summary_delivery.LANE_CONTEXT.set(row.get('summary_lane') or summary_delivery.lane({})),
            summary_delivery.PROCESS_CONTEXT.set(context),
            summary_delivery.ACCEPT_CONTEXT.set(row.get('first_pending_at')),
            summary_delivery.REPAIR_CONTEXT.set(row if row.get('summary_repair') else None),
            ADMITTED_OWNER.set(uid if preserves_admitted(row) else None),
        )
        try:
            with _beating(heartbeat, self.heartbeat_seconds, context) as lost:
                abort_token = early_abort.ACTIVE.set(True)
                try:
                    if first_week_forced:
                        from utils import funded_processing

                        with funded_processing.backlog_consent(uid, funded_processing.period_id()):
                            output = self._callback()(uid, conversation_id, language, first_week_forced=True)
                    elif held_grant is not None:
                        output = self._held_summary(uid, conversation_id, language)
                    else:
                        output = self._callback()(uid, conversation_id, language)
                finally:
                    early_abort.ACTIVE.reset(abort_token)
                if summary_policy:
                    summary_seen = output is not None and summary_delivery.present(
                        summary_delivery.field(output, 'structured')
                    )
                    discarded = (output is not None and summary_delivery.field(output, 'discarded', False)) or (
                        preserves_admitted(row) and bool(context and context.get('discarded'))
                    )
                    blocked = bool(context and context.get('blocked_reason'))
                    custody = bool(context and (context.get('redirect_to') or context.get('defer_reason')))
                    settled = discarded or bool(
                        context and (context.get('hold_skipped') or context.get('completed_go_revision'))
                    )
                    if output is None and preserves_admitted(row) and not settled and not blocked and not custody:
                        return _callback_pending('admitted_no_output', now)
                    if output is not None and not summary_seen and not settled and not blocked:
                        raise summary_delivery.SummaryOutputUnavailable('first-summary output is empty')
        except processing_hold.ProcessingDeferred as error:
            return Result(
                Outcome.DEFERRED, ConsumerReason.NOT_DUE, available_at=error.available_at, defer_cause=error.reason
            )
        except rows.FirstSummaryCallbackPending as error:
            return _callback_pending(_cause(error), now)
        except held_backlog_policy.OverBound:
            # No model call was made. The next claim cannot charge past the per-revision limit, then parks.
            return Result(
                Outcome.DEFERRED,
                ConsumerReason.NOT_DUE,
                available_at=now + LIVE_DEFER_SECONDS,
                defer_cause='held_summary_over_bound',
            )
        except SummaryClaimTooLarge:
            return Result(Outcome.DISCARDED, ConsumerReason.SUMMARY_CLAIM_TOO_LARGE)
        except rows.TranscriptUnreadable:
            # SCA-4178: the stored ciphertext cannot be decrypted, so rerunning this
            # delivery cannot produce a summary. Park the obligation on the FIRST delivery
            # with its counted reason (``ack`` retains it dormant) instead of answering a
            # 409 callback_pending that Cloud Tasks retries until the age gate. The
            # conversation, its ciphertext and any delivered summary are untouched, no
            # provider call was made, and a later content revision reopens the row.
            logger.info(
                'event=enrichment_consumer outcome=discarded reason=%s', ConsumerReason.TRANSCRIPT_UNREADABLE.value
            )
            return Result(Outcome.DISCARDED, ConsumerReason.TRANSCRIPT_UNREADABLE)
        except HTTPException as error:
            # Processing's HTTP contract for a failed LLM/provider/app step: retry without a fast 5xx.
            if not (error.status_code == 429 or error.status_code >= 500):
                raise
            logger.warning('event=enrichment_consumer outcome=retry reason=dependency status=%s', error.status_code)
            return Result(Outcome.RETRY, RetryReason.DEPENDENCY_WARMING, available_at=now)
        except summary_delivery.SummaryRepairSuperseded as error:
            superseded, retry_revision = True, error.retry_revision
        except RefreshRevisionChanged:
            # A sync write moved the conversation's revision while this run's LLM steps ran, so the action-item
            # refresh refused stale extraction. That is a correct race, not an unexpected failure. Keep the row
            # and its wake (not every revision bumper arms one) and rerun on the current revision.
            if not enrichment_revision_race_retry_enabled():
                raise
            logger.info('event=enrichment_consumer outcome=retry reason=persistence_fenced source=action_item_refresh')
            return Result(Outcome.RETRY, RetryReason.PERSISTENCE_FENCED, available_at=now)
        except SyncConversationPersistenceFenced:
            # #21968: the newer writer owns the conversation and marks its own obligation. A merge that
            # redirected this conversation while it ran is the exception: its custody (first summary, hold)
            # must move to the canonical conversation, exactly as before_notes' ConversationAbsorbed does.
            action, canonical = _fenced_redirect(uid, conversation_id) if context is not None else ('superseded', None)
            if context is not None and action == 'transfer':
                logger.info('event=sync_reprocess outcome=conversation_fenced redirect=transferred')
                context['redirect_to'] = canonical
            elif context is not None and action == 'defer':
                logger.info('event=sync_reprocess outcome=conversation_fenced redirect=unresolved')
                context['defer_reason'] = 'redirect_unresolved'
            else:
                logger.info('event=sync_reprocess outcome=conversation_fenced')
                superseded = True
        except summary_delivery.SummaryOutputUnavailable:
            if not context:
                # The row already holds a delivered summary (``summary_seen``),
                # so an empty reprocess output is not a delivery failure. Retrying
                # it forever would keep the wake alive for no user-visible gain.
                return Result(Outcome.DONE, ConsumerReason.PROCESSED)
            # The deferral clock starts when the callback returned empty, not when this
            # delivery was claimed: a slow callback must not eat its own backoff.
            empty_at = time.time()
            empty_outcome = record_empty_failure(
                get_firestore_client(),
                rows.COLLECTION,
                claim.row_id,
                claim.lease_token,
                claim.wake_token,
                expected_version=row.get('version'),
            )
            if empty_outcome is EmptyFailureOutcome.STALE:
                return Result(Outcome.STALE, ConsumerReason.STALE_TOKEN)
            if empty_outcome is EmptyFailureOutcome.SUPERSEDED:
                # New content landed while this attempt ran, so its empty output says
                # nothing about the current version: charge no strike and let the
                # newer content run now.
                logger.info('event=enrichment_consumer outcome=deferred reason=empty_output_superseded')
                return Result(
                    Outcome.DEFERRED,
                    ConsumerReason.NOT_DUE,
                    available_at=empty_at,
                    defer_cause='empty_output_superseded',
                )
            if empty_outcome is EmptyFailureOutcome.OWNER_MISMATCH:
                return Result(
                    Outcome.DEFERRED,
                    ConsumerReason.NOT_DUE,
                    available_at=empty_at + rows.LIVE_DEFER_SECONDS,
                    defer_cause='summary_owner_changed',
                )
            if empty_outcome is EmptyFailureOutcome.RETRY:
                return _empty_output_deferred(empty_at)
            if empty_outcome is EmptyFailureOutcome.UNAVAILABLE:
                # The strike write could not land, so nothing was recorded. Release the
                # lease for a bounded retry instead of failing the request; the row keeps
                # its debt and the next attempt records the strike.
                logger.warning('event=enrichment_consumer outcome=retry reason=empty_output_unavailable')
                return Result(Outcome.RETRY, RetryReason.DEPENDENCY_WARMING, available_at=now)
            record_delivery('summary', 'failed')
            empty_blocked = True
        finally:
            ADMITTED_OWNER.reset(tokens[4])
            summary_delivery.REPAIR_CONTEXT.reset(tokens[3])
            summary_delivery.ACCEPT_CONTEXT.reset(tokens[2])
            summary_delivery.PROCESS_CONTEXT.reset(tokens[1])
            summary_delivery.LANE_CONTEXT.reset(tokens[0])

        if lost.is_set():
            return Result(Outcome.STALE, ConsumerReason.STALE_TOKEN)
        if empty_blocked:
            return Result(Outcome.STALE, ConsumerReason.EMPTY_OUTPUT_BLOCKED)
        if context and context.get('redirect_to'):
            from utils.enrichment.custody import transfer_redirect

            try:
                pending = transfer_redirect(
                    claim.row_id, claim.wake_token, claim.lease_token, str(context['redirect_to']), now=now
                )
            except processing_hold.ProcessingDeferred as error:
                return Result(
                    Outcome.DEFERRED, ConsumerReason.NOT_DUE, available_at=error.available_at, defer_cause=error.reason
                )
            except rows.FirstSummaryCallbackPending as error:
                return _callback_pending('redirect_' + _cause(error), now)
            if pending is not None:
                rows.wake_row(pending)  # Transactional custody survives a lost enqueue acknowledgement.
            return Result(Outcome.STALE, ConsumerReason.REDIRECTED)
        if context and context.get('defer_reason'):
            return Result(
                Outcome.DEFERRED,
                ConsumerReason.NOT_DUE,
                available_at=context.get('defer_until', now + rows.LIVE_DEFER_SECONDS),
                defer_cause=str(context['defer_reason']),
            )
        if superseded:
            if retry_revision is not None:
                self.outbox.repair(claim, retry_revision, now=now)
                return Result(Outcome.STALE, ConsumerReason.SUPERSEDED)
            return Result(Outcome.DISCARDED, ConsumerReason.SUPERSEDED)
        if summary_policy and summary_seen and not self.outbox.record_summary(claim):
            return Result(Outcome.STALE, ConsumerReason.STALE_TOKEN)
        return Result(Outcome.DONE, ConsumerReason.PROCESSED)
