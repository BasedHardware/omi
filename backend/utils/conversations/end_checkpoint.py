"""Owner-scoped receipts for ordered live audio and sealed batch uploads."""

import asyncio
import json
import logging
import time
from collections import Counter
from datetime import datetime

from config.end_checkpoint import enabled as enabled
from database import conversations as conversations_db, redis_db
from utils.executors import db_executor, run_blocking
from utils.sync.legacy_dark import read_ledger_row

# Re-exported: callers and tests reach these through this module; they live in the light receipt
# module so the batch pipeline worker image can import them.
from utils.conversations.end_checkpoint_receipt import (
    TTL as TTL,
    batch_completed as batch_completed,
    identifier as identifier,
    key as key,
    late_tail_patch as late_tail_patch,
    owes_tail as owes_tail,
    receipt as receipt,
)

logger = logging.getLogger(__name__)
WAIT_SECONDS = {'live': 5, 'batch': 30}


async def _holds_speech(uid, conversation_id):
    """The conversation exists and has transcript segments (not a speechless session placeholder)."""

    try:
        conversation = await run_blocking(db_executor, conversations_db.get_conversation, uid, conversation_id)
        return bool(conversation and conversation.get('transcript_segments'))
    except Exception as error:
        # Unknown is treated as written: today's pinning, never a looser one.
        logger.warning('event=end_checkpoint_owner_lookup outcome=unavailable exception_type=%s', type(error).__name__)
        return True


async def bind_batch_owner(uid, end_id, candidate=None):

    client = await redis_db.get_async_redis_client()
    owner_key = key(uid, end_id) + ':owner'
    owner = await client.get(owner_key)
    if owner:
        return owner
    if not candidate:
        candidate = await client.get(f'users:{uid}:in_progress_memory_id')
        # Batch mode streams no speech, so the listen session's in-progress id names either no
        # conversation or a speechless placeholder; the upload then creates the real one. Pinning
        # the End to it would refuse that upload's receipt and hold the End for its whole bound
        # (device runs 2026-11-30). Leave it unpinned: the receipt names the conversation the
        # upload commits to.
        if candidate and not await _holds_speech(uid, candidate):
            candidate = None
    if candidate:
        if await client.set(owner_key, candidate, ex=TTL, nx=True):
            return candidate
        return await client.get(owner_key)
    return None


async def wait(uid, end_id, lane):

    next_ledger_read = 0.0
    start = time.monotonic()
    result = receipt('missing', None, None, 0)
    try:
        async with asyncio.timeout(WAIT_SECONDS[lane]):
            client = await redis_db.get_async_redis_client()
            if lane == 'batch':
                result['conversation_id'] = await bind_batch_owner(uid, end_id)
            else:
                result['conversation_id'] = await client.get(f'users:{uid}:in_progress_memory_id')
            while True:
                value = await client.get(key(uid, end_id))
                if value:
                    result = json.loads(value)
                    break
                if lane == 'batch' and time.monotonic() >= next_ledger_read:
                    # A retry can join an already-owned upload whose original admission
                    # predates this End. Its existing content ledger is the commit proof.
                    prior = await client.get(key(uid, end_id) + ':upload')
                    if prior:

                        await run_blocking(db_executor, check_existing_upload, uid, end_id, json.loads(prior))
                    next_ledger_read = time.monotonic() + 1
                await asyncio.sleep(0.1)
    except TimeoutError:
        pass
    except Exception as error:
        logger.warning('event=end_checkpoint_store outcome=unavailable exception_type=%s', type(error).__name__)
    logger.info(
        'event=end_checkpoint lane=%s outcome=%s wait_ms=%d through_s=%s',
        lane,
        result['status'],
        (time.monotonic() - start) * 1000,
        result['through_s'],
    )
    return result


def record_finalize(uid, owner, checkpoint, end_time):

    pending = checkpoint['status'] != 'drained'
    try:
        conversations_db.update_conversation(uid, owner, {'end_checkpoint_at': end_time, 'end_tail_pending': pending})
    except Exception as error:
        logger.warning('event=end_checkpoint_stamp outcome=unavailable exception_type=%s', type(error).__name__)
        return
    logger.info(
        'event=end_finalize_completeness pre_end_transcribed_share=%s through_s=%s',
        'unknown' if pending else '1',
        checkpoint['through_s'],
    )


async def observe_existing_upload(uid, end_id, content_id, target, through):

    upload = dict(content_id=content_id, target_conversation_id=target, end_through_s=through)
    try:
        client = await redis_db.get_async_redis_client()
        await client.set(key(uid, end_id) + ':upload', json.dumps(upload), ex=TTL)
        await run_blocking(db_executor, check_existing_upload, uid, end_id, upload)
    except Exception as error:
        logger.warning('event=end_checkpoint_store outcome=unavailable exception_type=%s', type(error).__name__)


def check_existing_upload(uid, end_id, upload):

    ledger = read_ledger_row(uid, upload['content_id']) or {}
    if ledger.get('status') == 'completed':
        result = ledger.get('result') or {}
        batch_completed(dict(uid=uid, end_id=end_id, **upload), result, result.get('total_segments', 0))


def pre_end_words(row, cut):
    """Count words before the cut on each projection's own origin."""
    origin = row.get('started_at')
    if not isinstance(origin, datetime) or not isinstance(cut, datetime):
        return Counter()
    through = cut.timestamp()
    origin_seconds = origin.timestamp()
    words = Counter()
    for segment in row.get('transcript_segments') or ():
        capture_start = segment.get('audio_capture_start')
        if not isinstance(capture_start, (int, float)):
            if segment.get('audio_alignment') == 'unplaced':
                continue
            capture_start = origin_seconds + segment.get('start', 0)
        if capture_start < through:
            words.update((segment.get('text') or '').split())
    return words
