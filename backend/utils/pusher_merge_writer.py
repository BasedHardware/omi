"""A socket's raw PCM writer is independent of the batch projection lease."""

import logging
from uuid import uuid4

from database import listen_audio_writers
from database._client import firestore_failure_reason
from utils.executors import record_barrier_executor, run_blocking

logger = logging.getLogger(__name__)


class PusherMergeWriter:
    def __init__(self, uid: str):
        self.uid = uid
        self.active: tuple[str, str] | None = None

    async def begin(self, cid: str) -> None:
        """Called serially by the receiver, before buffering the first linked frame."""
        if self.active:
            if self.active[0] != cid:
                raise RuntimeError('previous PCM writer has not drained')
            return
        token = uuid4().hex
        try:
            registered = await run_blocking(
                record_barrier_executor, listen_audio_writers.register, self.uid, cid, token, pusher=True
            )
        except Exception as error:
            logger.warning(
                'event=pusher_audio_writer outcome=registration_uncertain type=%s reason=%s',
                type(error).__name__,
                firestore_failure_reason(error),
            )
            raise
        if not registered:
            # The merge won admission, or the source has gone. No storage or ACK.
            raise RuntimeError('PCM writer could not claim source')
        self.active = cid, token

    async def finish(self) -> None:
        """Only after a flushed switch or a drained socket. Uncertain tokens stay durable."""
        if self.active is None:
            return
        cid, token = self.active
        self.active = None
        try:
            await run_blocking(record_barrier_executor, listen_audio_writers.settle, self.uid, cid, token)
        except Exception as error:
            logger.warning(
                'event=pusher_audio_writer outcome=settlement_uncertain type=%s reason=%s',
                type(error).__name__,
                firestore_failure_reason(error),
            )
