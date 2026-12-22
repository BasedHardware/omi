"""One held stream from End to the stored summary, in place of two held requests (SCA-4434).

``GET /v1/conversations/{id}/summary/wait`` answers one step per request, so a client learns of the title, sends a
second request, and learns of the summary. Asked for ``text/event-stream``, the same path keeps one connection and
sends the conversation each time it moves: ``outline`` when the builder commits it, ``summary`` when its summary is
stored or failed. Each frame carries the body the held request answers with, so the client needs no second read.

It is not faster than the held requests: both wake on the same publish (``pipeline_lab.finish_latency``). It saves a
request, and it leaves one open connection that notes sections can later use.

It adds no publisher and no state. The wakes are ``summary_wake``'s, the stored row is the authority, and a lost
wake costs one re-read interval. ``end`` closes every stream that did not reach ``summary``; the client then falls
back to its own polls, as after a failed held request. Kill switch: ``OMI_FINISH_PUSH`` (default on; no released
client asks for it). Off, the path answers JSON whatever the client accepts.
"""

import asyncio
import json
import logging
import time

from fastapi import HTTPException

from utils.conversations.v3 import summary_wake

logger = logging.getLogger(__name__)

MEDIA_TYPE = 'text/event-stream'
STREAM_SECONDS = 90
HEARTBEAT_SECONDS = 15


def requested(request) -> bool:
    return MEDIA_TYPE in (request.headers.get('accept') or '').lower()


def _frame(event: str, body: str) -> str:
    return f'event: {event}\ndata: {body}\n\n'


def _step(row):
    """What a client can see change: where the row stands, and its title once it has one."""
    state = summary_wake.state(row)
    return None if state == 'timeout' else (state, (row.get('structured') or {}).get('title') or '')


async def events(
    uid,
    conversation_id,
    read,
    body,
    disconnected,
    *,
    seconds=STREAM_SECONDS,
    recheck=summary_wake.RECHECK_SECONDS,
):
    """SSE frames until the summary is stored, the client leaves or ``seconds`` pass.

    ``read`` returns the stored row and ``body`` the serialized detail read (one line of JSON).
    """
    deadline = time.monotonic() + seconds
    beat = time.monotonic()
    sent = None
    reason = 'timeout'
    try:
        async with summary_wake.subscription(uid, conversation_id) as next_message:
            row = await read()
            while True:
                checked = time.monotonic()
                step = _step(row)
                if step and step != sent:
                    sent = step
                    settled = summary_wake.settled(row)
                    yield _frame('summary' if settled else 'outline', await body())
                    beat = time.monotonic()
                    if settled:
                        return
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    if await disconnected():
                        return
                    woke = await next_message(min(1, remaining))
                    if woke or time.monotonic() - checked >= recheck:
                        break
                    if time.monotonic() - beat >= HEARTBEAT_SECONDS:
                        beat = time.monotonic()
                        yield ': heartbeat\n\n'
                if deadline - time.monotonic() <= 0:
                    break
                row = await read()
    except asyncio.CancelledError:
        raise
    except HTTPException as error:
        reason = 'gone' if error.status_code == 404 else 'refused'
    except Exception as error:
        logger.warning('event=v3_finish_push outcome=error exception_type=%s', type(error).__name__)
        reason = 'error'
    yield _frame('end', json.dumps({'reason': reason}))
