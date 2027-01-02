import asyncio
import json
import logging
import os

from omi_logging import configure_logging
from utils.env_loader import firebase_admin_options, load_backend_env
from utils.firebase_admin_runtime import (
    firebase_verify_only_credential,
    install_firebase_auth_mutation_guard,
    install_google_adc_guard,
)
from config.backend_sync_callers import validate_pushd_callers
from config.backend_sync_workers import staging_telemetry_enabled
from config.chat_first_e2e_fixture import is_chat_first_e2e_harness_runtime
from config.listen_quiet_finalization import enabled as quiet_finalization_enabled
from config.request_timeouts import sync_jobs_path_timeouts
from utils.websocket_write_lock import serialize_websocket_drains

load_backend_env()  # No-op if no env files exist (production); stage + local overrides otherwise
install_google_adc_guard()
serialize_websocket_drains()

# Text keeps the INFO-to-stdout / WARNING+-to-stderr split (so GKE does not store
# routine lines as ERROR) and the textPayload that log metrics match, until each
# service's consumers are admitted for JSON (docs/runbooks/structured-logging-rollout.md);
# OMI_LOG_FORMAT=json opts a service in.
# 'platform' is already the effective access policy on Cloud Run; it also stops
# the per-request uvicorn access records on this entrypoint's only GKE
# deployment (backend-listen), where they reached ~21M INFO lines/day
# (~23 GiB/day billed) and duplicate the fronting LB's request records.
configure_logging(os.getenv('K_SERVICE') or 'backend', default_format='text', access_policy='platform')
logger = logging.getLogger(__name__)

import firebase_admin
from fastapi import FastAPI, Request
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse
from starlette.staticfiles import StaticFiles

from database.google_credentials import prepare_google_credentials
from utils.rollout_cohorts import configure_rollout_runtime
from utils.stt_cap_cohort import refresh_stt_cap_cohort_forever

prepare_google_credentials()
install_firebase_auth_mutation_guard()

from utils.observability.sync_upload import SyncUploadMetricsMiddleware
from utils.observability.external_lists import ExternalListMetricsMiddleware
from utils.observability.held_replay import HeldReplayMetricsMiddleware
from utils.observability import listen_rollout
from utils.ws_drain import LISTEN_DRAIN, ListenDrainMiddleware

# app_roles imports every router (the route table) in the original order.
from app_roles import AppRole, mount_routers, role_from_env
from database.batch_account_authority import ErasedAccountMutationRefused
from database.account_deletion_policy import account_deletion_refusal
from database.conversation_effect_fence import AccountUnavailable
from routers import messaging  # also used directly for the adapter runtime below
from routers.pushd_app_integrations import validate_pushd_app_integrations_config
from routers.listen.registry import proactive_message_dispatcher

from utils import auto_monthly_runner, mcp_daily_rollup, payment_action_recovery
from utils.conversations import search_index_retry, typesense_index
from utils.other.timeout import TimeoutMiddleware
from utils.observability import log_langsmith_status
from services.monthly_usage_shadow import install_month_shadow
from utils.http_client import close_all_clients
from utils.cpu_sampler import start_cpu_sampler
from utils.observability.sync_loop import start_worker_loop_lag_probe
from utils.device_signal_metrics import register_device_signal_metrics
from utils.metrics import start_metrics_sidecar_server, stop_metrics_sidecar_server
from utils.observability.sync_phases import shutdown_sync_metrics
from utils.sync.cap_hold_lifecycle import flush_active
from utils.executors import (
    drain_background_tasks,
    log_executor_health,
    run_blocking,
    db_executor,
    erasure_executor,
)
from utils.executors import start_background_task
from utils.batch_pipeline import go_paid_release
from utils.batch_pipeline.realtime_webhooks import drain_batch_realtime_webhooks
from utils.batch_pipeline.serving import start_serving_from_env, stop_serving
from utils.cloud_tasks import (
    is_conversation_batch_purge_dispatch_configured,
    validate_account_deletion_dispatch_configuration,
)
from utils.stt.streaming import validate_streaming_stt_env
from utils.stt.soniox_usage import start_if_configured as start_soniox_usage_if_configured
from utils.stt.live_health import health as live_stt_health
from utils.stt.parakeet_window import batch_pressure
from utils.llm.managed_spend_ledger import shutdown_managed_spend_ledger
from services.conversation_finalization import reconcile_abandoned_byok_finalization_jobs
from services.conversation_finalization import reconcile_listen_finalization_jobs
from services.conversation_finalization import reconcile_stale_in_progress_conversations
from services.conversation_finalization import reconcile_stale_processing_conversations
from database.durable_queue_age import publish_all_queue_oldest_ready_ages
from database.batch_privacy_dead_letter_stock import publish_dead_letter_stock
from database.delete_leftovers import publish_delete_leftovers
from database.batch_privacy_late_sweeps import reconcile_batch_privacy_late_sweeps
from services.users import account_analytics_erasure
from services.users.account_analytics_erasure import reconcile_account_analytics_erases
from services.users.account_deletion import reconcile_pending_deletion_wipes
from utils.conversations.deletion_batch_purge import reconcile_conversation_batch_purges
from utils.other.storage import reconcile_audio_purges
from utils.batch_pipeline.recording_parts import sweep as review_recording_parts
from utils.other.account_gate_app import register_account_gate_handlers
from utils.other.local_storage import local_storage_root_from_env

