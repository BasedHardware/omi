import json
import logging
import struct
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timezone
from typing import Any, Dict, Literal, Optional

from fastapi.websockets import WebSocket

from database import conversation_finalization_jobs as finalization_jobs_db
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from models.finalization_owner import REFUSAL as FINALIZATION_OWNER_REFUSAL
from services.conversation_finalization import final_attempt_failed
from utils.byok import set_validated_byok_keys
from utils.cloud_tasks import get_listen_finalization_tasks_max_attempts
from utils.llm.finalization_notes_operation import finalization_notes_operation
from utils.llm.gateway_error_contract import byok_failure_class_of
from utils.metrics import LISTEN_FINALIZATION_RETRIES_TOTAL
from config.conversation_processing_retry import (
    TRANSIENT_PROCESSING_FAILURE,
    finalization_attempt_is_terminal,
)
from utils.conversations.processing_retry import processing_failure_code
from utils.conversations import lifecycle as lifecycle_service
from utils.conversations.finalizer import (
    ConversationFinalizationDisposition,
    ConversationFinalizationError,
    finalize_persisted_conversation,
)
from utils.durable_queue_policy import ProcessOutcome, QueuePolicy, decide_attempt
from utils.executors import db_executor, run_blocking
from utils.observability.fallback import record_fallback
from utils.observability.finalization import finalization_diagnostic_id
from utils.observability.journeys import (
    record_capture_finalization_terminal,
    record_conversation_finalization_client_terminal,
)

logger = logging.getLogger('routers.pusher')

FINALIZATION_RESULT_PROTOCOL_LEGACY = 1
FINALIZATION_RESULT_PROTOCOL_V2 = 2


def _processing_attempt_number(failed_processing_attempts: int) -> int:
    """Return the 1-based attempt index for this processing try.

    ``claim_finalization_job`` no longer burns the budget on lease handoffs;
    ``attempt_count`` is failed processing so far. This try is the next one.
    """
    return max(int(failed_processing_attempts), 0) + 1


def _attempt_is_terminal(attempt_count: int, failure_code: str) -> bool:
    """One terminality rule for the dead-letter decision and the fanout's drop guard.

    The queue substrate owns the attempt budget; the shared processing rule adds
    the deterministic burst, so both must agree or a guard keyed on one misses
    the dead-letter decided by the other.
    """
    this_try = _processing_attempt_number(attempt_count)
    max_attempts = get_listen_finalization_tasks_max_attempts()
    budget_spent = decide_attempt(
        attempt_count=this_try,
        outcome=ProcessOutcome.retry(failure_code, reason=failure_code),
        policy=QueuePolicy(max_attempts=max_attempts),
        now=datetime.now(timezone.utc),
    ).terminal
    return budget_spent or finalization_attempt_is_terminal(this_try, max_attempts, failure_code)


