"""Keep ownership of unexposed listen creates until their writes have settled."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Coroutine

from database.server_batch_audio import close_server_batch_audio
from utils.conversations import lifecycle
from utils.executors import start_background_task
from utils.observability.recording_rotation import record_rotation

logger = logging.getLogger(__name__)


async def _schedule(work: Coroutine[Any, Any, None], *, wait: bool) -> None:
    cleanup = start_background_task(work, name='listen_rejected_generations', finish_on_shutdown=True)
    task = asyncio.current_task()
    if wait and not (task and task.cancelling()):
        # A fast failure can finish cleanup before returning. A slow one must leave time for handover.
        await asyncio.wait([cleanup], timeout=1)


async def discard(controller: Any, cid: str, sid: str, *, wait: bool = True) -> None:
    await _schedule(_discard(controller, cid, sid), wait=wait)


async def _discard(controller: Any, cid: str, sid: str) -> None:
    """Publish the close barrier first. Each transaction still decides whether the row is ours and empty.

    A reconnecting socket without a client ID resumes the newest open row, which can be this one.
    """
    host = controller.host
    if host.state.current_conversation_id == cid:
        return
    uid = host.request.uid
    deleted = False
    try:
        token = controller.batch_producer_token(cid)
        closed = await host.persistence.call(
            close_server_batch_audio,
            uid,
            cid,
            creator_session=sid,
            **({'producer_token': token} if token else {}),
        )
        # A different producer can resume under the same session. Its own barrier is not ours.
        if not token or closed:
            deleted = await host.persistence.call(
                lifecycle.delete_empty_recording_conversation,
                uid,
                cid,
                sid,
                allow_empty_server_batch=True,
                creator_only=True,
            )
    except Exception as error:
        logger.warning('event=v3_recording_rotation outcome=successor_cleanup_failed type=%s', type(error).__name__)
    controller._batch_producer_tokens.pop(cid, None)
    if not deleted:
        _kept()


def _kept() -> None:
    record_rotation('successor_kept')
    logger.warning('event=v3_recording_rotation outcome=successor_kept')


class GenerationCleanup:
    """One create loop. A binding alone never authorizes closing or deleting a recording."""

    def __init__(self, controller: Any, deadline: asyncio.Timeout):
        self.controller = controller
        self.deadline = deadline
        self.pending: dict[str, tuple[str, asyncio.Task[bool]]] = {}

    async def create(self, cid: str, sid: str, write: Coroutine[Any, Any, bool]) -> bool:
        # Cancelling the socket cannot cancel a synchronous write already running on the DB executor.
        task = asyncio.ensure_future(write)
        self.pending[cid] = (sid, task)
        return await asyncio.shield(task)

    def accept(self, cid: str) -> None:
        self.pending.pop(cid, None)
        # Never time out a producer claim or a continuation pointer transaction.
        self.deadline.reschedule(None)

    async def discard_pending(self) -> None:
        for cid, (sid, task) in self.pending.items():
            try:
                created = await task
            except Exception:
                # No confirmed create. Never try to infer ownership from a binding or an ambiguous write.
                _kept()
                continue
            if created:
                await _discard(self.controller, cid, sid)


@asynccontextmanager
async def generation_cleanup(
    controller: Any, previous_id: str | None, *, wrapped: bool
) -> AsyncIterator[GenerationCleanup]:
    # A holder must get back to its five-second poll before the returning phone stops waiting.
    # Leaving an unwritable row runs outside that poll, so it keeps its full time.
    bounded = wrapped and controller._rotation_bounded
    budget = 3 if bounded and previous_id and controller.batch_producer_token(previous_id) else None
    deadline = asyncio.timeout(budget)
    cleanup = GenerationCleanup(controller, deadline)
    failed = True
    try:
        async with deadline:
            yield cleanup
        failed = wrapped and not controller._rotation_pointer_confirmed
    finally:
        if cleanup.pending:
            try:
                await _schedule(cleanup.discard_pending(), wait=failed and not deadline.expired())
            finally:
                # Only a failed split still needs the bindings for its Redis restore decision.
                task = asyncio.current_task()
                if not wrapped or controller._rotation_pointer_confirmed or (task and task.cancelling()):
                    for cid in cleanup.pending:
                        controller.host.recording_session_ids_by_conversation.pop(cid, None)
