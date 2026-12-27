"""Keep ownership of unexposed listen creates until their writes have settled."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Coroutine

from database.server_batch_audio import close_server_batch_audio
from utils.conversations import lifecycle
from utils.executors import start_background_task
from utils.observability.recording_rotation import record_rotation

logger = logging.getLogger(__name__)


async def discard(controller: Any, cid: str, sid: str) -> None:
    """Publish the close barrier first. The transaction still decides whether the row is empty."""
    host = controller.host
    if host.state.current_conversation_id == cid:
        return
    uid = host.request.uid
    deleted = False
    try:
        token = controller.batch_producer_token(cid)
        await host.persistence.call(close_server_batch_audio, uid, cid, **({'producer_token': token} if token else {}))
        deleted = await host.persistence.call(
            lifecycle.delete_empty_recording_conversation, uid, cid, sid, allow_empty_server_batch=True
        )
    except Exception as error:
        logger.warning('event=v3_recording_rotation outcome=successor_cleanup_failed type=%s', type(error).__name__)
    controller._batch_producer_tokens.pop(cid, None)
    if not deleted:
        kept()


def kept() -> None:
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

    async def finish(self, *, restore_bindings: bool, failed: bool) -> None:
        if not self.pending:
            return
        # A failed split still needs all bindings for its Redis restore decision.
        if not restore_bindings:
            for cid in self.pending:
                self.controller.host.recording_session_ids_by_conversation.pop(cid, None)
        cleanup = start_background_task(self._discard(), name='listen_rejected_generations', finish_on_shutdown=True)
        if failed:
            # Give a fast cleanup a chance to finish. Neither slow storage nor a socket cancellation
            # may hold up the next lifecycle poll or cancel the independent cleanup.
            await asyncio.wait([cleanup], timeout=1)

    async def _discard(self) -> None:
        for cid, (sid, task) in self.pending.items():
            try:
                created = await task
            except Exception:
                # No confirmed create. Never try to infer ownership from a binding or an ambiguous write.
                kept()
                continue
            if created:
                await discard(self.controller, cid, sid)