async def process_conversation_task(
    uid: str,
    conversation_id: str,
    language: str,
    websocket: WebSocket | None = None,
    byok_keys: Optional[Dict[str, str]] = None,
    finalization_job_id: Optional[str] = None,
    dispatch_generation: Optional[int] = None,
    client_kind: str = 'unknown',
    finalization_result_protocol: int = FINALIZATION_RESULT_PROTOCOL_LEGACY,
    *,
    background_rollover: bool = False,
    on_result: Callable[[Dict[str, Any]], Awaitable[None]] | None = None,
) -> None:
    """Process a leased conversation job and send a minimal result to listen.

    `byok_keys` is forwarded from the listen service. When present, LLM and
    STT calls made inside process_conversation route through the user's own
    provider keys instead of Omi's env keys.
    """
    if byok_keys:
        # Listen already validated these against enrollment; mark them validated
        # so the LLM/STT clients inside process_conversation route through them.
        set_validated_byok_keys(byok_keys, uid)

    async def send_result(result: Dict[str, Any]) -> None:
        """Attempt the optional live acknowledgement after durable work.

        The Firestore finalization transition is authoritative. A listener can
        close after handing opcode 104 to pusher, so a failed result write must
        never turn an already-completed durable job into a worker failure.
        """
        try:
            if on_result is not None:
                await on_result(result)
            elif websocket is not None:
                await websocket.send_bytes(struct.pack("I", 201) + json.dumps(result).encode("utf-8"))
        except Exception:
            logger.info(
                'pusher finalization result undeliverable after source close uid=%s conversation=%s',
                uid,
                conversation_id,
            )
            record_fallback(
                component='pusher', from_mode='none', to_mode='none', reason='unavailable', outcome='degraded'
            )

    def record_completed(outcome: Literal['success', 'stale'], claim: Mapping[str, Any]) -> None:
        # The transaction has committed. Optional journey publication cannot
        # release that completed lease or re-enter the processing transaction.
        try:
            record_capture_finalization_terminal(outcome, claim.get('created_at'))
            record_conversation_finalization_client_terminal(
                'cancelled' if outcome == 'stale' else outcome, claim, client_kind=client_kind
            )
        except Exception:
            record_fallback(
                component='pusher', from_mode='none', to_mode='none', reason='unavailable', outcome='degraded'
            )

    job_id: Optional[str] = None
    generation: Optional[int] = None
    lease_epoch: Optional[int] = None
    attempt_count: int = 0

    async def record_failure(failure_code: str) -> str:
        """Release the lease and return its durable disposition.

        Inline dispatch has no Cloud Tasks worker to exhaust the attempt budget,
        so the claimed attempt count is the only bound on a deterministically
        failing job. Without a terminal state the conversation would stay
        `processing` forever and be re-finalized by every later session.
        """
        if job_id is None or generation is None or lease_epoch is None:
            return 'conflict'
        this_try = _processing_attempt_number(attempt_count)
        terminal = _attempt_is_terminal(attempt_count, failure_code)
        try:
            if terminal:
                return await run_blocking(
                    db_executor,
                    final_attempt_failed,
                    job_id,
                    generation,
                    lease_epoch,
                    this_try,
                    failure_code=failure_code,
                )
            await run_blocking(
                db_executor,
                finalization_jobs_db.mark_finalization_retryable,
                job_id,
                generation,
                lease_epoch,
                failure_code,
            )
            LISTEN_FINALIZATION_RETRIES_TOTAL.inc()
        except Exception:
            logger.error(
                'pusher finalization recovery update failed uid=%s conversation=%s failure=%s terminal=%s',
                uid,
                conversation_id,
                failure_code,
                terminal,
            )
            record_fallback(
                component='pusher', from_mode='none', to_mode='none', reason='unavailable', outcome='degraded'
            )
            return 'conflict'
        return 'retry'

    try:
        if not finalization_job_id or dispatch_generation is None:
            # Every finalization request must be mediated by the Firestore
            # owner.  Accepting the legacy frame would allow a pending pusher
            # session to bypass the durable claim and double-process work.
            await send_result({'conversation_id': conversation_id, 'error': 'durable_job_required'})
            return

        job_id = finalization_job_id
        generation = dispatch_generation

        claim = await run_blocking(
            db_executor,
            finalization_jobs_db.claim_finalization_job,
            job_id,
            generation,
            allow_byok=bool(byok_keys),
            expected_uid=uid,
            expected_conversation_id=conversation_id,
        )
        claim_status = claim['status']
        if claim_status == 'fenced':
            await send_result({'conversation_id': conversation_id, 'fenced': True})
            return
        if claim_status == 'completed':
            await send_result({'conversation_id': conversation_id, 'success': True})
            return
        if claim_status == 'stale_generation':
            # The generation-aware response is opt-in so either side can be
            # rolled out first. Legacy listeners treat unknown non-terminal
            # errors as their existing bounded retry path; only a v2 listener
            # can safely match and drop the superseded pending generation.
            result: Dict[str, Any] = {
                'conversation_id': conversation_id,
                'error': 'job_stale_generation',
                'terminal': False,
            }
            if finalization_result_protocol >= FINALIZATION_RESULT_PROTOCOL_V2:
                result['dispatch_generation'] = generation
            await send_result(result)
            return
        if claim_status != 'claimed':
            await send_result(
                {
                    'conversation_id': conversation_id,
                    'error': f'job_{claim_status}',
                    # A dead-lettered job is never actionable again; telling the
                    # live session it is terminal stops it from re-requesting.
                    'terminal': claim_status == FINALIZATION_OWNER_REFUSAL
                    or claim_status in finalization_jobs_db.TERMINAL_JOB_STATUSES,
                }
            )
            return
        attempt_count = claim['attempt_count']
        lease_epoch = claim['lease_epoch']
        if lease_epoch is None:
            logger.error(
                'pusher finalization claim returned no lease epoch uid=%s conversation=%s', uid, conversation_id
            )
            await send_result({'conversation_id': conversation_id, 'error': 'processing_failed'})
            return

        try:
            with finalization_notes_operation(job_id, claim.get('notes_gateway_protocol'), claim.get('created_at')):
                disposition = await finalize_persisted_conversation(
                    uid,
                    conversation_id,
                    language,
                    finalization_job_id=job_id,
                    dispatch_generation=generation,
                    lease_epoch=lease_epoch,
                    background_structure=background_rollover and not byok_keys,
                    # A retryable app-delivery failure classifies transient: drop it
                    # on exactly the attempt where it would otherwise dead-letter.
                    final_attempt=_attempt_is_terminal(attempt_count, TRANSIENT_PROCESSING_FAILURE),
                )
        except (BatchPrivacyBlocked, ConversationFinalizationError) as error:
            refusal = error if isinstance(error, BatchPrivacyBlocked) else error.__cause__
            if not isinstance(refusal, BatchPrivacyBlocked):
                raise
            completed = await run_blocking(
                db_executor,
                finalization_jobs_db.mark_finalization_fenced,
                job_id,
                generation,
                lease_epoch,
                privacy_reason=refusal.reason,
            )
            if not completed:
                await send_result({'conversation_id': conversation_id, 'error': 'job_completion_conflict'})
                return
            logger.warning(
                'pusher finalization dropped job_hash=%s failure=%s reason=%s',
                finalization_diagnostic_id(job_id),
                finalization_jobs_db.BATCH_PRIVACY_BLOCKED,
                refusal.reason.value,
            )
            delivered = claim.get('fanout_completed', False)
            record_completed('success' if delivered else 'stale', claim)
            await send_result({'conversation_id': conversation_id, 'success' if delivered else 'fenced': True})
            return

        if disposition == ConversationFinalizationDisposition.deferred:
            await send_result({'conversation_id': conversation_id, 'error': 'job_queued', 'terminal': False})
            return
        if disposition == ConversationFinalizationDisposition.fenced:
            completed = await run_blocking(
                db_executor,
                lifecycle_service.complete_fenced_finalization,
                job_id,
                generation,
                lease_epoch,
            )
        else:
            completed = await run_blocking(
                db_executor,
                finalization_jobs_db.mark_finalization_completed,
                job_id,
                generation,
                lease_epoch,
            )
        if not completed:
            await send_result({'conversation_id': conversation_id, 'error': 'job_completion_conflict'})
            return
        if disposition == ConversationFinalizationDisposition.fenced:
            record_completed('stale', claim)
            await send_result({'conversation_id': conversation_id, 'fenced': True})
            return
        record_completed('success', claim)
        await send_result({'conversation_id': conversation_id, 'success': True})
    except ConversationFinalizationError as error:
        failure_code = processing_failure_code(error) if error.code == 'processing_failed' else error.code
        failure_disposition = await record_failure(failure_code)
        terminal = failure_disposition == 'dead_letter'
        byok_class = byok_failure_class_of(error)
        # Severity follows the fault origin, mirroring the session-side
        # reclassification of the will-retry branch (listen_pusher_session,
        # FC-request-input-rejection-escapes-as-server-fault): a non-terminal
        # failure stays armed for bounded retry — healthy in-flight work —
        # while terminal dead-lettering is the genuine fault signal at ERROR.
        # A BYOK provider failure is the user's own account state even at
        # terminality; it keeps the structured WARNING, never ERROR.
        log = logger.error if terminal and byok_class is None else logger.warning
        log(
            'pusher finalization failed uid=%s conversation=%s failure=processing_failed terminal=%s '
            'byok=%s failure_class=%s',
            uid,
            conversation_id,
            terminal,
            byok_class is not None,
            byok_class or 'none',
        )
        try:
            await send_result(
                {
                    'conversation_id': conversation_id,
                    'error': 'job_queued' if failure_disposition == 'requeued' else failure_code,
                    'terminal': terminal,
                }
            )
        except Exception:
            pass
    except Exception as error:
        failure_code = processing_failure_code(error)
        failure_disposition = await record_failure(failure_code)
        terminal = failure_disposition == 'dead_letter'
        log = logger.error if terminal else logger.warning
        log(
            'pusher finalization task failed uid=%s conversation=%s failure=worker_failed terminal=%s',
            uid,
            conversation_id,
            terminal,
        )
        try:
            await send_result(
                {
                    'conversation_id': conversation_id,
                    'error': 'job_queued' if failure_disposition == 'requeued' else failure_code,
                    'terminal': terminal,
                }
            )
        except Exception:
            pass
