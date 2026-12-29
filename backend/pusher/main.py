import asyncio
import json
import os
from collections.abc import Mapping
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from omi_logging import configure_logging

# Text routes INFO/DEBUG to stdout and WARNING+ to stderr so GKE Cloud Logging does not
# classify routine request logs as ERROR severity (issues #9136, #9138, #9135), and keeps
# textPayload for log metrics until pusher's consumers are admitted for JSON
# (docs/runbooks/structured-logging-rollout.md). Pusher keeps its Uvicorn access lines.
configure_logging('pusher', access_policy='keep', default_format='text')

import firebase_admin
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from firebase_admin import credentials

from config import batch_ready_count_cap, deletion_marker_found_cache
from database.firestore_tier_context import FirestoreTierMiddleware
from utils.rollout_cohorts import configure_rollout_runtime
from utils.stt_cap_cohort import refresh_stt_cap_cohort_forever
from routers import pusher, metrics
from config.memory_rollout import MemoryRolloutMode, rollout_mode_env_value
from services.monthly_usage_shadow import install_month_shadow
from utils.conversations import task_dates
from utils.http_client import close_all_clients
from utils.sync.cap_hold_lifecycle import flush_active
from utils.executors import drain_background_tasks, log_executor_health, start_background_task
from utils.pusher_playback_coordinator import coordinator as playback_coordinator
from utils.readiness import ReadinessGate
from utils.ws_drain import PUSHER_DRAIN
from utils.env_loader import firebase_admin_options
from utils.observability.pusher_http import PusherHTTPMetricsMiddleware
from utils.stt.streaming import validate_streaming_stt_env
from utils.websocket_write_lock import serialize_websocket_drains

serialize_websocket_drains()

firebase_admin_sdk: Any = firebase_admin
try:
    firebase_admin_sdk.get_app()
except ValueError:
    if os.environ.get('SERVICE_ACCOUNT_JSON'):
        service_account_info = json.loads(os.environ["SERVICE_ACCOUNT_JSON"])
        firebase_credentials = credentials.Certificate(service_account_info)
        firebase_admin_sdk.initialize_app(firebase_credentials, options=firebase_admin_options())
    else:
        firebase_admin_sdk.initialize_app(options=firebase_admin_options())


def _validate_static_capabilities(env: Mapping[str, str] | None = None) -> None:
    """Reject a Pusher revision that cannot complete its mandatory finalizer.

    This is a static configuration admission check only. Transient memory or
    datastore availability must not flap process readiness.
    """

    memory_mode = rollout_mode_env_value(env)
    if memory_mode not in {MemoryRolloutMode.write.value, MemoryRolloutMode.read.value}:
        raise RuntimeError(
            'pusher static capability admission failed: '
            'conversation.finalize.persisted requires memory.canonical.mutate'
        )
    validate_streaming_stt_env(env)


async def startup_event() -> None:
    from database.pinecone_partition_state import start_mutations, drain_mutations
    from database.pinecone_mutation_lifecycle import install_shutdown_drain

    _validate_static_capabilities()
    batch_ready_count_cap.configure_pusher_default()
    deletion_marker_found_cache.configure_pusher_default()
    start_mutations()
    app.state.pinecone_restore_signal = install_shutdown_drain(drain_mutations)
    install_month_shadow()
    start_background_task(refresh_stt_cap_cohort_forever(), name='pusher:stt_cap_cohort_refresh')
    start_background_task(log_executor_health(), name='pusher:executor_health')


async def shutdown_event() -> None:
    # Defense-in-depth: close readiness FIRST so the LB stops sending NEW traffic
    # even if the chart preStop hook did not run. Existing in-flight sessions are
    # then drained by drain_background_tasks within the bounded grace period.
    ReadinessGate.begin_drain()
    playback_coordinator().begin_drain()
    from database.pinecone_partition_state import drain_mutations
    from database.pinecone_mutation_lifecycle import drain_on_shutdown

    # A blocked provider may occupy every shared DB worker during shutdown.
    await drain_on_shutdown(drain_mutations)
    if restore_signal := getattr(app.state, 'pinecone_restore_signal', None):
        restore_signal()
    await flush_active(timeout=30.0)
    await asyncio.to_thread(task_dates.drain)
    playback_coordinator().finish_on_shutdown()
    await drain_background_tasks(timeout=10.0)
    await close_all_clients()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    del app
    await startup_event()
    try:
        yield
    finally:
        await shutdown_event()


# Bind private cohort resolution once at the serving composition root.
configure_rollout_runtime()
app = FastAPI(lifespan=lifespan)
app.add_middleware(FirestoreTierMiddleware)
app.add_middleware(PusherHTTPMetricsMiddleware)
app.include_router(pusher.router)
app.include_router(metrics.router)

paths = ['_temp', '_samples', '_segments', '_speech_profiles']
for path in paths:
    if not os.path.exists(path):
        os.makedirs(path)


@app.get('/health')
async def health_check() -> dict[str, str]:
    return {"status": "healthy"}


@app.get('/ready')
async def ready() -> Response:
    # Readiness for the LB: 200 while serving new traffic, 503 once drain begins.
    # Distinct from /health (liveness), which stays 200 as long as the process is alive.
    if ReadinessGate.is_serving():
        return JSONResponse(content={"status": "ready"}, status_code=200)
    return JSONResponse(content={"status": "draining"}, status_code=503)


@app.post('/__internal/drain')
async def drain(request: Request, wait: bool = False) -> Response:
    # Trust boundary: accept ONLY loopback peers (the preStop hook curls this from
    # within the pod). The barrier is request.client.host being 127.0.0.1/::1, NOT
    # network isolation: the Ingress path:/ Prefix does route this path, but an
    # off-pod caller (internal LB) presents a non-loopback peer and is 403'd. This
    # relies on uvicorn NOT running --proxy-headers, so request.client.host is the
    # real TCP peer rather than a spoofable X-Forwarded-For.
    client_host = request.client.host if request.client else None
    if client_host not in {'127.0.0.1', '::1'}:
        return Response(status_code=403)
    # Idempotent: safe to call from both preStop and the lifespan shutdown path.
    ReadinessGate.begin_drain()
    # Then trickle-close Listen->Pusher sockets across PUSHER_DRAIN_JITTER_SECONDS
    # (utils/ws_drain.py); preStop passes wait=true and holds SIGTERM until done.
    playback_coordinator().begin_drain()
    task = PUSHER_DRAIN.begin()
    if wait:
        await asyncio.shield(task)
    return JSONResponse(content={"status": "draining", "open_sockets": PUSHER_DRAIN.open_sockets}, status_code=200)
