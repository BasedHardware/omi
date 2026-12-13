"""Separate v1 adapters. The application mounts these only with a fully qualified custody service.

The injected dispatch is asynchronous and rechecks the data authority for each
operation, including each WS message. A successful HTTP status alone is never
a release receipt.
"""

from __future__ import annotations

import asyncio
from typing import Awaitable, Callable

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.pendant_journal_intake import IntakeDenied
from database.pendant_journal_page import PageConflict
from utils.batch_pipeline.pendant_journal_transport import MAX_ENVELOPE, ProtocolInvalid


def routes(
    dispatch: Callable[[str, bytes], Awaitable[dict]], *, authenticate_http, authenticate_socket, socket_dispatch=None
):
    http, socket = APIRouter(), APIRouter()

    async def answer(uid, body, send):
        try:
            reply = await send(uid, body)
        except (IntakeDenied, BatchPrivacyBlocked):
            return 409, {'version': 1, 'status': 'held'}, {}
        except PageConflict:
            return 409, {'version': 1, 'status': 'conflict'}, {}
        except ProtocolInvalid:
            return 422, {'version': 1, 'status': 'invalid'}, {}
        except HTTPException as error:
            return error.status_code, {'version': 1, 'status': 'retry'}, error.headers or {}
        except Exception:
            return 503, {'version': 1, 'status': 'retry'}, {}
        return 200, reply, {}

    async def upload(request: Request, uid: str = Depends(authenticate_http)):
        body = bytearray()
        try:
            async with asyncio.timeout(15):
                async for chunk in request.stream():
                    if len(body) + len(chunk) > MAX_ENVELOPE:
                        return JSONResponse({'version': 1, 'status': 'too_large'}, status_code=413)
                    body.extend(chunk)
        except TimeoutError:
            return JSONResponse({'version': 1, 'status': 'retry'}, status_code=408)
        code, payload, headers = await answer(uid, bytes(body), dispatch)
        return JSONResponse(payload, status_code=code, headers={**headers, 'Cache-Control': 'no-store'})

    async def stream(websocket: WebSocket, uid: str = Depends(authenticate_socket)):
        if 'omi.pendant.journal.v1' not in websocket.scope.get('subprotocols', []):
            await websocket.close(code=1002)
            return
        await websocket.accept(subprotocol='omi.pendant.journal.v1')
        try:
            while True:
                async with asyncio.timeout(90):
                    event = await websocket.receive()
                if event['type'] == 'websocket.disconnect':
                    return
                body = event.get('bytes')
                if not isinstance(body, bytes) or len(body) > MAX_ENVELOPE:
                    await websocket.close(code=1009)
                    return
                _, payload, _ = await answer(uid, body, socket_dispatch or dispatch)
                await websocket.send_json(payload)
        except WebSocketDisconnect:
            return
        except TimeoutError:
            await websocket.close(code=1001)
        # No End, close or finalization effect on transport loss.

    http.add_api_route('/v1/pendant-journal', upload, methods=['POST'])
    socket.add_api_websocket_route('/v1/pendant-journal/stream', stream)
    return http, socket
