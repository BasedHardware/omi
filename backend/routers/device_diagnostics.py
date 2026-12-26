"""Explicit support upload and admin-only retrieval of BLE diagnostic bundles."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field

from database import chunk_diagnostics
from models.chunk_diagnostics import ChunkReport, SupportLookup
from utils import omi_flags
from utils.admin_key import has_valid_admin_key
from utils.executors import db_executor, run_blocking, storage_executor
from utils.other import device_diagnostics_storage
from utils.other import endpoints as auth

logger = logging.getLogger(__name__)
MAX_BUNDLE_BYTES = 4 * 1024 * 1024
MAX_ENCODED_BYTES = (MAX_BUNDLE_BYTES + 2) // 3 * 4
MAX_REQUEST_BYTES = MAX_ENCODED_BYTES + 1024
TICKET_PATTERN = re.compile(r'^[0-9A-F]{12}$')
upload_uid = auth.with_rate_limit(auth.get_current_user_uid, 'memories:modify')
chunk_upload_uid = auth.with_rate_limit(auth.get_current_user_uid, 'diagnostics:chunk-upload')


class BoundedBodyRoute(APIRoute):
    """Reject oversized uploads while ASGI is still delivering the request body."""

    def get_route_handler(self):
        original_handler = super().get_route_handler()

        private_report = self.path == '/v1/mobile/chunk-diagnostics'
        limit = 128 * 1024 if private_report else MAX_REQUEST_BYTES

        async def bounded_handler(request: Request):
            content_length = request.headers.get('content-length')
            if content_length is not None:
                try:
                    if int(content_length) > limit:
                        raise HTTPException(status_code=413, detail='Diagnostics bundle is too large')
                except ValueError:
                    pass

            received = 0
            receive = request.receive

            async def receive_bounded():
                nonlocal received
                message = await receive()
                if message['type'] == 'http.request':
                    received += len(message.get('body', b''))
                    if received > limit:
                        raise HTTPException(status_code=413, detail='Diagnostics bundle is too large')
                return message

            bounded_request = Request(request.scope, receive_bounded)
            try:
                return await original_handler(bounded_request)
            except RequestValidationError:
                if private_report:
                    # FastAPI's default response includes the offending input.
                    raise HTTPException(status_code=422, detail='Invalid technical report') from None
                raise

        return bounded_handler


router = APIRouter(tags=['device-diagnostics'], route_class=BoundedBodyRoute)


class DiagnosticsUpload(BaseModel):
    bundle_base64: str = Field(max_length=5_600_000)


class DiagnosticsReceipt(BaseModel):
    ticket: str


class DiagnosticsBundle(BaseModel):
    bundle: dict[str, Any]


class ChunkDiagnosticsReceipt(BaseModel):
    accepted: bool


def _admin_key(
    x_admin_key: str = Header(..., alias='X-Admin-Key'),
    x_admin_user: str | None = Header(None, alias='X-Admin-User'),
    request: Request = None,  # pyright: ignore[reportArgumentType]  # FastAPI injects Request; direct callers omit it
) -> str:
    if not has_valid_admin_key(x_admin_key, request):
        raise HTTPException(status_code=403, detail='Invalid admin key')
    key_id = hashlib.sha256(x_admin_key.encode()).hexdigest()[:8]
    return f'admin:{key_id}/{x_admin_user[:64] if x_admin_user else "unattributed"}'


@router.post('/v1/mobile/device-diagnostics', response_model=DiagnosticsReceipt, status_code=201)
async def upload_device_diagnostics(payload: DiagnosticsUpload, uid: str = Depends(upload_uid)) -> DiagnosticsReceipt:
    if len(payload.bundle_base64) > MAX_ENCODED_BYTES:
        raise HTTPException(status_code=413, detail='Diagnostics bundle is too large')
    try:
        body = base64.b64decode(payload.bundle_base64, validate=True)
    except binascii.Error as exc:
        raise HTTPException(status_code=400, detail='Invalid base64 diagnostics bundle') from exc
    if len(body) > MAX_BUNDLE_BYTES:
        raise HTTPException(status_code=413, detail='Diagnostics bundle is too large')
    try:
        parsed = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail='Diagnostics bundle must be JSON') from exc
    if not isinstance(parsed, dict) or parsed.get('schema_version') not in (2, 3):
        raise HTTPException(status_code=400, detail='Unsupported diagnostics schema')
    ticket = await run_blocking(storage_executor, device_diagnostics_storage.save_bundle, uid, body)
    return DiagnosticsReceipt(ticket=ticket)


@router.get('/v1/admin/device-diagnostics/{ticket}', response_model=DiagnosticsBundle, tags=['admin'])
async def read_device_diagnostics(ticket: str, admin: str = Depends(_admin_key)) -> DiagnosticsBundle:
    if not TICKET_PATTERN.fullmatch(ticket):
        raise HTTPException(status_code=404, detail='Ticket not found')
    bundle = await run_blocking(storage_executor, device_diagnostics_storage.read_bundle, ticket)
    if bundle is None:
        raise HTTPException(status_code=404, detail='Ticket not found')
    logger.info('%s read device diagnostics ticket_hash=%s', admin, hashlib.sha256(ticket.encode()).hexdigest()[:12])
    return DiagnosticsBundle(bundle=bundle)


@router.post('/v1/mobile/chunk-diagnostics', status_code=201, response_model=ChunkDiagnosticsReceipt)
async def upload_chunk_diagnostics(
    report: ChunkReport, uid: str = Depends(chunk_upload_uid)
) -> ChunkDiagnosticsReceipt:
    if os.getenv('MOBILE_CHUNK_DIAGNOSTICS_ENABLED') != 'true':
        raise HTTPException(status_code=503, detail='Technical reports are disabled')
    if not await run_blocking(db_executor, omi_flags.admits_chunk_diagnostics, uid, report.platform):
        raise HTTPException(status_code=403, detail='Account is not enrolled in recording diagnostics')
    now_ms = time.time() * 1000
    if not now_ms - 30 * 86400000 < report.observed_ms <= now_ms + 300000:
        raise HTTPException(status_code=422, detail='Invalid observation time')
    try:
        await run_blocking(db_executor, chunk_diagnostics.save_page, uid, report.model_dump(exclude_none=True))
    except chunk_diagnostics.RetentionUnavailable as error:
        raise HTTPException(status_code=503, detail='Recording diagnostics retention is unavailable') from error
    return ChunkDiagnosticsReceipt(accepted=True)


@router.post('/v1/admin/chunk-diagnostics/lookup')
async def lookup_chunk_diagnostics(query: SupportLookup, admin: str = Depends(_admin_key)):
    if admin.endswith('/unattributed'):
        raise HTTPException(status_code=403, detail='Named support operator required')
    logger.info(
        'chunk diagnostics lookup by %s owner_hash=%s', admin, hashlib.sha256(query.uid.encode()).hexdigest()[:12]
    )
    return await run_blocking(
        db_executor, chunk_diagnostics.read_page, query.uid, query.window, query.after, datetime.now(timezone.utc)
    )
