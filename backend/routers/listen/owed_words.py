"""Stored audio that no live provider heard still owes its words.

The mark is the record lane owner: finalization then registers the recording, and
batch transcribes it from the audio already stored. The lane never meters a
recording without the server-batch marker, so its minutes stay the live clock's.
"""

import asyncio
import logging

from config.batch_pipeline import live_record_admission_enabled
from database.server_batch_audio import claim_owed_words
from utils.executors import db_executor, run_blocking, start_background_task

logger = logging.getLogger(__name__)

SETTLE_SECONDS = 5.0


def owe_words(receiver, start: int, end: int) -> None:
    """Mark every recording that owns part of these capture samples, once each."""
    host = receiver.host
    if end <= start or host.use_custom_stt or not getattr(host, 'private_cloud_sync_enabled', False):
        return
    claims = receiver.__dict__.setdefault('_owed_word_claims', {})
    for sample in (start, end - 1):
        conversation_id = receiver._owner_for_sample(sample)
        if conversation_id and (conversation_id not in claims or _failed(claims[conversation_id])):
            claims[conversation_id] = start_background_task(
                _claim(host.request.uid, conversation_id), name='listen_owed_words'
            )


async def settle_owed_words(receiver) -> None:
    """Finalization reads the mark, so teardown waits for it."""
    claims = receiver.__dict__.get('_owed_word_claims') or {}
    if claims:
        await asyncio.wait(claims.values(), timeout=SETTLE_SECONDS)


def _failed(task) -> bool:
    return task.done() and (task.cancelled() or task.exception() is not None)


async def _claim(uid: str, conversation_id: str) -> None:
    claimed = live_record_admission_enabled() and await run_blocking(
        db_executor, claim_owed_words, uid, conversation_id
    )
    logger.log(
        logging.INFO if claimed else logging.WARNING,
        'event=live_words_owed outcome=%s',
        'marked' if claimed else 'refused',
    )
