"""Durable voice-learning retry coordinator for labeled conversations.

Finalization, sync, audio upload and reprocess schedule one fail-open pass
that claims the conversation's persisted learning jobs — committed atomically
with each label — and drives them to a terminal outcome. No task worker, no
queue: one coroutine with a per-pass job bound and a total deadline. The
process-local in-flight set only skips duplicate scheduling; storage is the
authority, so a restart between label and teaching loses nothing.
"""

import asyncio
import logging
from typing import Any, Mapping, Optional

from database import speaker_learning_jobs as learning_jobs_db
from utils.executors import db_executor, run_blocking, start_background_task
from utils.observability.fallback import record_fallback
from utils.speaker_identification import extract_speaker_samples
from utils.speaker_auto_enroll import enroll

logger = logging.getLogger(__name__)

VOICE_LEARNING_JOB_MAX_PER_PASS = 5
VOICE_LEARNING_RETRY_DEADLINE_SECONDS = 45
VOICE_LEARNING_RETRY_MAX_IN_FLIGHT = 16

_in_flight_retries: set = set()


async def _finish(
    uid: str, conversation_id: str, job: Mapping[str, Any], outcome: str, *, task_delivery: bool = False
) -> None:
    try:
        applied = await run_blocking(
            db_executor,
            learning_jobs_db.finish_job,
            uid,
            conversation_id,
            job['job_id'],
            job['lease_token'],
            outcome,
            accept_terminal=task_delivery,
        )
        if task_delivery and not applied:
            raise RuntimeError('speaker learning claim changed before settlement')
    except Exception as error:
        if task_delivery:
            raise
        logger.warning('speaker_voice_learning finish failed exception_type=%s', type(error).__name__)


async def _execute_job(uid: str, conversation_id: str, job: Mapping[str, Any]) -> str:
    try:
        if job.get('target') == 'owner':
            from utils.speaker_tag_prompts.service import store_owner_voice_sample

            return await store_owner_voice_sample(
                uid,
                conversation_id,
                list(job.get('segment_ids') or []),
                card_generation=job.get('card_generation'),
            )
        try:
            vector_outcome = await run_blocking(
                db_executor,
                enroll,
                uid,
                job.get('person_id') or '',
                conversation_id,
                list(job.get('segment_ids') or []),
            )
        except Exception as error:
            logger.warning('speaker_auto_enroll failed exception_type=%s', type(error).__name__)
            record_fallback(
                component='speaker_learning',
                from_mode='vector',
                to_mode='verified_audio',
                reason='other',
                outcome='degraded',
            )
            vector_outcome = None
        if vector_outcome is not None:
            return vector_outcome
        return await extract_speaker_samples(
            uid,
            job.get('person_id') or '',
            conversation_id,
            list(job.get('segment_ids') or []),
            require_owner_exclusion=True,
            **({'sample_rate': job['sample_rate']} if job.get('sample_rate') is not None else {}),
        )
    except asyncio.CancelledError:
        if job.get('job_id') and job.get('lease_token'):
            await _finish(uid, conversation_id, job, 'timeout')
        raise
    except TimeoutError:
        return 'timeout'
    except Exception:
        return 'error'


async def run_speaker_learning_jobs(uid: str, conversation_id: str, *, task_delivery: bool = False) -> Optional[str]:
    """Claim and execute this conversation's durable learning jobs, oldest first."""
    try:
        async with asyncio.timeout(VOICE_LEARNING_RETRY_DEADLINE_SECONDS):
            attempted = set()
            for _ in range(VOICE_LEARNING_JOB_MAX_PER_PASS):
                if task_delivery:
                    job, disposition = await run_blocking(
                        db_executor,
                        learning_jobs_db.claim_delivery_job,
                        uid,
                        conversation_id,
                        skip_job_ids=frozenset(attempted),
                    )
                    if not job:
                        return disposition
                    attempted.add(job['job_id'])
                else:
                    job = await run_blocking(db_executor, learning_jobs_db.claim_next_job, uid, conversation_id)
                    if not job:
                        break
                outcome = await _execute_job(uid, conversation_id, job)
                await _finish(uid, conversation_id, job, outcome, task_delivery=task_delivery)
                if task_delivery and outcome == 'timeout':
                    return outcome
            if task_delivery:
                _, disposition = await run_blocking(
                    db_executor,
                    learning_jobs_db.claim_delivery_job,
                    uid,
                    conversation_id,
                    skip_job_ids=frozenset(attempted),
                    check_only=True,
                )
                return disposition
    except TimeoutError:
        logger.info('speaker_voice_learning job deadline')
        if task_delivery:
            return 'timeout'
    except asyncio.CancelledError:
        raise
    except Exception as error:
        if task_delivery:
            raise
        logger.warning('speaker_voice_learning job run failed exception_type=%s', type(error).__name__)


