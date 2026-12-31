"""Admin endpoint for sealing settled client telemetry days."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from config.client_telemetry import TelemetryContractError
from database.client_telemetry_ops import seal_settled_day
from utils.admin_key import has_valid_admin_key
from utils.client_telemetry_metrics import record_ingest
from utils.executors import db_executor, run_blocking

router = APIRouter()


def _error(error: TelemetryContractError) -> HTTPException:
    headers = None
    if error.retry_after is not None:
        headers = {"Retry-After": str(error.retry_after)}
    return HTTPException(
        status_code=error.status,
        detail={"code": error.code, "message": error.message},
        headers=headers,
    )


def _verify_admin(presented: str | None, request: Request | None = None) -> None:
    if not has_valid_admin_key(presented, request):
        record_ingest("forbidden")
        raise HTTPException(
            status_code=403,
            detail={"code": "telemetry_forbidden", "message": "admin key required"},
        )


def _metric_for(error: TelemetryContractError) -> str:
    if error.status == 429:
        return "rate_limited"
    if error.status == 409:
        return "conflict"
    if error.status == 413:
        return "too_large"
    if error.code == "telemetry_query_truncated":
        return "truncated"
    if error.status == 503:
        return "unavailable"
    return "invalid"


@router.post("/v1/telemetry/client/ops/seal-day", tags=["telemetry"])
async def post_seal_day(
    request: Request,
    x_admin_key: str | None = Header(default=None),
) -> Any:
    """Cron-invocable rollup sealing for settled UTC days. Admin key required."""
    _verify_admin(x_admin_key, request)
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    day = payload.get("day") if isinstance(payload, dict) else None
    if not isinstance(day, str):
        raise HTTPException(
            status_code=422,
            detail={"code": "telemetry_invalid", "message": "body must carry day: YYYY-MM-DD"},
        )
    try:
        receipt = await run_blocking(db_executor, seal_settled_day, day)
    except TelemetryContractError as error:
        record_ingest(_metric_for(error))
        raise _error(error) from error
    record_ingest("sealed")
    return JSONResponse(receipt)