# Log LangSmith tracing status at startup
log_langsmith_status()


def _initialize_firebase_admin() -> None:
    try:
        firebase_admin.get_app()
    except ValueError:
        _auth_emulator_host = os.environ.get("FIREBASE_AUTH_EMULATOR_HOST", "").strip()
        _firebase_admin_options = firebase_admin_options()
        _verify_only_credential = firebase_verify_only_credential()
        if _verify_only_credential is not None:
            firebase_admin.initialize_app(_verify_only_credential, options=_firebase_admin_options)
        elif _auth_emulator_host:
            for _adc_key in (
                "GOOGLE_APPLICATION_CREDENTIALS",
                "SERVICE_ACCOUNT_JSON",
                "FIREBASE_AUTH_CREDENTIALS_PATH",
            ):
                os.environ.pop(_adc_key, None)
            _firebase_project_id = (
                os.environ.get("FIREBASE_AUTH_PROJECT_ID") or os.environ.get("FIREBASE_PROJECT_ID") or "demo-omi-local"
            )
            firebase_admin.initialize_app(options={"projectId": _firebase_project_id})  # type: ignore[reportUnknownMemberType]  # firebase_admin untyped
        elif os.environ.get("SERVICE_ACCOUNT_JSON"):
            service_account_info = json.loads(os.environ["SERVICE_ACCOUNT_JSON"])
            credentials = firebase_admin.credentials.Certificate(service_account_info)
            firebase_admin.initialize_app(credentials, options=_firebase_admin_options)  # type: ignore[reportUnknownMemberType]  # firebase_admin untyped
        else:
            firebase_admin.initialize_app(options=_firebase_admin_options)  # type: ignore[reportUnknownMemberType]  # firebase_admin untyped


_initialize_firebase_admin()

# Bind private cohort resolution once at the serving composition root.
configure_rollout_runtime()
app = FastAPI()
register_account_gate_handlers(app)


@app.exception_handler(ErasedAccountMutationRefused)
async def erased_account_mutation_refused(_request: Request, _error: ErasedAccountMutationRefused) -> JSONResponse:
    return JSONResponse(status_code=410, content={'detail': 'Account has been erased.'})


@app.exception_handler(AccountUnavailable)
async def account_unavailable(_request: Request, error: AccountUnavailable) -> JSONResponse:
    return JSONResponse(status_code=403, content={'detail': account_deletion_refusal(error.status)})


_local_storage_root = local_storage_root_from_env()
if _local_storage_root is not None:
    _local_storage_root.mkdir(parents=True, exist_ok=True)
    app.mount('/_local/storage', StaticFiles(directory=_local_storage_root), name='local-storage')

# Explicit, default-deny CORS: this API is Bearer-token authenticated (mobile/
# desktop apps, not ambient browser cookies), so no cross-origin browser
# caller needs to be allowed by default. CORS_ALLOWED_ORIGINS lets an operator
# opt a specific web frontend in (comma-separated exact origins — never "*",
# and never combined with allow_credentials, which would let any site read
# authenticated responses for a signed-in visitor).
_cors_allowed_origins = [o.strip() for o in os.getenv('CORS_ALLOWED_ORIGINS', '').split(',') if o.strip()]
if '*' in _cors_allowed_origins:
    raise RuntimeError('CORS_ALLOWED_ORIGINS must not contain "*" — list explicit origins instead')
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_allowed_origins,
    allow_credentials=False,
    allow_methods=['*'],
    allow_headers=['*'],
    expose_headers=[
        'X-Omi-Effective-Limit',
        'X-Omi-Has-More',
        'X-Omi-Next-Offset',
        'X-Omi-Next-Cursor',
        'X-Omi-Day-Cursor',
        'X-Next-Cursor',
        'X-Scan-Truncated',
        'X-Omi-Memory-Canonical-Lifecycle-Exposed',
        'X-Omi-Memory-Default-Delete-Supported',
        'X-Omi-Memory-Device-Scope-Supported',
        'X-Omi-Memory-Next-Cursor',
        'X-Omi-List-Truncated',
    ],
)

