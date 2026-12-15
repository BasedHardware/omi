import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from models.shared import StatusResponse
from utils.stt.pod_drain import is_draining
from utils.ws_drain import LISTEN_DRAIN

router = APIRouter()


@router.api_route("/v1/health", methods=["GET", "HEAD"], response_model=StatusResponse)
def health_check():
    """
    Health check endpoint.
    """
    return {"status": "ok"}


@router.api_route("/v1/ready", methods=["GET", "HEAD"], include_in_schema=False)
def ready() -> Response:
    # Readiness for the Service/NEG: 503 once a drain or SIGTERM begins. Liveness
    # and the LB health check stay on /v1/health so a drain never looks like a crash.
    if LISTEN_DRAIN.draining or is_draining():
        return JSONResponse(content={"status": "draining"}, status_code=503)
    return JSONResponse(content={"status": "ready"})


@router.post("/__internal/drain", include_in_schema=False)
async def drain(request: Request, wait: bool = False) -> Response:
    # Loopback only: the preStop hook calls this from inside the pod. Uvicorn trusts
    # X-Forwarded-For only from 127.0.0.1, so an off-pod peer cannot pose as loopback.
    if (request.client.host if request.client else None) not in {'127.0.0.1', '::1'}:
        return Response(status_code=403)
    task = LISTEN_DRAIN.begin()
    if wait:
        await asyncio.shield(task)
    return JSONResponse(content={"status": "draining", "open_sockets": LISTEN_DRAIN.open_sockets})
