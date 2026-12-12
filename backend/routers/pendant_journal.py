"""Mobile v1 discovery, authenticated data transports and source-bound enrollment."""

import asyncio
import logging

from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal

from database.pendant_journal_intake import dispatch_queue
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.pendant_journal_page import IntakeDenied
from utils.executors import db_executor, run_blocking, storage_executor
from utils.other import endpoints as auth
from utils.batch_pipeline import pendant_journal_service as service
from utils.batch_pipeline.pendant_journal_routes import routes
from utils.batch_pipeline.pendant_journal_wire import Source

# A lost latency hint always has a distinct, transactionally committed outbox row.
_wakes = set()


async def wake(work):
    from utils.batch_pipeline.pendant_journal_worker import process
    from database._client import get_data_plane_firestore_client

    try:
        client = await run_blocking(db_executor, get_data_plane_firestore_client)
        stage = service.stage_name()
        snapshot = await run_blocking(db_executor, lambda: dispatch_queue(client, stage).document(work).get())
        if snapshot.exists:
            await process(client, stage, snapshot)
    except Exception as error:
        logging.getLogger(__name__).warning('event=pendant_journal_wake_deferred type=%s', type(error).__name__)


def limit(uid):
    from database.redis_db import check_rate_limit

    try:
        allowed, _, retry = check_rate_limit(uid, 'pendant_journal:v1', 240, 60)
    except Exception as error:
        raise HTTPException(503, 'journal_unavailable') from error
    if not allowed:
        raise HTTPException(429, 'journal_capacity', headers={'Retry-After': str(retry)})


async def deliver(uid, body, transport):
    await run_blocking(db_executor, limit, uid)
    new_work = []
    reply = await run_blocking(storage_executor, service.dispatch, uid, body, transport, on_work=new_work.append)
    for work in new_work:
        if len(_wakes) < 4:
            task = asyncio.create_task(wake(work))
            _wakes.add(task)
            task.add_done_callback(_wakes.discard)
    return reply


async def dispatch(uid, body):
    return await deliver(uid, body, 'upload')


async def socket_dispatch(uid, body):
    return await deliver(uid, body, 'socket')


router, stream = routes(
    dispatch,
    authenticate_http=auth.get_current_user_uid,
    authenticate_socket=auth.get_current_user_uid_ws_listen,
    socket_dispatch=socket_dispatch,
)


class Registration(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    version: Literal[1]
    device: str = Field(pattern='^[0-9a-f]{64}$')
    epoch: str = Field(pattern='^[0-9a-f]{32}$')


async def discover(uid, source=None):
    await run_blocking(db_executor, limit, uid)
    try:
        return await run_blocking(db_executor, service.capability, uid, source)
    except (BatchPrivacyBlocked, IntakeDenied):
        raise HTTPException(status_code=403, detail='journal_unavailable')


@router.get('/v1/pendant-journal/capabilities')
async def capabilities(uid: str = Depends(auth.get_current_user_uid)):
    return await discover(uid)


@router.post('/v1/pendant-journal/epochs')
async def register(body: Registration, uid: str = Depends(auth.get_current_user_uid)):
    return await discover(uid, Source(body.device, body.epoch))