# B8: OMI_ROLE selects the routers this process serves (default `all` = every router, today's order).
# The route table and roles live in app_roles.py; the router imports above stay static so the image
# source-closure and import-time checks still see every router. An unknown OMI_ROLE fails startup.
OMI_APP_ROLE = role_from_env()
mount_routers(app, OMI_APP_ROLE, include_harness=is_chat_first_e2e_harness_runtime())

methods_timeout = {
    "GET": os.environ.get('HTTP_GET_TIMEOUT'),
    "POST": os.environ.get('HTTP_POST_TIMEOUT'),
    "PUT": os.environ.get('HTTP_PUT_TIMEOUT'),
    "PATCH": os.environ.get('HTTP_PATCH_TIMEOUT'),
    "DELETE": os.environ.get('HTTP_DELETE_TIMEOUT'),
}

# Keep the in-request Cloud Tasks pipeline cap below its 1800s lock TTL so no lock expires under live work.
paths_timeout = {
    "/v1/mcp/voice-inbox/wait": 60,  # Same 50s wake as /v1/mcp/chat/wait.
    "/v1/mcp/chat/wait": 60,  # Allow a 50s authenticated wake plus connection and authorization checks.
    "/v2/cap-hold-recovery/sweep": 1710,  # Await bounded redrive under Scheduler's 1740s deadline.
    "/v2/batch-pipeline/recover-quarantine": 1500,  # Await paid STT and durable settlement within the task request.
    "/v2/pipeline-ledger/census": 60,  # Bounded owner window read; fail closed rather than hold the request.
    **sync_jobs_path_timeouts(),
    "/v2/internal/imports/limitless/run": os.environ.get('HTTP_SYNC_JOBS_RUN_TIMEOUT', 1500),
    "/v2/dream-agent/sweep": 150,  # Enabled Dream routes use the 1710s cap in TimeoutMiddleware.
    "/v2/candidate-integrations/sweep": 90,  # Sweep stops at 50s; Scheduler allows 120s.
    "/v2/summary-auto-retry/sweep": 600,  # Two waves of 165 s reprocess budgets; Scheduler allows 600s.
    "/v2/dream-agent/canary": 90,
    "/v1/dream/runs": 90,
    "/v2/audio-merge-jobs/run": os.environ.get('HTTP_AUDIO_MERGE_RUN_TIMEOUT', 600),
    "/v1/users/account-deletion-wipes/run": os.environ.get('HTTP_ACCOUNT_DELETION_WIPE_RUN_TIMEOUT', 1500),
    # Same queue and dispatch deadline; a heavy owner's batch scan runs for minutes.
    "/v1/conversations/deletion-batch-purges/run": os.environ.get('HTTP_ACCOUNT_DELETION_WIPE_RUN_TIMEOUT', 1500),
    "/v1/conversation-finalization-jobs/run": os.environ.get('HTTP_LISTEN_FINALIZATION_RUN_TIMEOUT', 1500),
    # One v3 backfill step: a partition's outline pass, then notes until a 20-minute step deadline.
    "/v1/conversations-v3/backfill": 1500,
    # STT proxy: 30s slot wait + 300s parakeet client budget (get_stt_proxy_client)
    # + headroom for auth and the multipart spool read; the default POST timeout
    # would cut long files off mid-transcription.
    "/v1/stt/transcribe": os.environ.get('HTTP_STT_TRANSCRIBE_TIMEOUT', 350),
}

app.add_middleware(TimeoutMiddleware, methods_timeout=methods_timeout, paths_timeout=paths_timeout)

from utils.byok import BYOKMiddleware
from utils.llm.desktop_proxy_lifetime import DesktopProxyDeadlineMiddleware

app.add_middleware(BYOKMiddleware)

from database.firestore_tier_context import FirestoreTierMiddleware

