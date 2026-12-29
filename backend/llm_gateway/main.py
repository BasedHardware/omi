import asyncio
import logging
import os
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager

from omi_logging import configure_logging

# Text until llm-gateway's log consumers are admitted for JSON
# (docs/runbooks/structured-logging-rollout.md); OMI_LOG_FORMAT=json opts in.
configure_logging('llm-gateway', default_format='text', access_policy='keep')

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.responses import Response

from config.selfheal_pilot import PILOT_ID_HEADER
from utils.llm.idempotency_request import NOTES_V2_ROUTE
from database.firestore_tier_context import FirestoreTierMiddleware
from llm_gateway.gateway import flex_admission
from llm_gateway.gateway.request_context import REQUEST_ID_HEADER, request_id_for, resolve_request_id
from llm_gateway.gateway.vertex_diagnostics import request_id_context
from llm_gateway.gateway.metrics import observe_gateway_config_identity
from llm_gateway.gateway.accounting_sink import drain_accounting_persistence_tasks
from llm_gateway.routers import (
    anthropic_messages,
    embeddings,
    health,
    metrics,
    openai_compatible,
    openai_responses,
    systemone,
)
from llm_gateway.routers.dependencies import close_provider_registry, get_gateway_config
from utils.llm.vertex_policy_metrics import initialize_forbidden_flash_children

# The desktop proxy also imports gateway providers. Only the gateway serves this alert baseline.
initialize_forbidden_flash_children()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    observe_gateway_config_identity(
        get_gateway_config(),
        build_identity=os.getenv('OMI_LLM_GATEWAY_BUILD_IDENTITY', ''),
    )
    refresh = asyncio.create_task(flex_admission.refresh())
    try:
        yield
    finally:
        refresh.cancel()
        await asyncio.gather(refresh, return_exceptions=True)
        await asyncio.gather(
            _run_shutdown_cleanup('accounting_persistence', drain_accounting_persistence_tasks),
            _run_shutdown_cleanup('image_generation_client', openai_compatible.close_image_generation_client),
            _run_shutdown_cleanup('anthropic_messages_client', anthropic_messages.close_anthropic_messages_client),
            _run_shutdown_cleanup('provider_registry', close_provider_registry),
        )


async def _run_shutdown_cleanup(name: str, cleanup: Callable[[], Awaitable[None]]) -> None:
    try:
        await cleanup()
    except Exception:
        logger.exception('LLM gateway shutdown cleanup failed: %s', name)


app = FastAPI(title='Omi LLM Gateway', lifespan=lifespan)
app.add_middleware(FirestoreTierMiddleware)


@app.exception_handler(Exception)
async def unhandled_request_failure(request: Request, exc: Exception) -> JSONResponse:
    """Return a traceable but non-sensitive response for unexpected failures."""
    request_id = request_id_for(request)
    logger.error(
        'Unhandled LLM gateway request failure request_id=%s type=%s',
        request_id,
        type(exc).__name__,
    )
    response = JSONResponse(status_code=500, content={'detail': 'internal server error'})
    response.headers[REQUEST_ID_HEADER] = request_id
    return response


@app.middleware('http')
async def request_correlation(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    if (
        request.method == 'POST'
        and PILOT_ID_HEADER in request.headers
        and request.url.path
        not in {
            '/v1/chat/completions',
            '/v1/chat/completions/operations',
            NOTES_V2_ROUTE,
            '/v1/messages',
            '/v1/embeddings',
            '/v1/systemone',
        }
    ):
        return JSONResponse(status_code=400, content={'detail': 'unmetered pilot route'})
    request_id = resolve_request_id(request.headers.get(REQUEST_ID_HEADER))
    request.state.request_id = request_id
    token = request_id_context.set(request_id)
    try:
        response = await call_next(request)
    finally:
        request_id_context.reset(token)
    response.headers[REQUEST_ID_HEADER] = request_id
    if request.method == 'POST' and request.url.path == '/v1/images/generations':
        logger.info(
            'llm_gateway_access request_id=%s method=POST path=/v1/images/generations status=%s',
            request_id,
            response.status_code,
        )
    return response


app.include_router(health.router)
app.include_router(openai_compatible.router)
app.include_router(openai_responses.router)
app.include_router(embeddings.router)
app.include_router(systemone.router)
app.include_router(anthropic_messages.router)
app.include_router(metrics.router)
