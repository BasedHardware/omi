"""Process-owned BYOK handoff for a live key-bearing listener."""

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from utils.async_tasks import wait_for_event
from utils.executors import start_background_task
from utils.listen_pusher_session import (
    MAX_PROCESSING_REQUEST_ATTEMPTS,
    PENDING_REQUEST_RECOVERY_COOLDOWN,
    PENDING_REQUEST_TIMEOUT,
)
from utils.pusher_finalization import FINALIZATION_RESULT_PROTOCOL_V2, process_conversation_task
from utils.stt.pod_drain import drain_elapsed, is_draining, mark_draining

logger = logging.getLogger(__name__)
_tasks: dict[tuple[str, str, int], asyncio.Task[None]] = {}


def start_local_byok_finalization(
    uid: str,
    conversation_id: str,
    language: str,
    byok_keys: dict[str, str],
    job_id: str,
    generation: int,
    client_kind: str,
    session_closed: asyncio.Event,
    on_processed: Callable[[str], None],
) -> None:
    if is_draining():
        logger.info('listen-local BYOK finalization deferred: job_queued during drain')
        return
    key = (uid, job_id, generation)
    if key in _tasks:
        return

    async def run() -> None:
        result: dict[str, Any] = {}

        async def receive_result(value: dict[str, Any]) -> None:
            result.update(value)

        for attempt in range(MAX_PROCESSING_REQUEST_ATTEMPTS):
            if is_draining():
                return
            result.clear()
            await process_conversation_task(
                uid,
                conversation_id,
                language,
                byok_keys=byok_keys,
                finalization_job_id=job_id,
                dispatch_generation=generation,
                client_kind=client_kind,
                finalization_result_protocol=FINALIZATION_RESULT_PROTOCOL_V2,
                on_result=receive_result,
            )
            if result.get('success'):
                if not session_closed.is_set():
                    on_processed(conversation_id)
                return
            if result.get('fenced') or result.get('terminal') or result.get('error') == 'job_stale_generation':
                return
            if attempt + 1 == MAX_PROCESSING_REQUEST_ATTEMPTS or is_draining():
                return
            if await wait_for_event(
                session_closed,
                PENDING_REQUEST_RECOVERY_COOLDOWN if result.get('error') == 'job_queued' else PENDING_REQUEST_TIMEOUT,
            ):
                return

    task = start_background_task(run(), name='listen_local_byok_finalization')
    _tasks[key] = task
    task.add_done_callback(lambda _: _tasks.pop(key, None))


async def drain_local_byok_finalizations(timeout: float = 80.0) -> None:
    # Leave interrupted work leased for the existing BYOK recovery sweep.
    mark_draining()
    if _tasks:
        _, pending = await asyncio.wait(tuple(_tasks.values()), timeout=max(0.0, timeout - drain_elapsed()))
        for task in pending:
            task.cancel()  # Cancellation does not release the Firestore lease.