async def _run_authorized_learning(
    uid: str, conversation_id: str, request: dict, *, task_delivery: bool = False
) -> str:
    """Persist the request's job, then claim and run exactly that job."""
    try:
        async with asyncio.timeout(VOICE_LEARNING_RETRY_DEADLINE_SECONDS):
            return await _claim_authorized_learning(uid, conversation_id, request, task_delivery=task_delivery)
    except TimeoutError:
        return 'timeout'


async def _claim_authorized_learning(
    uid: str, conversation_id: str, request: dict, *, task_delivery: bool = False
) -> str:
    try:
        await run_blocking(
            db_executor,
            learning_jobs_db.ensure_job,
            uid,
            conversation_id,
            person_id=request.get('person_id'),
            segment_ids=request['segment_ids'],
            card_generation=request.get('card_generation'),
            sample_rate=request.get('sample_rate'),
        )
        if task_delivery:
            job, disposition = await run_blocking(
                db_executor, learning_jobs_db.claim_delivery_job, uid, conversation_id, assignment=request
            )
        else:
            job = await run_blocking(
                db_executor, learning_jobs_db.claim_next_job, uid, conversation_id, assignment=request
            )
            disposition = 'pending'
    except Exception:
        if task_delivery:
            raise
        record_fallback(component='other', from_mode='other', to_mode='none', reason='other', outcome='degraded')
        return await _execute_job(uid, conversation_id, request)
    if job is None:
        return disposition
    execution = dict(job, segment_ids=list(request['segment_ids']))
    outcome = await _execute_job(uid, conversation_id, execution)
    await _finish(uid, conversation_id, job, outcome, task_delivery=task_delivery)
    return outcome


async def run_authorized_person_learning(
    uid: str,
    person_id: str,
    conversation_id: str,
    segment_ids: list,
    *,
    sample_rate: Optional[int] = None,
    task_delivery: bool = False,
) -> str:
    return await _run_authorized_learning(
        uid,
        conversation_id,
        dict(target='person', person_id=person_id, segment_ids=list(segment_ids or []), sample_rate=sample_rate),
        task_delivery=task_delivery,
    )


async def run_authorized_owner_learning(
    uid: str, conversation_id: str, segment_ids: list, *, card_generation: Optional[int] = None
) -> str:
    return await _run_authorized_learning(
        uid,
        conversation_id,
        dict(
            target='owner',
            person_id=None,
            segment_ids=list(segment_ids or []),
            card_generation=card_generation,
        ),
    )


def schedule_reprocessed_learning(
    uid: str,
    processed_conversation: Any,
    background_tasks: Any,
    *,
    response: Any = None,
    receipt_applied: bool = False,
) -> Any:
    """Schedule durable learning for a successfully reprocessed conversation."""
    # The mobile speaker-label refresh must distinguish this processor from an
    # older backend that accepted reprocess but built its prompt before applying
    # the current manual speaker receipt. A header keeps released JSON decoders
    # compatible and is emitted only after processing returns successfully.
    if response is not None and receipt_applied:
        response.headers['X-Omi-Speaker-Receipt-Summary'] = '1'
    if background_tasks is not None:
        conversation_id = getattr(processed_conversation, 'id', None) or (
            processed_conversation.get('id') if isinstance(processed_conversation, Mapping) else None
        )
        if conversation_id:
            background_tasks.add_task(run_speaker_learning_jobs, uid, conversation_id)
    return processed_conversation


def schedule_person_voice_learning_retry(uid: str, conversation_id: str) -> None:
    """Fail-open scheduling; a scheduling failure must never fail finalization."""
    key = (uid, str(conversation_id))
    if key in _in_flight_retries:
        return
    if len(_in_flight_retries) >= VOICE_LEARNING_RETRY_MAX_IN_FLIGHT:
        logger.info('speaker_voice_learning retry saturated')
        return
    coro = run_speaker_learning_jobs(uid, conversation_id)
    _in_flight_retries.add(key)
    try:
        task = start_background_task(coro, name='speaker-learning-retry')
    except Exception as error:
        coro.close()
        _in_flight_retries.discard(key)
        logger.warning('speaker_voice_learning retry schedule failed exception_type=%s', type(error).__name__)
        return
    try:
        task.add_done_callback(lambda _task: _in_flight_retries.discard(key))
    except (AttributeError, TypeError):
        _in_flight_retries.discard(key)