app.add_middleware(FirestoreTierMiddleware)
app.add_middleware(SyncUploadMetricsMiddleware)
app.add_middleware(ExternalListMetricsMiddleware)
app.add_middleware(ListenDrainMiddleware)
if listen_rollout.ENABLED:
    app.add_middleware(listen_rollout.ListenRolloutMiddleware)

# Compress buffered JSON responses for clients that send Accept-Encoding: gzip
# (browsers, web admin, OkHttp); streaming endpoints are exempt so token/audio
# chunk boundaries and first-byte latency survive. Registered before the
# DesktopProxyDeadlineMiddleware so that one stays outermost (pinned by
# test_desktop_proxy_lifetime.py).
from utils.other.response_gzip import GatedGZipMiddleware

app.add_middleware(GatedGZipMiddleware)
app.add_middleware(HeldReplayMetricsMiddleware)  # Count encoded body bytes outside gzip.

app.add_middleware(DesktopProxyDeadlineMiddleware)


def _run_fsr_loop(loop_name, callback, interval_seconds):
    """Run on the DB executor, including Redis admission and origin attribution."""
    from database.firestore_read_origin import read_origin
    from database.durable_queue_age import withdraw_queue_oldest_ready_ages
    from utils.other.fsr_leader_lease import loop_lease

    def attributed():
        with read_origin(f'job:{loop_name}'):
            return callback()

    on_skip = withdraw_queue_oldest_ready_ages if loop_name == 'publish_all_queue_oldest_ready_ages' else None
    if loop_name == 'reconcile_conversation_batch_purges':
        from database.conversation_batch_purge_jobs import clear_source_observations
        from database.privacy_check_metrics import withdraw_originals

        def withdraw_purge_samples():
            clear_source_observations()
            withdraw_originals()

        on_skip = withdraw_purge_samples

    return loop_lease(loop_name).run(attributed, interval_seconds, on_skip=on_skip) or {}


# Install while importing on the main thread, after the server's signal setup.
from utils.other.fsr_leader_lease import install_loop_lease_sigterm_handler

install_loop_lease_sigterm_handler()

# Live STT: deaths after SIGTERM are our rolling restart, not provider evidence.
from utils.stt.pod_drain import install_drain_signal_marker
from utils.listen_finalization_local import drain_local_byok_finalizations
from utils.other.live_audio_hold import drain_held_audio, drain_writer_settlements

install_drain_signal_marker(LISTEN_DRAIN)


@app.on_event("startup")  # type: ignore[reportDeprecated]  # FastAPI on_event still functional; lifespan migration would change app wiring
async def startup_event():
    from utils.messaging.adapters.runtime import start_adapters
    from database.pinecone_partition_state import start_mutations, drain_mutations
    from database.pinecone_mutation_lifecycle import install_shutdown_drain

    validate_pushd_callers()
    start_mutations()
    app.state.pinecone_restore_signal = install_shutdown_drain(drain_mutations)
    app.state.messaging_runtime = await start_adapters(messaging.register_adapter)
    register_device_signal_metrics()
    if os.getenv('K_SERVICE') == 'backend-integration':
        # These metric families otherwise load on the first Finish.
        from utils.conversations.v3 import fast_finish

        fast_finish.register_metrics()
    install_month_shadow()
    start_metrics_sidecar_server()
    start_cpu_sampler(app)
    start_worker_loop_lag_probe(app)
    if listen_rollout.ENABLED:
        start_background_task(listen_rollout.refresh_forever(), name='listen_rollout_accounting')
    start_background_task(refresh_stt_cap_cohort_forever(), name='stt_cap_cohort_refresh')
    start_background_task(live_stt_health.refresh_forever(), name='live_stt_fleet_health')
    from utils.held_content_cohort import refresh_held_content_cohort_forever

    start_background_task(refresh_held_content_cohort_forever(), name='held_content_cohort_refresh')
    batch_pressure.start_from_env()
    app.state.batch_pipeline_serving = start_serving_from_env()
    start_soniox_usage_if_configured(start_background_task)
    validate_account_deletion_dispatch_configuration()
    validate_pushd_app_integrations_config()
    validate_streaming_stt_env()
    start_background_task(log_executor_health(), name='executor_health')
    _start_maintenance()
    start_background_task(proactive_message_dispatcher(), name='proactive_message_dispatcher')


