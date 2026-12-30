"""Cloud Tasks endpoint for point-addressed frame-storage cleanup."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from services.frame_request_cleanup import cleanup_deleted_frame_request_storage
from utils.observability.reasons import RetryReason
from utils.cloud_tasks import verify_frame_request_cleanup_cloud_tasks_oidc
from utils.executors import db_executor, run_blocking
from utils.workers.retry import retry_response

router = APIRouter()
logger = logging.getLogger(__name__)
FRAME_REQUEST_CLEANUP_REQUEST_TIMEOUT_SECONDS = 10


@router.post("/v1/frame-request-cleanups/run", include_in_schema=False)
async def run_frame_request_cleanup(
    request: Request,
    _retry_count: int = Depends(verify_frame_request_cleanup_cloud_tasks_oidc),
):
    try:
        payload: Any = await request.json()
        uid = payload.get("uid") if isinstance(payload, dict) else None
        conversation_id = payload.get("conversation_id") if isinstance(payload, dict) else None
        storage_id = payload.get("storage_id") if isinstance(payload, dict) else None
        if (
            not isinstance(uid, str)
            or not uid
            or "/" in uid
            or not isinstance(conversation_id, str)
            or not conversation_id
            or "/" in conversation_id
            or not isinstance(storage_id, str)
            or not storage_id
            or "/" in storage_id
        ):
            return JSONResponse(status_code=200, content={"status": "dropped", "reason": "invalid_payload"})
    except Exception:
        return JSONResponse(status_code=200, content={"status": "dropped", "reason": "invalid_payload"})

    try:
        outcome = await asyncio.wait_for(
            run_blocking(db_executor, cleanup_deleted_frame_request_storage, uid, conversation_id, storage_id),
            timeout=FRAME_REQUEST_CLEANUP_REQUEST_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        logger.warning("frame request cleanup exceeded its 10 second request budget")
        return retry_response(RetryReason.DEPENDENCY_WARMING)
    except Exception as error:
        logger.warning("frame request cleanup failed: %s", type(error).__name__)
        return retry_response(RetryReason.DEPENDENCY_WARMING)

    if outcome == "not_ready":
        return retry_response(RetryReason.DEPENDENCY_WARMING)
    return JSONResponse(status_code=200, content={"status": outcome})


__all__ = ["router", "run_frame_request_cleanup"]
