"""Owner-scoped receipts for ordered live audio and sealed batch uploads."""

import asyncio
import json
import logging
import time
from collections import Counter
from datetime import datetime
from uuid import UUID

from config.end_checkpoint import enabled

logger = logging.getLogger(__name__)
TTL = 600
WAIT_SECONDS = {'live': 5, 'batch': 30}


def identifier(value):
    if not isinstance(value, str) or len(value) != 36 or not enabled():
        return None
    try:
        parsed = UUID(value)
    except ValueError:
        return None
    return str(parsed) if parsed.version == 4 else None


def key(uid, end_id):
    return f'end_checkpoint:{uid}:{end_id}'


def receipt(status, conversation_id, through_s, segments):
    return dict(status=status, conversation_id=conversation_id, through_s=through_s, segments=segments)


async def bind_batch_owner(uid, end_id, candidate=None):
    from database.redis_db import get_async_redis_client

    client = await get_async_redis_client()
    owner_key = key(uid, end_id) + ':owner'
    owner = await client.get(owner_key)
    if owner:
        return owner
    candidate = candidate or await client.get(f'users:{uid}:in_progress_memory_id')
    if candidate:
        if await client.set(owner_key, candidate, ex=TTL, nx=True):
            return candidate
        return await client.get(owner_key)
    return None


async def wait(uid, end_id, lane):
    from database.redis_db import get_async_redis_client

    next_ledger_read = 0.0
    start = time.monotonic()
    result = receipt('missing', None, None, 0)
    try:
        async with asyncio.timeout(WAIT_SECONDS[lane]):
            client = await get_async_redis_client()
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
                        from utils.executors import db_executor, run_blocking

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
    from database import conversations as conversations_db

    pending = checkpoint['status'] != 'drained'
    conversations_db.update_conversation(uid, owner, {'end_checkpoint_at': end_time, 'end_tail_pending': pending})
    logger.info(
        'event=end_finalize_completeness pre_end_transcribed_share=%s through_s=%s',
        'unknown' if pending else '1',
        checkpoint['through_s'],
    )


async def observe_existing_upload(uid, end_id, content_id, target, through):
    from database.redis_db import get_async_redis_client
    from utils.executors import db_executor, run_blocking

    upload = dict(content_id=content_id, target_conversation_id=target, end_through_s=through)
    try:
        client = await get_async_redis_client()
        await client.set(key(uid, end_id) + ':upload', json.dumps(upload), ex=TTL)
        await run_blocking(db_executor, check_existing_upload, uid, end_id, upload)
    except Exception as error:
        logger.warning('event=end_checkpoint_store outcome=unavailable exception_type=%s', type(error).__name__)


def check_existing_upload(uid, end_id, upload):
    from utils.sync.legacy_dark import read_ledger_row

    ledger = read_ledger_row(uid, upload['content_id']) or {}
    if ledger.get('status') == 'completed':
        result = ledger.get('result') or {}
        batch_completed(dict(uid=uid, end_id=end_id, **upload), result, result.get('total_segments', 0))


def batch_completed(job, result, segments):
    from database.redis_db import request_deadline_redis_client
    from database.sync_ledger import is_valid_completed_sync_content_result

    end_id = identifier(job.get('end_id'))
    if not end_id or not is_valid_completed_sync_content_result(result):
        return
    owners = set(result.get('new_memories') or []) | set(result.get('updated_memories') or [])
    target = job.get('target_conversation_id')
    if result.get('reason_code') == 'source_deleted' or result.get('no_recoverable_speech_segments'):
        return
    speech = segments and result.get('outcome') != 'expected_silence'
    if len(owners) > 1 or (target and owners and owners != {target}) or (speech and not owners):
        return
    target = target or next(iter(owners), None)
    value = receipt('drained', target, job.get('end_through_s'), segments)
    try:
        request_deadline_redis_client().set(key(job['uid'], end_id), json.dumps(value), ex=TTL)
    except Exception as error:
        logger.warning('event=end_checkpoint_store outcome=unavailable exception_type=%s', type(error).__name__)


def pre_end_words(row, cut):
    """Count words before the cut on each projection's own origin."""
    origin = row.get('started_at')
    if not isinstance(origin, datetime) or not isinstance(cut, datetime):
        return Counter()
    through = cut.timestamp() - origin.timestamp()
    return Counter(
        word
        for segment in row.get('transcript_segments') or ()
        if segment.get('audio_alignment') != 'unplaced' and segment.get('start', 0) < through
        for word in (segment.get('text') or '').split()
    )


def late_tail_patch(row, starts, revision):
    cut = row.get('end_checkpoint_at')
    if (
        isinstance(cut, datetime)
        and row.get('status') in ('completed', 'processing')
        and enabled()
        and any(start < cut.timestamp() for start in starts)
    ):
        return {'end_tail_revision': revision, 'end_tail_pending': False}
    return {}


def owes_tail(row):
    return bool(
        row.get('end_tail_revision') and row['end_tail_revision'] == row.get('sync_content_revision') and enabled()
    )