def _start_maintenance() -> None:
    if staging_telemetry_enabled():
        # Trial telemetry (SCA-6161): one bounded staging-tree walk per instance.
        from utils.sync.staging_bytes import start_staging_sampler

        start_staging_sampler()
    if OMI_APP_ROLE in (AppRole.ALL, AppRole.API):
        if mcp_daily_rollup.enabled():
            start_background_task(mcp_daily_rollup.sweep_forever(), name='mcp_daily_rollup')
    # Drain account-deletion wipes orphaned by a previous deploy/restart. Offloaded
    # to db_executor so the blocking Firestore queries don't stall event-loop startup.
    start_background_task(
        run_blocking(db_executor, _drain_pending_deletion_wipes),
        name='startup_deletion_wipe_reconcile',
    )
    # Periodic reconciliation ensures stale retrying claims (worker crashed) and
    # new pending/failed wipes are retried without requiring a restart.
    start_background_task(_periodic_deletion_wipe_reconcile(), name='periodic_deletion_wipe_reconcile')
    start_background_task(
        run_blocking(db_executor, _drain_listen_finalization_jobs),
        name='startup_listen_finalization_reconcile',
    )
    start_background_task(
        run_blocking(db_executor, _drain_stale_processing_conversations),
        name='startup_stale_processing_reconcile',
    )
    start_background_task(
        run_blocking(db_executor, _drain_stale_in_progress_conversations),
        name='startup_stale_in_progress_reconcile',
    )
    start_background_task(
        run_blocking(db_executor, _drain_abandoned_byok_finalization_jobs),
        name='startup_byok_abandonment_reconcile',
    )
    start_background_task(_periodic_listen_finalization_reconcile(), name='periodic_listen_finalization_reconcile')
    if os.getenv('K_SERVICE') == 'backend':
        start_background_task(payment_action_recovery.drain_forever(), name='payment_action_recovery')
    # Automatic moves to monthly left open (a crash mid-move): finished whatever the test's rule says.
    # The same timer tells the notifications job, which has no flag store, whether that rule is on.
    start_background_task(auto_monthly_runner.reconcile_forever(), name='auto_monthly_reconcile')
    # Sole dispatcher of conversation batch-purge obligations (deletes only arm them).
    start_background_task(
        run_blocking(erasure_executor, _drain_conversation_batch_purges),
        name='startup_conversation_batch_purge_reconcile',
    )
    start_background_task(
        _periodic_conversation_batch_purge_reconcile(), name='periodic_conversation_batch_purge_reconcile'
    )
    # Only hosts that can reach workerd compete for this lease; elsewhere a won tick would do nothing.
    if go_paid_release.session_log_configured():
        start_background_task(_periodic_go_paid_release_reconcile(), name='periodic_go_paid_release_reconcile')
    # Only the host that holds the PostHog erase key competes for this lease.
    if account_analytics_erasure.analytics_erase_configured():
        start_background_task(_periodic_account_analytics_erase(), name='periodic_account_analytics_erase')
    if is_conversation_batch_purge_dispatch_configured():
        start_background_task(
            _periodic_batch_privacy_dead_letter_stock(), name='periodic_batch_privacy_dead_letter_stock'
        )
    # Only hosts that can reach the search index compete for the retry slot.
    if typesense_index.typesense_configured():
        start_background_task(search_index_retry.drain_forever(), name='conversation_search_index_retry')
    start_background_task(_periodic_durable_queue_age_publish(), name='periodic_durable_queue_age_publish')


def _drain_pending_deletion_wipes():
    """Best-effort reconciliation of pending/failed account-deletion wipes on startup."""
    try:
        result = _run_fsr_loop(
            'reconcile_pending_deletion_wipes',
            reconcile_pending_deletion_wipes,
            _deletion_wipe_reconcile_interval_seconds(),
        )
        if result.get('requeued'):
            logger.info(f"Startup deletion-wipe reconciliation: {result}")
    except Exception as e:
        logger.error(f"Startup deletion-wipe reconciliation failed: {e}")


def _deletion_wipe_reconcile_interval_seconds() -> int:
    try:
        seconds = int(os.getenv('DELETION_WIPE_RECONCILE_INTERVAL_SECONDS', '300'))
    except ValueError:
        seconds = 300
    return max(1, seconds)


