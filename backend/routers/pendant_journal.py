"""Mobile v1 discovery, authenticated data transports and source-bound enrollment."""

from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal

from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.pendant_journal_page import IntakeDenied
from utils.executors import db_executor, run_blocking, storage_executor
from utils.other import endpoints as auth
from utils.batch_pipeline import pendant_journal_service as service
from utils.batch_pipeline.pendant_journal_routes import routes
from utils.batch_pipeline.pendant_journal_wire import Source


async def dispatch(uid, body):
    return await run_blocking(storage_executor, service.dispatch, uid, body, 'upload')


async def socket_dispatch(uid, body):
    return await run_blocking(storage_executor, service.dispatch, uid, body, 'socket')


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
