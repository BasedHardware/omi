"""An ordered control frame fences the reader until provider and storage acknowledge."""

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from itertools import chain
from typing import cast

from database import redis_db
from utils.conversations import end_checkpoint
from utils.stt.replay_delivery import raw_transport

logger = logging.getLogger(__name__)


_BARRIERS = ('pendant_marker', 'estimate', 'immediate')


def _barrier(value):
    """How the app chose the End's closing packet; a closed set so a log line never carries client text."""
    return value if value in _BARRIERS else 'unknown'


async def drain(receiver, payload, buffer):
    end_id = end_checkpoint.identifier(payload.get('end_id'))
    if not end_id:
        return
    host = receiver.host
    uid = host.request.uid
    owner = host.state.current_conversation_id
    transcripts = host.transcripts
    key = end_checkpoint.key(uid, end_id)
    start = time.monotonic()
    through = receiver.capture_timeline.next_sample / host.request.sample_rate if receiver.capture_timeline else None
    status = 'timeout'
    receiver._end_checkpoint_owner = owner
    try:
        async with asyncio.timeout(3.85):
            client = await redis_db.get_async_redis_client()
            try:
                async with asyncio.timeout(0.15):
                    existing = await client.get(key)
            except Exception:
                existing = None  # Flush accepted audio even if the receipt store is slow.
            if existing:
                prior = json.loads(existing)
                if prior.get('conversation_id') != owner:
                    receiver._end_checkpoint_owner = None
                status = prior['status']
            elif owner:
                receiver._checkpoint_observed = True
                if receiver.capture_timeline is not None:
                    receiver._checkpoint_cuts.append(receiver.capture_timeline.next_sample)
                transcripts.checkpoint_owner = owner
                transcripts.checkpoint_commits = 0
                pending = {sid for sid, cid in transcripts.checkpoint_inflight.items() if cid == owner}
                for raw in chain(
                    getattr(transcripts, 'unsaved_segments', ()),
                    transcripts.segment_buffer,
                    transcripts._v2_legacy_fallback,
                ):
                    if (raw.get('_conversation_id') or raw.get('_checkpoint_owner') or owner) == owner:
                        raw['_checkpoint_owner'] = owner
                        pending.add(str(raw.get('id')))
                transcripts.checkpoint_pending = pending
                await receiver._flush_stt_buffer(buffer, force=True)
                if buffer or getattr(receiver, 'cap_paused', False):
                    raise RuntimeError('Unsent audio at checkpoint')
                while getattr(receiver, '_replay_ingesting', False) or getattr(receiver.stt_socket, 'tail', None):
                    await asyncio.sleep(0.02)
                sockets = receiver.stt_sockets_multi if host.is_multi_channel else [receiver.stt_socket]
                provider_flushes = [
                    cast(Callable[[], Awaitable[None]], flush)
                    for socket in sockets
                    if callable(flush := getattr(raw_transport(socket), 'checkpoint_flush', None))
                ]
                if not provider_flushes or len(provider_flushes) != len(sockets):
                    logger.info('event=end_checkpoint_provider outcome=unsupported')
                    status = 'unsupported'
                else:
                    for flush in provider_flushes:
                        await flush()
                    while transcripts.checkpoint_pending:
                        await asyncio.sleep(0.02)
                    value = end_checkpoint.receipt('drained', owner, through, transcripts.checkpoint_commits)
                    await client.set(key, json.dumps(value), ex=end_checkpoint.TTL)
                    status = 'drained'
    except Exception as error:
        logger.info('event=end_checkpoint_provider outcome=timeout exception_type=%s', type(error).__name__)
    finally:
        transcripts.checkpoint_pending = None
        transcripts.checkpoint_owner = None
    if status in ('timeout', 'unsupported'):
        try:
            async with asyncio.timeout(0.15):
                client = await redis_db.get_async_redis_client()
                value = end_checkpoint.receipt(status, owner, through, transcripts.checkpoint_commits)
                await client.set(key, json.dumps(value), ex=end_checkpoint.TTL, nx=True)
        except Exception:
            logger.warning('event=end_checkpoint_store outcome=unavailable')
    logger.info(
        'event=end_checkpoint lane=live outcome=%s wait_ms=%d through_s=%s barrier=%s',
        status,
        (time.monotonic() - start) * 1000,
        through,
        _barrier(payload.get('barrier')),
    )
    await host.request.websocket.send_json(dict(type='end_checkpoint_ack', end_id=end_id, status=status))