async def _periodic_deletion_wipe_reconcile(interval_seconds: int | None = None):
    """Periodically reconcile orphaned or failed account-deletion wipes.

    Runs every 5 minutes (default) so stale retrying claims and new
    pending/failed wipes are retried without requiring a restart.
    """
    if interval_seconds is None:
        interval_seconds = _deletion_wipe_reconcile_interval_seconds()
    from utils.other.fsr_leader_lease import poll_delay

    while True:
        await asyncio.sleep(poll_delay(interval_seconds, deletion=True))
        try:
            result = await run_blocking(
                db_executor,
                _run_fsr_loop,
                'reconcile_pending_deletion_wipes',
                reconcile_pending_deletion_wipes,
                interval_seconds,
            )
            if result.get('requeued'):
                logger.info(f"Periodic deletion-wipe reconciliation: {result}")
        except Exception as e:
            logger.error(f"Periodic deletion-wipe reconciliation failed: {e}")


def _reconcile_batch_erasure():
    from database.go_conversation_purge import reconcile

    try:
        reconcile_audio_purges()
    except Exception as error:
        logger.error("Audio gate recovery failed (%s)", type(error).__name__)
    try:
        review_recording_parts()
    except Exception as error:
        logger.error('event=recording_part_review_failed error_type=%s', type(error).__name__)
    result = reconcile_conversation_batch_purges()
    if is_conversation_batch_purge_dispatch_configured():
        reconcile_batch_privacy_late_sweeps()
    try:
        reconcile()
    except Exception as error:
        logger.warning("Go conversation purge reconciliation failed (%s)", type(error).__name__)
    return result


def reconcile_go_paid_releases():
    return {'answered': go_paid_release.reconcile()}


async def _periodic_go_paid_release_reconcile(interval_seconds: int = go_paid_release.RECONCILE_INTERVAL_SECONDS):
    """Retry owed paid-plan releases of parked Go chunks under their own lease."""
    from utils.other.fsr_leader_lease import poll_delay

    while True:
        await asyncio.sleep(poll_delay(interval_seconds))
        try:
            result = await run_blocking(
                db_executor, _run_fsr_loop, 'reconcile_go_paid_releases', reconcile_go_paid_releases, interval_seconds
            )
            if result.get('answered'):
                logger.info(f"Periodic Go paid release reconciliation: {result}")
        except Exception as e:
            logger.error(f"Periodic Go paid release reconciliation failed: {e}")


async def _periodic_account_analytics_erase(
    interval_seconds: int = account_analytics_erasure.RECONCILE_INTERVAL_SECONDS,
):
    """Erase finished account deletions from PostHog under their own lease; the wipe never waits for it."""
    from utils.other.fsr_leader_lease import poll_delay

    while True:
        await asyncio.sleep(poll_delay(interval_seconds))
        try:
            await run_blocking(
                db_executor,
                _run_fsr_loop,
                'reconcile_account_analytics_erases',
                reconcile_account_analytics_erases,
                interval_seconds,
            )
        except Exception as e:
            logger.error(f"Periodic account analytics erase failed: {e}")


def _drain_conversation_batch_purges():
    """Best-effort dispatch of due batch-purge obligations right after a restart/deploy."""
    try:
        result = _run_fsr_loop(
            'reconcile_conversation_batch_purges',
            _reconcile_batch_erasure,
            _conversation_batch_purge_reconcile_interval_seconds(),
        )
        if result.get('dispatched') or result.get('held_for_consumer'):
            logger.info(f"Startup conversation batch-purge reconciliation: {result}")
    except Exception as e:
        logger.error(f"Startup conversation batch-purge reconciliation failed: {e}")


def _conversation_batch_purge_reconcile_interval_seconds() -> int:
    try:
        seconds = int(os.getenv('CONVERSATION_BATCH_PURGE_RECONCILE_INTERVAL_SECONDS', '60'))
    except ValueError:
        seconds = 60
    return max(1, seconds)


async def _periodic_conversation_batch_purge_reconcile(interval_seconds: int | None = None):
    """Dispatch due conversation batch-purge obligations (new, lost, exhausted, released holds)."""
    if interval_seconds is None:
        interval_seconds = _conversation_batch_purge_reconcile_interval_seconds()
    from utils.other.fsr_leader_lease import poll_delay

    while True:
        await asyncio.sleep(poll_delay(interval_seconds))
        try:
            result = await run_blocking(
                erasure_executor,
                _run_fsr_loop,
                'reconcile_conversation_batch_purges',
                _reconcile_batch_erasure,
                interval_seconds,
            )
            if any(result.get(key) for key in ('dispatched', 'queued', 'held_for_consumer', 'enqueue_failed')):
                logger.info(f"Periodic conversation batch-purge reconciliation: {result}")
        except Exception as e:
            logger.error(f"Periodic conversation batch-purge reconciliation failed: {e}")


async def _periodic_batch_privacy_dead_letter_stock():
    while True:
        await run_blocking(db_executor, publish_dead_letter_stock)
        await run_blocking(db_executor, publish_delete_leftovers)
        await asyncio.sleep(30)


def _drain_listen_finalization_jobs():
    """Best-effort durable finalization recovery after a restart/deploy."""
    try:
        result = _run_fsr_loop(
            'reconcile_listen_finalization_jobs',
            reconcile_listen_finalization_jobs,
            _listen_finalization_reconcile_interval_seconds(),
        )
        if result.get('requeued'):
            logger.info(f"Startup listen-finalization reconciliation: {result}")
    except Exception as e:
        logger.error(f"Startup listen-finalization reconciliation failed: {e}")


def _drain_stale_processing_conversations():
    """Best-effort recovery of bare-`processing` conversations orphaned by a sync-route crash."""
    try:
        result = _run_fsr_loop(
            'reconcile_stale_processing_conversations',
            reconcile_stale_processing_conversations,
            _listen_finalization_reconcile_interval_seconds(),
        )
        if result.get('completed') or result.get('migrated'):
            logger.info(f"Startup stale-processing reconciliation: {result}")
    except Exception as e:
        logger.error(f"Startup stale-processing reconciliation failed: {e}")


def _drain_stale_in_progress_conversations():
    """Best-effort durable admission of content-bearing listen zombies."""
    try:
        result = _run_fsr_loop(
            'reconcile_stale_in_progress_conversations',
            reconcile_stale_in_progress_conversations,
            _listen_finalization_reconcile_interval_seconds(),
        )
        if result.get('enqueued') or result.get('verified'):
            logger.info(f"Startup stale-in-progress reconciliation: {result}")
    except Exception as e:
        logger.error(f"Startup stale-in-progress reconciliation failed: {e}")


def _drain_abandoned_byok_finalization_jobs():
    """Best-effort disposition of BYOK finalization jobs no live session can claim."""
    try:
        result = _run_fsr_loop(
            'reconcile_abandoned_byok_finalization_jobs',
            reconcile_abandoned_byok_finalization_jobs,
            _listen_finalization_reconcile_interval_seconds(),
        )
        if result.get('abandoned'):
            logger.info(f"Startup byok-abandonment reconciliation: {result}")
    except Exception as e:
        logger.error(f"Startup byok-abandonment reconciliation failed: {e}")


def _listen_finalization_reconcile_interval_seconds(*, quiet_checks: bool = True) -> int:
    """Periodic reconcile cadence; overridable for hermetic behavioral tests."""
    default_seconds = 60 if quiet_checks and quiet_finalization_enabled() else 300
    try:
        seconds = int(os.getenv('LISTEN_FINALIZATION_RECONCILE_INTERVAL_SECONDS', str(default_seconds)))
    except ValueError:
        seconds = default_seconds
    return max(1, seconds)


async def _periodic_listen_finalization_reconcile(interval_seconds: int | None = None):
    """Replay stale finalization leases and publish durable backlog metrics."""
    if interval_seconds is None:
        interval_seconds = _listen_finalization_reconcile_interval_seconds()
    from utils.other.fsr_leader_lease import poll_delay, singleton_loops_enabled

    while True:
        await asyncio.sleep(poll_delay(interval_seconds))
        try:
            result = await run_blocking(
                db_executor,
                _run_fsr_loop,
                'reconcile_listen_finalization_jobs',
                reconcile_listen_finalization_jobs,
                interval_seconds,
            )
            if result.get('requeued'):
                logger.info(f"Periodic listen-finalization reconciliation: {result}")
        except Exception as e:
            logger.error(f"Periodic listen-finalization reconciliation failed: {e}")
        try:
            stale_result = await run_blocking(
                db_executor,
                _run_fsr_loop,
                'reconcile_stale_processing_conversations',
                reconcile_stale_processing_conversations,
                interval_seconds,
            )
            if stale_result.get('completed') or stale_result.get('migrated'):
                logger.info(f"Periodic stale-processing reconciliation: {stale_result}")
        except Exception as e:
            logger.error(f"Periodic stale-processing reconciliation failed: {e}")
        try:
            in_progress_result = await run_blocking(
                db_executor,
                _run_fsr_loop,
                'reconcile_stale_in_progress_conversations',
                reconcile_stale_in_progress_conversations,
                interval_seconds,
            )
            if in_progress_result.get('enqueued') or in_progress_result.get('verified'):
                logger.info(f"Periodic stale-in-progress reconciliation: {in_progress_result}")
        except Exception as e:
            logger.error(f"Periodic stale-in-progress reconciliation failed: {e}")
        try:
            byok_result = await run_blocking(
                db_executor,
                _run_fsr_loop,
                'reconcile_abandoned_byok_finalization_jobs',
                reconcile_abandoned_byok_finalization_jobs,
                interval_seconds,
            )
            if byok_result.get('abandoned'):
                logger.info(f"Periodic byok-abandonment reconciliation: {byok_result}")
        except Exception as e:
            logger.error(f"Periodic byok-abandonment reconciliation failed: {e}")
        if singleton_loops_enabled():
            continue  # The alert publisher has an independent takeover clock.
        try:
            await run_blocking(
                db_executor,
                _run_fsr_loop,
                'publish_all_queue_oldest_ready_ages',
                publish_all_queue_oldest_ready_ages,
                interval_seconds,
            )
        except Exception as e:
            logger.error(f"Periodic durable-queue age publish failed: {e}")


async def _periodic_durable_queue_age_publish(interval_seconds: int | None = None):
    """Sample immediately and retry ownership independently of recovery scans."""
    from utils.other.fsr_leader_lease import poll_delay, singleton_loops_enabled

    if interval_seconds is None:
        interval_seconds = _listen_finalization_reconcile_interval_seconds(quiet_checks=False)
    while True:
        if singleton_loops_enabled():
            try:
                await run_blocking(
                    db_executor,
                    _run_fsr_loop,
                    'publish_all_queue_oldest_ready_ages',
                    publish_all_queue_oldest_ready_ages,
                    interval_seconds,
                )
            except Exception as e:
                logger.error(f"Periodic durable-queue age publish failed: {e}")
        await asyncio.sleep(poll_delay(interval_seconds, queue_age=True))


@app.on_event("shutdown")  # type: ignore[reportDeprecated]  # FastAPI on_event still functional; lifespan migration would change app wiring
async def shutdown_event():
    # Keep the shutdown cleanup self-contained for isolated lifecycle callers.
    import logging

    from utils.conversations import task_dates
    from utils.executors import db_executor, run_blocking
    from database.pinecone_partition_state import drain_mutations
    from database.pinecone_mutation_lifecycle import drain_on_shutdown

    # Run before other bounded drains consume the platform shutdown grace.
    # Do not queue behind the same DB workers whose provider calls are draining.
    await drain_on_shutdown(drain_mutations)
    # Before anything that closes the executors, Firestore or storage clients its last attempts need.
    await drain_held_audio()
    await drain_local_byok_finalizations()
    if restore_signal := getattr(app.state, 'pinecone_restore_signal', None):
        restore_signal()

    runtime = getattr(app.state, 'messaging_runtime', None)
    if runtime:
        stop, task = runtime
        stop.set()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
    if (serving_task := getattr(app.state, 'batch_pipeline_serving', None)) is not None:
        await stop_serving(serving_task)
    # After the last projection producer stops; deliveries need db_executor, which interpreter exit closes.
    await drain_batch_realtime_webhooks()
    await batch_pressure.stop()
    await flush_active(timeout=30.0)
    await drain_background_tasks(timeout=10.0)
    from utils.other.fsr_leader_lease import release_loop_leases
    from utils.other.fsr_leader_lease import singleton_loops_enabled
    from database.durable_queue_age import withdraw_queue_oldest_ready_ages

    try:
        if singleton_loops_enabled():
            await asyncio.to_thread(release_loop_leases)
        else:
            await run_blocking(db_executor, release_loop_leases)
    except Exception:
        logging.getLogger(__name__).warning('fsr_leader_lease release scheduling failed; leases will expire')
    if singleton_loops_enabled():
        withdraw_queue_oldest_ready_ages()
    await shutdown_managed_spend_ledger()
    await shutdown_sync_metrics()
    await drain_writer_settlements()
    await close_all_clients()
    stop_metrics_sidecar_server()
    # Date questions and exports use worker pools that stay open until interpreter exit.
    await run_blocking(db_executor, task_dates.drain)


paths = ['_temp', '_samples', '_segments', '_speech_profiles']
for path in paths:
    os.makedirs(path, exist_ok=True)
