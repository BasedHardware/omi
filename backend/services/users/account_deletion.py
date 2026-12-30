from __future__ import annotations

from config import directory_routing
from config.llm_spend import pinecone_enabled
from database.directory.wipe import purge_owner_planes

from database.messaging import MessagingStore

import asyncio
from collections.abc import Awaitable, Mapping
from collections import Counter as Tally
from contextlib import ExitStack
from contextvars import copy_context
import logging
from threading import Event
import time
from datetime import datetime, timezone
from typing import Any, Callable, Literal, NotRequired, TypedDict, cast

from firebase_admin import auth as firebase_auth

from database import (
    account_redis_keys,
    account_wipe_budget,
    redis_db,
    rpc_deadline,
    speaker_evidence_verification,
    vector_db,
)
from database.account_wipe_budget import ContinueWipe as _ContinueWipe
from database.account_wipe_budget import WipeRevoked
from database.sync_jobs import release_job_run_lock, renew_job_run_lock
from database import _client as database_client
from database.legal_holds import (
    LegalHoldActive,
    account_wipe_gate,
    acquire_destructive_operation,
    assert_account_deletion_permitted,
    assert_destructive_gate_still_ours,
    finish_destructive_operation,
    mark_remote_erasure,
)
from database.dev_api_key import delete_dev_key, get_dev_keys_for_user
from database.mcp_api_key import delete_mcp_key, get_mcp_keys_for_user
from database.mcp_oauth import delete_user_oauth_credentials
from database import account_deletion_grace as deletion_grace_db
from database import account_deletion_marker as deletion_marker_db
from database import account_deletion_policy
from database.account_deletion_operational_holds import OperationalStorageHoldBlocked
from database.account_deletion_plugin_holdback import (
    PluginHoldbackMarkerMissingError,
    PluginHoldbackReadError,
    log_plugin_holdback_unavailable,
    resolve_preserved_plugin_app_ids_for_account,
)
from database import go_queue_erase as go_erase_db
from database.guarded_scan import GuardedScan
from database import users as users_db
from database import processing_backlog as processing_backlog_db
from database.action_items import get_action_item_ids
from database.conversations import get_conversation_ids, get_conversation_photos
from database.screen_activity import get_screen_activity_ids
from database import frame_requests as frame_requests_db
from database.vector_db import (
    delete_action_item_vectors_batch,
    delete_conversation_vectors_batch,
    delete_memory_vectors_batch,
    delete_screen_activity_vectors,
    delete_transcript_chunk_vectors_batch,
)
from utils import play_publisher, stripe as stripe_utils
from utils.cloud_tasks import (
    assert_inline_account_deletion_permitted,
    enqueue_account_deletion_wipe,
    is_account_deletion_dispatch_enabled,
)
from utils.executors import (
    cleanup_executor,
    run_blocking,
    start_background_task,
    submit_with_context,
    wipe_heartbeat_executor,
)
from utils.log_sanitizer import sanitize
from utils.observability.fallback import record_fallback
from utils.other import endpoints as auth
from utils.memory.canonical_memory_adapter import purge_canonical_derived_user_data
from utils.memory.memory_service import MemoryService
from utils.memory.memory_system import delete_canonical_memory_maintenance_registry_entry
from utils.other.chat_file import delete_all_chat_files
from utils.other.lake_wipe import destroy_owner_lake_keys, purge_owner_lake_content
from utils.other.storage import delete_all_conversation_recordings, delete_all_user_storage_objects
from utils.retrieval.frame_request_storage import (
    delete_all_frame_request_pixels_for_user,
    delete_frame_request_pixels_for_user,
)
from utils.twilio_service import delete_user_caller_ids_strict as delete_user_caller_ids
from utils.integration_telemetry import emit_posthog_event
from services.users import account_deletion_recheck
from services.users.agent_vm_account_cleanup import delete_agent_vm_for_account
from services.users.go_queue_erase import go_queue_erase_required, require_committed_erase
from config.account_deletion_grace import (
    account_deletion_grace_enabled,
    account_deletion_grace_window,
    account_deletion_grace_window_days,
)
from utils.sync.cap_hold import read_held_audio_summary

logger = logging.getLogger(__name__)


class PurgeFailure(TypedDict):
    operation: str
    error: str


class PurgeResult(TypedDict):
    required_failures: list[PurgeFailure]
    best_effort_failures: list[PurgeFailure]
    vectors_deleted: int
    recordings_deleted: int
    operational_hold_blocked: NotRequired[bool]


ACCOUNT_DELETION_WIPE_COMPLETED = 'Account Deletion Wipe Completed'
ACCOUNT_DELETION_WIPE_FAILED = 'Account Deletion Wipe Failed'
ACCOUNT_DELETION_WIPE_BLOCKED = 'Account Deletion Wipe Blocked'
WipeOutcome = Literal[True, False, 'continue', 'blocked_operational_hold', 'blocked_legal_hold']


def _historical_memory_ids(uid: str) -> list[str]:
    """Enumerate historical provider identities through the universal owner."""

    return MemoryService().list_historical_memory_ids(uid)


def _delete_memory_maintenance_registry(uid: str) -> None:
    """Remove the content-free global inventory marker during account wipe."""

    delete_canonical_memory_maintenance_registry_entry(uid, db_client=database_client.get_data_plane_firestore_client())


def delete_account_credentials(uid: str) -> None:
    """Revoke UID-bearing credentials that live outside users/{uid}."""
    for key in get_dev_keys_for_user(uid):
        delete_dev_key(uid, key.id)
    for key in get_mcp_keys_for_user(uid):
        delete_mcp_key(uid, key.id)
    delete_user_oauth_credentials(uid)


def purge_derived_user_data(uid: str, *, before_storage_page: Callable[[], None]) -> PurgeResult:
    """Purge a user's derived data outside Firestore.

    ``before_storage_page`` proves the wipe may continue. What it raises ends the
    whole purge instead of becoming one failed step among others.

    Required failures must block the Firestore wipe because those IDs are
    stored in Firestore and may become unrecoverable after ``delete_user_data``.
    Best-effort failures are safe to retry independently or leave behind.
    """
    result: PurgeResult = {
        'required_failures': [],
        'best_effort_failures': [],
        'vectors_deleted': 0,
        'recordings_deleted': 0,
    }

    def record_failure(
        kind: Literal['required_failures', 'best_effort_failures'], operation: str, error: Exception
    ) -> None:
        # An active hold stops the entire wipe, including the remaining purge steps.
        if type(error) is LegalHoldActive or isinstance(error, _ContinueWipe):
            raise error
        result[kind].append({'operation': operation, 'error': sanitize(str(error))})

    def require_deleted_count(operation: str, expected: int, deleted: int | None):
        if expected and isinstance(deleted, int) and deleted < expected:
            raise RuntimeError(f'{operation} only deleted {deleted}/{expected} records')

    def require_vector_index(operation: str):
        if vector_db.ensure_account_purge_index() is None:
            raise RuntimeError(f'Pinecone index not initialized for {operation}')

    # Pinecone Exit: OMI_PINECONE_ENABLED off stops every ordinary vector write,
    # read and delete, but the account wipe still purges this user's pre-flip
    # vectors (bypass_kill_switch) until PR 2 drops the index. Off with Pinecone
    # unconfigured, there is no index to purge, so the wipe skips it.
    purge_vectors = pinecone_enabled() or vector_db.pinecone_configured()
    if not purge_vectors:
        logger.warning('delete_account vector purge skipped: OMI_PINECONE_ENABLED is off and Pinecone is unconfigured')

    try:
        conversation_ids = get_conversation_ids(uid) if purge_vectors else []
        if conversation_ids:
            require_vector_index('conversation_vectors')
            delete_conversation_vectors_batch(uid, conversation_ids, bypass_kill_switch=True)
            result['vectors_deleted'] += len(conversation_ids)
    except Exception as e:
        record_failure('required_failures', 'conversation_vectors', e)
        logger.error(f'delete_account purge conversation vectors failed for {uid}: {sanitize(str(e))}')

    try:
        conversation_ids = get_conversation_ids(uid) if purge_vectors else []
        if conversation_ids:
            require_vector_index('transcript_chunk_vectors')
            result['vectors_deleted'] += (
                delete_transcript_chunk_vectors_batch(
                    uid, conversation_ids, raise_on_failure=True, bypass_kill_switch=True
                )
                or 0
            )
    except Exception as e:
        record_failure('required_failures', 'transcript_chunk_vectors', e)
        logger.error(f'delete_account purge transcript chunk vectors failed for {uid}: {sanitize(str(e))}')

    try:
        # The service owns the historical physical-ID inventory. Canonical
        # provider identities are purged by the canonical derived-data closure
        # below, while the recursive Firestore wipe removes items, overrides,
        # evidence, journals, and task sidecars under users/{uid}.
        memory_ids = _historical_memory_ids(uid) if purge_vectors else []
        if memory_ids:
            require_vector_index('memory_vectors')
            deleted = delete_memory_vectors_batch(uid, memory_ids, bypass_kill_switch=True)
            require_deleted_count('memory_vectors', len(memory_ids), deleted)
            result['vectors_deleted'] += deleted or 0
    except Exception as e:
        record_failure('required_failures', 'memory_vectors', e)
        logger.error(f'delete_account purge memory vectors failed for {uid}: {sanitize(str(e))}')

    try:
        action_item_ids = get_action_item_ids(uid) if purge_vectors else []
        if action_item_ids:
            require_vector_index('action_item_vectors')
            delete_action_item_vectors_batch(uid, action_item_ids, bypass_kill_switch=True)
            result['vectors_deleted'] += len(action_item_ids)
    except Exception as e:
        record_failure('required_failures', 'action_item_vectors', e)
        logger.error(f'delete_account purge action item vectors failed for {uid}: {sanitize(str(e))}')

    try:
        screen_activity_ids = get_screen_activity_ids(uid) if purge_vectors else []
        if screen_activity_ids:
            require_vector_index('screen_activity_vectors')
            delete_screen_activity_vectors(uid, screen_activity_ids, bypass_kill_switch=True)
            result['vectors_deleted'] += len(screen_activity_ids)
    except Exception as e:
        record_failure('required_failures', 'screen_activity_vectors', e)
        logger.error(f'delete_account purge screen activity vectors failed for {uid}: {sanitize(str(e))}')

    try:
        if purge_vectors:
            vector_db.delete_all_user_vector_copies(uid, bypass_kill_switch=True)
    except Exception as e:
        record_failure('required_failures', 'all_vector_copies', e)
        logger.error(f'delete_account purge all vector copies failed for {uid}: {sanitize(str(e))}')

    try:
        result['recordings_deleted'] = delete_all_conversation_recordings(uid) or 0
    except Exception as e:
        record_failure('required_failures', 'conversation_recordings', e)
        logger.error(f'delete_account purge recordings failed for {uid}: {sanitize(str(e))}')

    may_continue = True

    def before_page() -> None:
        nonlocal may_continue
        may_continue = False
        before_storage_page()
        may_continue = True

    try:
        # The recordings helper covers the historical recordings bucket. The
        # owner-prefix sweep covers private-cloud chunks/audio/merged/playback,
        # speech-profile objects, and chat uploads that are not represented by
        # the Firestore ID inventories below.
        delete_all_user_storage_objects(uid, before_page=before_page)
    except Exception as e:
        if not may_continue:
            raise
        record_failure('required_failures', account_deletion_policy.ACCOUNT_DELETION_HOLD_BLOCK_OPERATION, e)
        if account_deletion_policy.PARK_OPERATIONAL_STORAGE_HOLD_WIPES and isinstance(e, OperationalStorageHoldBlocked):
            result['operational_hold_blocked'] = True
        else:
            logger.error(f'delete_account purge owner storage failed for {uid}: {sanitize(str(e))}')

    try:
        # Chat attachments also live in OpenAI's file store. The recursive user wipe removes the
        # rows that name them; whatever is still there is kept on the deletion record, which
        # holds back completion but nothing else. Only failing to keep that list stops the wipe.
        files_left = delete_all_chat_files(uid, keep_claim=before_page)
        before_page()  # a slow last delete can outlive the claim, and the steps below delete too
        if files_left:
            record_failure('best_effort_failures', 'chat_provider_files', RuntimeError(f'{files_left} files left'))
            logger.error(f'delete_account left {files_left} chat files at the provider for {uid}')
    except Exception as e:
        if not may_continue:
            raise
        record_failure('required_failures', 'chat_provider_files', e)
        logger.error(f'delete_account purge chat provider files failed for {uid}: {sanitize(str(e))}')

    try:
        redis_db.delete_speech_profile_duration(uid)
    except Exception as e:
        record_failure('required_failures', 'speech_profile_duration', e)
        logger.error(f'delete_account purge speech profile duration failed for {uid}: {sanitize(str(e))}')

    try:
        account_redis_keys.delete_account_keys(uid, bought_app_ids=stripe_utils.find_bought_app_ids(uid))
    except Exception as e:
        record_failure('required_failures', 'account_redis_keys', e)
        logger.error(f'delete_account purge account Redis keys failed for {uid}: {sanitize(str(e))}')

    try:
        # Firestore metadata is removed by the recursive user wipe below, but
        # referenced pixels live in GCS and would otherwise become orphaned.
        photo_storage_ids = []
        for inspected, conversation_id in enumerate(get_conversation_ids(uid)):
            account_wipe_budget.before_file('frame_inventory', inspected)
            for photo in get_conversation_photos(uid, conversation_id) or []:
                if isinstance(photo, dict) and isinstance(photo.get('storage_id'), str) and photo.get('storage_id'):
                    photo_storage_ids.append(str(photo['storage_id']))
        frame_storage_ids = frame_requests_db.list_all_frame_request_storage_ids(uid)
        orphan_storage_ids = frame_requests_db.list_all_frame_upload_orphan_storage_ids(uid)
        deletion_outbox_storage_ids = frame_requests_db.list_all_frame_deletion_outbox_storage_ids(uid)
        delete_frame_request_pixels_for_user(
            uid,
            list(
                dict.fromkeys(photo_storage_ids + frame_storage_ids + orphan_storage_ids + deletion_outbox_storage_ids)
            ),
        )
        # Metadata inventories can be incomplete after a crashed request. The
        # authoritative prefix sweep below removes both temporary and
        # conversation-lifetime frame objects and verifies absence.
        delete_all_frame_request_pixels_for_user(uid)
    except Exception as e:
        record_failure('required_failures', 'frame_request_pixels', e)
        logger.error(f'delete_account purge frame request pixels failed for {uid}: {sanitize(str(e))}')

    try:
        canonical_result = purge_canonical_derived_user_data(
            uid, db_client=database_client.get_data_plane_firestore_client()
        )
        vector_ids = canonical_result.get('vector_ids', [])
        if isinstance(vector_ids, list):
            result['vectors_deleted'] += len(cast(list[object], vector_ids))
    except Exception as e:
        record_failure('required_failures', 'canonical_derived_data', e)
        logger.error(f'delete_account purge canonical vectors failed for {uid}: {sanitize(str(e))}')

    return result


def _required_failures_from_purge_result(purge_result: object) -> list[PurgeFailure]:
    if not isinstance(purge_result, dict):
        return []
    purge_result_dict = cast(dict[str, object], purge_result)
    required_failures_value = purge_result_dict.get('required_failures', [])
    if not isinstance(required_failures_value, list):
        return []
    required_failure_items = cast(list[object], required_failures_value)
    failures: list[PurgeFailure] = []
    for failure in required_failure_items:
        if not isinstance(failure, dict):
            continue
        failure_dict = cast(dict[str, object], failure)
        failures.append(
            {'operation': str(failure_dict.get('operation', 'unknown')), 'error': str(failure_dict.get('error', ''))}
        )
    return failures


def _purge_failures(purge_result: object) -> tuple[list[PurgeFailure], list[PurgeFailure]]:
    if not isinstance(purge_result, dict):
        return [], []
    result = cast(dict[str, object], purge_result)

    def failures(key: str) -> list[PurgeFailure]:
        value = result.get(key, [])
        if not isinstance(value, list):
            return []
        bounded: list[PurgeFailure] = []
        for item in cast(list[object], value):
            if not isinstance(item, dict):
                continue
            item_dict = cast(dict[str, object], item)
            bounded.append({'operation': str(item_dict.get('operation', 'unknown')), 'error': ''})
        return bounded

    return failures('required_failures'), failures('best_effort_failures')


# Service-level PostHog distinct_id only. Never re-identify a deleted Firebase UID
# as a person profile (success path runs after Auth + Firestore wipe).
_ACCOUNT_DELETION_TELEMETRY_DISTINCT_ID = 'omi-service:account-deletion'


def _emit_deletion_telemetry(uid: str, event: str, properties: dict[str, object]) -> None:
    logger.info(
        'account_deletion_telemetry event=%s duration_seconds=%s vectors_deleted=%s recordings_deleted=%s '
        'required_failure_count=%s best_effort_failure_count=%s failed_operations=%s retry_count=%s terminal=%s '
        'blocked_class=%s',
        event,
        properties.get('duration_seconds'),
        properties.get('vectors_deleted'),
        properties.get('recordings_deleted'),
        properties.get('required_failure_count'),
        properties.get('best_effort_failure_count'),
        properties.get('failed_operations'),
        properties.get('retry_count'),
        properties.get('terminal'),
        properties.get('blocked_class'),
    )
    # Drop any accidental uid-bearing keys; person processing is disabled so
    # completion/failure cannot recreate a profile for the deleted account.
    safe_properties = {key: value for key, value in properties.items() if key not in {'uid', 'user_id', 'distinct_id'}}
    safe_properties['$process_person_profile'] = False
    emit_posthog_event(_ACCOUNT_DELETION_TELEMETRY_DISTINCT_ID, event, safe_properties)


class DeletionBillingError(RuntimeError):
    def __init__(self, subscription_id: str | None, error: Exception):
        super().__init__(str(error))
        self.subscription_id = subscription_id


_DELETION_HEARTBEAT_INTERVAL_SECONDS = 60
_HEARTBEAT_TIMEOUT = 10.0
# Leave room for an in-flight page, the gate, marker and run-lock release.
_WIPE_FINISH_RESERVE = 150.0


class _WipeAttempt:
    """Shared only by the worker and its renewal loop, never persisted."""

    def __init__(self, deadline: float | None = None, job_id: str | None = None):
        self.started = time.monotonic()
        self.deadline = deadline
        self.job_id = job_id
        self.stop = Event()
        self.step = 'waiting_for_worker'

    def stopping(self) -> bool:
        if self.deadline is not None and time.monotonic() >= self.deadline - _WIPE_FINISH_RESERVE:
            self.stop.set()
        return self.stop.is_set()

    def log(self, event: str) -> None:
        logger.info('delete_account %s step=%s elapsed_s=%.3f', event, self.step, time.monotonic() - self.started)


def _write_marker(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    # Never detach an authority transition from the worker that owns the gate.
    with rpc_deadline.rpc_deadline(time.monotonic() + _HEARTBEAT_TIMEOUT):
        return fn(*args, **kwargs)


def _check_heartbeat(fn: Callable[..., Any], *args: Any) -> Any:
    # Bound both the RPC itself and waiting for a channel or a pool slot.
    # An already running call cannot be cancelled. Only conditional renewal
    # and marker freshness may be submitted here, never a destructive step.
    deadline = time.monotonic() + _HEARTBEAT_TIMEOUT
    with rpc_deadline.rpc_deadline(deadline, allow_rollback_grace=False):
        future = wipe_heartbeat_executor.submit(copy_context().run, fn, *args)
    try:
        return future.result(timeout=max(0, deadline - time.monotonic()))
    except TimeoutError as error:
        future.cancel()
        logger.error('delete_account foreground heartbeat timed out')
        raise _ContinueWipe from error


async def _periodic_check(fn: Callable[..., Any], *args: Any) -> Any:
    with rpc_deadline.rpc_deadline(time.monotonic() + _HEARTBEAT_TIMEOUT, allow_rollback_grace=False):
        return await asyncio.wait_for(run_blocking(wipe_heartbeat_executor, fn, *args), timeout=_HEARTBEAT_TIMEOUT)


async def _renew_deletion_wipe_lease(
    uid: str, token: str, stop: asyncio.Event, lost: Event, short_erase_lease: bool, attempt: _WipeAttempt
) -> None:
    lease_args = (go_erase_db.ERASE_LEASE_SECONDS,) if short_erase_lease else ()
    marker_args = (True,) if short_erase_lease else ()
    reason = 'interrupted'
    try:
        while not stop.is_set():
            try:
                if not await _periodic_check(renew_job_run_lock, f'account-deletion:{uid}', token, *lease_args):
                    lost.set()
                    reason = 'lock_lost'
                    return
            except Exception as error:
                # Pause destructive work if we cannot confirm exclusion.
                logger.error('delete_account lease heartbeat failed: %s', type(error).__name__)
                attempt.stop.set()
            # Drain only the operation already in flight. Keep its exclusion
            # lock, but never report another minute of active work.
            if not attempt.stopping():
                try:
                    with account_wipe_budget.delivery(attempt.job_id):
                        refreshed = await _periodic_check(users_db.heartbeat_user_deletion_wipe, uid, *marker_args)
                    if refreshed is False:
                        lost.set()
                        reason = 'marker_refused'
                        return
                except Exception as error:
                    logger.error('delete_account marker heartbeat failed: %s', type(error).__name__)
                    attempt.stop.set()
            try:
                await asyncio.wait_for(stop.wait(), timeout=_DELETION_HEARTBEAT_INTERVAL_SECONDS)
            except asyncio.TimeoutError:
                pass
        reason = 'worker_finished'
    finally:
        attempt.log(f'heartbeat exit={reason}')


async def run_deletion_wipe_with_lease(
    uid: str,
    retry_count: int,
    terminal: bool,
    token: str,
    wipe_job_id: str | None = None,
    *,
    deadline: float | None = None,
    delivery_job_id: str | None = None,
    receive: Callable[[], Awaitable[Mapping[str, Any]]] | None = None,
    request_timer: asyncio.Timeout | None = None,
) -> WipeOutcome:
    """Own renewal until the cleanup thread finishes, even if HTTP is cancelled."""

    attempt = _WipeAttempt(deadline, delivery_job_id)
    cancelled = False
    outcome: WipeOutcome = False

    async def observe_disconnect() -> None:
        if receive is None:
            return
        try:
            # The handler has already consumed the entire JSON request.
            while (await receive())['type'] != 'http.disconnect':
                await asyncio.sleep(0)
        except Exception:
            attempt.log('request channel lost')
        else:
            attempt.log('request disconnected')
        attempt.stop.set()

    async def release_after_drain() -> None:
        try:
            await _periodic_check(release_job_run_lock, f'account-deletion:{uid}', token)
        except Exception as error:
            logger.warning('delete_account run-lock release deferred to TTL: %s', type(error).__name__)
            return
        # On our own timeout the router schedules a fresh delivery before
        # acknowledging the request. Only an external cancellation needs this.
        if outcome == 'continue' and delivery_job_id and not (request_timer and request_timer.expired()):
            try:
                await _periodic_check(enqueue_deletion_wipe, uid, delivery_job_id)
            except Exception as error:
                logger.warning('delete_account continuation pending reconciliation: %s', type(error).__name__)

    async def run() -> WipeOutcome:
        nonlocal outcome
        stop = asyncio.Event()
        lost = Event()
        heartbeat = start_background_task(
            _renew_deletion_wipe_lease(uid, token, stop, lost, wipe_job_id is not None, attempt),
            name='account-deletion-lease',
        )
        try:
            async with asyncio.TaskGroup() as group:
                disconnect = group.create_task(observe_disconnect())
                try:
                    outcome = await run_blocking(
                        cleanup_executor,
                        background_wipe_user_data,
                        uid,
                        retry_count,
                        terminal,
                        lost,
                        erase_claim=(wipe_job_id, token) if wipe_job_id is not None else None,
                        attempt=attempt,
                    )
                finally:
                    disconnect.cancel()
            return outcome
        finally:
            stop.set()
            await heartbeat
            if cancelled:
                await release_after_drain()

    worker = start_background_task(run(), name='account-deletion-worker')
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        # The router cannot unlock while a delete may be in flight. Stop the
        # worker at its next boundary, then compare-delete this token only.
        attempt.stop.set()

        cancelled = True
        if worker.done() and not worker.cancelled():
            await release_after_drain()
        raise


class _ProtectedWipeRequired(RuntimeError):
    """An unprotected executor encountered an armed deletion."""


def background_wipe_user_data(
    uid: str,
    retry_count: int = 0,
    terminal: bool = False,
    lease_lost: Event | None = None,
    *,
    erase_claim: tuple[str, str] | None = None,
    attempt: _WipeAttempt | None = None,
) -> WipeOutcome:
    if erase_claim is None and go_queue_erase_required():
        raise RuntimeError('Go queue erase requires an authenticated wipe task')
    progress = attempt or _WipeAttempt()
    started_at = progress.started
    current_operation = 'wipe_running_marker'
    purge_result: object = {}
    hold_blocked = False
    deletion_gate_token = f'account-deletion:{uid}'
    deletion_gate_acquired = False
    preserve_erase_gate = False
    marker_args = (True,) if erase_claim is not None else ()
    wipe_gate_scope = ExitStack()

    def check_budget() -> None:
        if lease_lost is not None and lease_lost.is_set():
            raise _ContinueWipe('account deletion run-lock lost')
        if progress.stopping():
            raise _ContinueWipe

    def log_step() -> None:
        if progress.step != current_operation:
            progress.step = current_operation
            progress.log('start')

    def heartbeat() -> None:
        log_step()
        check_budget()
        if _check_heartbeat(users_db.heartbeat_user_deletion_wipe, uid, *marker_args) is False:
            raise _ProtectedWipeRequired
        check_budget()

    def before_storage_page() -> None:
        check_budget()
        if erase_claim is not None and not _check_heartbeat(
            renew_job_run_lock, deletion_gate_token, erase_claim[1], go_erase_db.ERASE_LEASE_SECONDS
        ):
            raise RuntimeError('account deletion wipe claim lost')
        heartbeat()
        assert_destructive_gate_still_ours(uid, 'account_deletion', token=deletion_gate_token)
        assert_account_deletion_permitted(uid)

    try:
        # Acquire the same transaction gate used by the server-owned legal-hold
        # writer before any irreversible provider, Auth, storage, or Firestore
        # mutation. A hold and this acquisition therefore have one winner.
        current_operation = account_deletion_policy.LEGAL_HOLD_BLOCK_OPERATION
        log_step()
        check_budget()
        _write_marker(
            acquire_destructive_operation,
            uid,
            kind='account_deletion',
            token=deletion_gate_token,
        )
        deletion_gate_acquired = True
        # Journal erasure inside the wipe reuses this gate instead of colliding with it.
        wipe_gate_scope.enter_context(account_wipe_gate(uid, deletion_gate_token))
        wipe_gate_scope.enter_context(account_wipe_budget.file_walks(check_budget, job_id=progress.job_id))
        # Fail closed before transitioning the deletion marker, cancelling billing,
        # removing Auth, or erasing any data if the creator-app holdback lists
        # (per-account marker or global restricted store) cannot be read or validated.
        current_operation = 'plugin_holdback_read'
        log_step()
        check_budget()
        raw_preserved: Any = resolve_preserved_plugin_app_ids_for_account(
            uid,
            require_marker=True,
            log_on_error=True,
        )
        if type(raw_preserved) is not frozenset:
            log_plugin_holdback_unavailable(
                reason='holdback_unavailable',
                source='wipe',
                uid=uid,
                error_type='TypeError',
            )
            raise PluginHoldbackReadError('plugin holdback reader returned unexpected type')
        preserved_plugin_app_ids: frozenset[str] = cast(frozenset[str], raw_preserved)
        # Transition to ``running`` so the reconciler can distinguish a
        # genuinely orphaned ``pending`` marker (queued but never started)
        # from a wipe that is actively executing. Without this, a slow wipe
        # could be duplicate-claimed after the short ``pending`` stale window.
        current_operation = 'wipe_running_marker'
        log_step()
        check_budget()
        if erase_claim is None:
            _write_marker(users_db.mark_user_deletion_wipe_running, uid)
        else:
            job_id, token = erase_claim
            if not _check_heartbeat(renew_job_run_lock, deletion_gate_token, token, go_erase_db.ERASE_LEASE_SECONDS):
                raise RuntimeError('account deletion wipe claim lost')
            preserve_erase_gate = (
                _write_marker(
                    users_db.mark_user_deletion_wipe_running, uid, job_id, go_erase_db.claim_fingerprint(token)
                )
                is True
            )
        # The durable marker and queue claim are the authority for every
        # irreversible step below. In particular, do not cancel billing or
        # remove Firebase Auth from the request thread: a queue NotFound must
        # leave an account usable and recoverable.
        current_operation = 'billing_subscription'
        heartbeat()
        # A late checkout/webhook could have created a subscription after the
        # grace admission check. Re-read Stripe at the irreversible boundary,
        # even when admission recorded an earlier successful cancellation.
        play_cancel_confirmed_since = datetime.now(timezone.utc)
        _cancel_subscription_for_account_deletion(uid)
        if erase_claim is not None:
            current_operation = 'go_queue_erase'
            job_id, token = erase_claim

            def owns_erase_claim() -> datetime:
                expires = datetime.now(timezone.utc) + go_erase_db.ERASE_GRANT_DURATION
                if not _check_heartbeat(
                    renew_job_run_lock, deletion_gate_token, token, go_erase_db.ERASE_LEASE_SECONDS
                ):
                    raise RuntimeError('Go queue erase wipe claim lost')
                heartbeat()
                assert_destructive_gate_still_ours(uid, 'account_deletion', token=deletion_gate_token)
                return expires

            def set_erase_inflight(inflight: bool) -> None:
                nonlocal preserve_erase_gate
                if inflight:
                    preserve_erase_gate = True
                mark_remote_erasure(
                    uid,
                    kind='account_deletion',
                    token=deletion_gate_token,
                    inflight=inflight,
                    firestore_client=deletion_marker_db.account_deletion_firestore_client(),
                    target='go_queue_erase',
                )
                if not inflight:
                    preserve_erase_gate = False

            require_committed_erase(uid, job_id, token, owns_erase_claim, set_erase_inflight)
        current_operation = 'agent_vm'
        heartbeat()
        delete_agent_vm_for_account(uid)
        current_operation = 'messaging_channels'
        heartbeat()
        MessagingStore().delete_account(uid)
        current_operation = 'api_credentials'
        heartbeat()
        delete_account_credentials(uid)
        current_operation = 'firebase_auth'
        heartbeat()
        try:
            auth.delete_account(uid)
        except Exception as e:
            err = str(e).upper()
            if 'USER_NOT_FOUND' in err or 'NO USER RECORD' in err:
                logger.info('delete_account worker observed Firebase Auth user already absent')
            else:
                raise
        _write_marker(users_db.mark_user_deletion_auth_deleted, uid)
        # Twilio caller IDs first, while the phone_numbers subcollection still carries twilio_sid metadata.
        current_operation = 'twilio_caller_ids'
        heartbeat()
        delete_user_caller_ids(uid)
        current_operation = 'derived_data'
        heartbeat()
        purge_result = purge_derived_user_data(uid, before_storage_page=before_storage_page)
        hold_blocked = purge_result.get('operational_hold_blocked') is True
        required_failures = _required_failures_from_purge_result(purge_result)
        if required_failures:
            failed_operations = ', '.join(failure['operation'] for failure in required_failures)
            raise RuntimeError(f'required derived purge failed: {failed_operations}')
        if directory_routing.directory_configured():
            current_operation = 'cell_directory_purge'
            heartbeat()
            purge_owner_planes(uid)
        current_operation = 'lake_prefix_purge'
        heartbeat()
        purge_owner_lake_content(uid)
        # Google Play purchase records (uid + purchase token) and the account map live outside users/{uid}.
        # Only purchases whose cancel the billing step above confirmed in this run are deleted; anything
        # else raises and keeps the wipe retryable.
        current_operation = 'play_billing_records'
        heartbeat()
        play_publisher.purge_account_records(uid, play_cancel_confirmed_since)
        current_operation = 'firestore_user_data'
        heartbeat()
        wipe_result = users_db.delete_user_data(
            uid,
            preserved_plugin_app_ids=preserved_plugin_app_ids,
            check_budget=check_budget,
        )
        if wipe_result.get('status') != 'ok':
            raise RuntimeError('authoritative Firestore user-data wipe did not complete')
        # Typesense is a serving surface, so its owner purge is part of
        # completion. The filter remains executable after Firestore deletion,
        # and propagating failures leaves the durable wipe retryable.
        current_operation = 'conversation_typesense_purge'
        heartbeat()
        purge_user_conversation_index(uid)
        current_operation = 'memory_maintenance_registry'
        heartbeat()
        _delete_memory_maintenance_registry(uid)
        current_operation = 'lake_key_destroy'
        heartbeat()
        destroy_owner_lake_keys(uid)
        current_operation = 'wipe_completion'
        heartbeat()
    except _ProtectedWipeRequired:
        logger.warning('account deletion deferred because its Go queue erase is armed')
        return False
    except Exception as e:
        if isinstance(e, _ContinueWipe) and not deletion_gate_acquired:
            # Still retrying. No authority was acquired or modified.
            progress.log('continue')
            return 'continue'
        if lease_lost is not None and lease_lost.is_set():
            logger.warning('delete_account stopped after losing the run lock')
            return False
        if erase_claim is not None:
            try:
                if not _check_heartbeat(
                    renew_job_run_lock, deletion_gate_token, erase_claim[1], go_erase_db.ERASE_LEASE_SECONDS
                ):
                    logger.warning('delete_account failure ignored after losing the run lock')
                    return False
            except Exception:
                logger.error('delete_account could not confirm ownership to record wipe failure')
                return False
        gate_finished = False
        if deletion_gate_acquired and not preserve_erase_gate:
            try:
                _write_marker(
                    finish_destructive_operation,
                    uid,
                    kind='account_deletion',
                    token=deletion_gate_token,
                    outcome='failed',
                )
                gate_finished = True
            except Exception as gate_err:
                # An uncertain running gate intentionally remains fail-closed;
                # never pretend a hold can be placed while deletion outcome is
                # unknown.
                logger.error('delete_account gate finalization failed: %s', type(gate_err).__name__)
        if isinstance(e, WipeRevoked):
            progress.log('delivery revoked')
            return False
        legal_hold = type(e) is LegalHoldActive
        if legal_hold or (hold_blocked and gate_finished):
            try:
                if not _write_marker(users_db.mark_user_deletion_wipe_hold_blocked, uid, legal_hold=legal_hold):
                    return False
            except Exception as persist_err:
                logger.error(
                    f'delete_account blocked wipe status persist failed for {uid}: {sanitize(str(persist_err))}'
                )
                return False
            policy = account_deletion_policy
            operation = (
                policy.LEGAL_HOLD_BLOCK_OPERATION if legal_hold else policy.ACCOUNT_DELETION_HOLD_BLOCK_OPERATION
            )
            blocked_class = policy.LEGAL_HOLD_BLOCK_CLASS if legal_hold else policy.ACCOUNT_DELETION_HOLD_BLOCK_CLASS
            _emit_deletion_telemetry(
                uid,
                ACCOUNT_DELETION_WIPE_BLOCKED,
                {
                    'failed_operations': [operation],
                    'blocked_class': blocked_class,
                    'retry_count': max(0, retry_count),
                    'terminal': True,
                },
            )
            return policy.LEGAL_HOLD_BLOCKED_OUTCOME if legal_hold else policy.ACCOUNT_DELETION_HOLD_BLOCKED_STATUS

        if isinstance(e, _ContinueWipe):
            progress.log('continue')
            if not gate_finished:
                return False
            if not _write_marker(users_db.mark_user_deletion_wipe_continuing, uid):
                raise RuntimeError('account wipe continuation refused') from e
            return 'continue'
        else:
            logger.error('delete_account background wipe failed step=%s type=%s', current_operation, type(e).__name__)
        # Billing can restore access only while Auth is confirmed present.
        # A post-Auth failure retains the existing fenced reconciliation path.
        billing_parked = False
        if isinstance(e, DeletionBillingError):
            try:
                firebase_auth.get_user(uid)
                billing_parked = (
                    _retry_firestore_write(
                        lambda: _write_marker(
                            users_db.mark_user_deletion_billing_failed, uid, e.subscription_id, sanitize(str(e))
                        ),
                        uid=uid,
                        fail_msg='delete_account billing failure status persist failed',
                        on_failure='raise',
                    )
                    is True
                )
            except firebase_auth.UserNotFoundError:
                pass
            except Exception as persist_err:
                logger.error(f'delete_account billing status persist failed for {uid}: {sanitize(str(persist_err))}')
        if not billing_parked and not isinstance(e, PluginHoldbackMarkerMissingError):
            try:
                _write_marker(users_db.mark_user_deletion_wipe_failed, uid)
            except Exception as persist_err:
                logger.error('delete_account wipe status persist failed: %s', type(persist_err).__name__)
        required_failures, best_effort_failures = _purge_failures(purge_result)
        failed_operations = [failure['operation'] for failure in required_failures + best_effort_failures]
        # A later step's failure is named even when the derived purge already recorded best-effort failures
        # (for example play_billing_records), so no failing step is hidden behind an earlier one.
        if current_operation != 'derived_data' and current_operation not in failed_operations:
            failed_operations.append(current_operation)
        failed_operations = failed_operations or [current_operation]
        _emit_deletion_telemetry(
            uid,
            ACCOUNT_DELETION_WIPE_FAILED,
            {
                'failed_operations': failed_operations,
                'retry_count': max(0, retry_count),
                'terminal': terminal,
            },
        )
        return False
    else:
        try:
            if _write_marker(users_db.mark_user_deletion_wipe_completed, uid) is False:
                logger.warning('delete_account completion deferred for outstanding provider cleanup')
                _emit_deletion_telemetry(
                    uid,
                    ACCOUNT_DELETION_WIPE_FAILED,
                    {
                        'failed_operations': [f['operation'] for f in _purge_failures(purge_result)[1]]
                        or ['provider_cleanup'],
                        'retry_count': max(0, retry_count),
                        'terminal': terminal,
                    },
                )
                return False
        except Exception as e:
            logger.error(f'delete_account wipe status persist failed for {uid}: {sanitize(str(e))}')
            return False
        try:
            _write_marker(
                finish_destructive_operation,
                uid,
                kind='account_deletion',
                token=deletion_gate_token,
                outcome='completed',
            )
        except Exception as e:
            logger.error(f'delete_account legal-hold gate completion failed for {uid}: {sanitize(str(e))}')
            return False
        required_failures, best_effort_failures = _purge_failures(purge_result)
        purge_result_dict = purge_result
        _emit_deletion_telemetry(
            uid,
            ACCOUNT_DELETION_WIPE_COMPLETED,
            {
                'duration_seconds': round(time.monotonic() - started_at, 3),
                'vectors_deleted': purge_result_dict.get('vectors_deleted', 0),
                'recordings_deleted': purge_result_dict.get('recordings_deleted', 0),
                'required_failure_count': len(required_failures),
                'best_effort_failure_count': len(best_effort_failures),
                'failed_operations': [failure['operation'] for failure in required_failures + best_effort_failures],
            },
        )
        logger.info('delete_account background wipe complete')
        account_deletion_recheck.run_t0_check(uid)
        return True
    finally:
        wipe_gate_scope.close()


def enqueue_deletion_wipe(uid: str, wipe_job_id: str, *, after_drain: bool = False):
    """Dispatch the account-deletion wipe using the configured durable mechanism."""
    if is_account_deletion_dispatch_enabled() is True:
        if after_drain:
            enqueue_account_deletion_wipe(
                wipe_job_id,
                verification_uid=uid if speaker_evidence_verification.enabled_for(uid) is True else '',
                schedule_at=int(time.time()) + 60,
            )
        elif speaker_evidence_verification.enabled_for(uid) is True:
            enqueue_account_deletion_wipe(wipe_job_id, verification_uid=uid)
        else:
            enqueue_account_deletion_wipe(wipe_job_id)
        return
    if after_drain:
        raise RuntimeError('deferred account deletion requires durable dispatch')
    if go_queue_erase_required():
        raise RuntimeError('Go queue erase requires Cloud Tasks account deletion dispatch')
    # Inline dispatch is retained solely for deterministic local/dev/test
    # execution, and may never reach production data whatever the stage says.
    assert_inline_account_deletion_permitted()
    submit_with_context(cleanup_executor, background_wipe_user_data, uid)


def _mark_wipe_failed_after_enqueue_error(uid: str, error: Exception):
    try:
        users_db.mark_user_deletion_wipe_failed(uid)
    except Exception as persist_err:
        logger.error(
            f'delete_account enqueue failure status persist failed for {uid}: {sanitize(str(persist_err))}; '
            f'original enqueue error: {sanitize(str(error))}'
        )


def _retry_firestore_write(
    fn: Callable[[], Any],
    *,
    uid: str,
    fail_msg: str,
    on_failure: Literal['raise', 'log'],
    max_attempts: int = 3,
    retry_delay: float = 0.5,
) -> Any:
    """Retry a transient Firestore write, then raise or log on persistent failure."""
    last_err: Exception | None = None
    for attempt in range(max_attempts):
        try:
            return fn()
        except Exception as e:
            last_err = e
            if attempt < max_attempts - 1:
                time.sleep(retry_delay * (attempt + 1))
    assert last_err is not None
    msg = f'{fail_msg} after {max_attempts} attempts for {uid}: {sanitize(str(last_err))}'
    if on_failure == 'raise':
        raise Exception(msg)
    logger.critical(msg)


def _cancel_stripe_for_account_deletion(uid: str) -> None:
    try:
        sub = users_db.get_existing_user_subscription(uid)
        billable_ids = list(stripe_utils.find_billable_subscription_ids(uid))
        stored_id = getattr(sub, 'stripe_subscription_id', None) if sub else None
        if stored_id and stored_id not in billable_ids:
            billable_ids.append(stored_id)
    except Exception as error:
        raise DeletionBillingError(None, error) from error
    first_failure: tuple[str, Exception] | None = None
    for candidate_id in billable_ids:
        try:
            stripe_utils.cancel_subscription_for_account_deletion(candidate_id)
        except Exception as error:
            if first_failure is None:
                first_failure = (candidate_id, error)
    if first_failure is not None:
        raise DeletionBillingError(first_failure[0], first_failure[1]) from first_failure[1]


def _cancel_subscription_for_account_deletion(uid: str) -> None:
    _cancel_stripe_for_account_deletion(uid)
    # Google Play bills outside Stripe: stop it too, or the deleted account keeps being charged. A failure
    # propagates like a Stripe failure: admission is not marked complete (the grace reconciler re-runs it
    # every cycle) and the wipe retries it with backoff. It is never a parked billing failure.
    play_publisher.cancel_for_account_deletion(uid)


def purge_user_conversation_index(uid: str) -> None:
    """Remove Typesense's owner documents; failures keep the wipe retryable."""
    from utils.conversations.typesense_index import purge_user_conversation_index as purge

    purge(uid, raise_on_failure=True)


def _run_immediate_deletion_steps(uid: str) -> None:
    """Run admission actions, leaving protected credential deletion to the wipe."""
    failures: list[Exception] = []
    try:
        _cancel_subscription_for_account_deletion(uid)
    except Exception as error:
        failures.append(error)
    try:
        firebase_auth.revoke_refresh_tokens(uid)
    except firebase_auth.UserNotFoundError:
        logger.info('delete_account immediate revocation observed Firebase Auth user already absent')
    except Exception as error:
        failures.append(error)
    if not go_queue_erase_required():
        try:
            delete_account_credentials(uid)
        except Exception as error:
            failures.append(error)
    if failures:
        raise failures[0]


def _account_deletion_result(status: str, wipe_at: datetime | None = None) -> dict[str, Any]:
    return {
        'status': 'ok',
        'message': 'Account deletion started',
        'pending_deletion': status == 'pending_deletion',
        'wipe_at': wipe_at if status == 'pending_deletion' else None,
    }


def _summary_count(value: Any) -> int:
    try:
        return max(0, int(float(value or 0)))
    except (TypeError, ValueError, OverflowError):
        return 0


def _deletion_due_at(value: Any) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def start_account_deletion(
    uid: str,
    reason: str | None = None,
    reason_details: str | None = None,
    *,
    grace: bool = False,
    erase_now: bool = False,
) -> dict[str, Any]:
    # Admission is also fenced before creating a durable deletion intent. This
    # keeps a newly-held account from entering the destructive queue at all;
    # the worker repeats the check because holds can change while queued.
    assert_account_deletion_permitted(uid)
    # Persist the authoritative intent before billing/session revocation. Grace
    # markers are not dispatchable until the stored deadline and the immediate
    # action receipt are both present. Immediate requests keep the established
    # durable queue claim and worker as the destructive executor.
    grace_window = account_deletion_grace_window()
    use_grace = account_deletion_grace_enabled() and grace and not erase_now and grace_window.total_seconds() > 0
    wipe_due_at: datetime | None = None
    if use_grace:
        wipe_due_at = datetime.now(timezone.utc) + grace_window
        wipe_intent = _retry_firestore_write(
            lambda: deletion_grace_db.mark_user_deletion_grace_intent(uid, wipe_due_at),
            uid=uid,
            fail_msg='Failed to persist deletion-grace intent',
            on_failure='raise',
        )
    else:
        promoted_intent = _retry_firestore_write(
            lambda: deletion_grace_db.promote_grace_to_immediate(uid),
            uid=uid,
            fail_msg='Failed to promote deletion-grace intent',
            on_failure='raise',
        )
        wipe_intent = promoted_intent or _retry_firestore_write(
            lambda: users_db.mark_user_deletion_wipe_intent(uid),
            uid=uid,
            fail_msg='Failed to persist deletion-wipe intent',
            on_failure='raise',
        )
    wipe_job_id = wipe_intent.get('wipe_job_id') if isinstance(wipe_intent, dict) else None
    if not isinstance(wipe_job_id, str) or not wipe_job_id:
        raise RuntimeError('deletion-wipe intent did not persist a wipe_job_id')
    if reason or reason_details:
        try:
            users_db.set_user_deletion_feedback(uid, reason, reason_details)
        except Exception as e:
            logger.info(f'delete_account feedback store failed: {sanitize(str(e))}')
    if use_grace:
        mode = wipe_intent.get('mode') if isinstance(wipe_intent, dict) else 'legacy'
        status = wipe_intent.get('wipe_status') if isinstance(wipe_intent, dict) else 'pending_deletion'
        joined_due_at = wipe_intent.get('wipe_due_at') if isinstance(wipe_intent, dict) else wipe_due_at
        if mode == 'legacy':
            logger.info('delete_account joined an existing immediate deletion intent')
            return _account_deletion_result(str(status or 'pending'), joined_due_at)
        if mode == 'created':
            # The marker fences every capture path before any provider calls.
            # Firebase Auth remains enabled so sign-in continues to resolve to
            # this uid; all ordinary requests receive the pending-deletion
            # fence while the status and restore routes remain available.
            _run_immediate_deletion_steps(uid)
            if deletion_grace_db.mark_user_deletion_grace_actions_complete(uid, wipe_job_id) is False:
                marker = deletion_marker_db.read_account_deletion_marker(uid) or {}
                if marker.get('wipe_status') != 'cancelled':
                    raise RuntimeError('deletion grace immediate steps could not be committed')
            status = (deletion_marker_db.read_account_deletion_marker(uid) or {}).get('wipe_status') or status
            joined_due_at = (deletion_marker_db.read_account_deletion_marker(uid) or {}).get(
                'wipe_due_at'
            ) or joined_due_at
        else:
            logger.info('delete_account joined existing grace-window deletion intent')
        return _account_deletion_result(str(status or 'pending_deletion'), joined_due_at)

    dispatch_claimed = wipe_intent.get('dispatch_claimed') is True if isinstance(wipe_intent, dict) else False
    if not dispatch_claimed:
        logger.info('delete_account joined existing durable deletion intent')
        return _account_deletion_result('pending')

    # User asked for immediate erasure (or the grace kill switch is off).
    # Keep billing/session revocation ahead of task dispatch, as in the grace
    # path, while retaining the existing durable worker as the wipe owner.
    _run_immediate_deletion_steps(uid)

    try:
        enqueue_deletion_wipe(uid, wipe_job_id)
    except Exception as e:
        _mark_wipe_failed_after_enqueue_error(uid, e)
        record_fallback(
            component='other',
            from_mode='cloud_tasks',
            to_mode='durable_reconciliation',
            reason='enqueue_failed',
            outcome='degraded',
            log=logger,
        )
        # The actionable marker is committed. Queue dispatch is only an
        # acceleration path; reconciliation owns eventual completion.
        return _account_deletion_result('pending')

    logger.info('delete_account accepted durable deletion intent and queue acceleration')
    return _account_deletion_result('pending')


def account_deletion_status(uid: str) -> dict[str, Any]:
    """Owner-facing deletion state and metadata-only loss summary."""
    marker = deletion_marker_db.read_account_deletion_marker(uid) or {}
    status = marker.get('wipe_status')
    wipe_at = marker.get('wipe_due_at') if status == 'pending_deletion' else None
    held = read_held_audio_summary(uid) or {}
    backlog = processing_backlog_db.read_processing_backlog_summary(uid) or {}
    return {
        'status': status,
        'pending_deletion': status == 'pending_deletion',
        'wipe_at': wipe_at,
        'grace_period_days': account_deletion_grace_window_days() if account_deletion_grace_enabled() else 0,
        'loss_summary': {
            'held_recordings': _summary_count(held.get('count')),
            'held_audio_seconds': _summary_count(held.get('seconds')),
            'backlog_conversations': _summary_count(backlog.get('count')),
            'backlog_seconds': _summary_count(backlog.get('seconds')),
        },
    }


def restore_account_deletion(uid: str) -> dict[str, Any]:
    """Restore the existing uid while the grace marker is still restorable."""
    marker = deletion_marker_db.read_account_deletion_marker(uid) or {}
    if marker.get('wipe_status') != 'pending_deletion':
        return {'status': 'not_pending', 'restored': False}
    if marker.get('grace_actions_complete') is not True:
        _run_immediate_deletion_steps(uid)
        deletion_grace_db.mark_user_deletion_grace_actions_complete(uid, str(marker.get('wipe_job_id') or ''))
    outcome = deletion_grace_db.restore_user_deletion(uid)
    return {
        'status': outcome,
        'restored': outcome == 'restored',
        'billing_cancelled': outcome == 'restored',
    }


# Guards and exports the reconciler's per-record handling (SCA-7909). The candidates are chosen by
# ``users_db.get_pending_deletion_wipes``, which shares its budget fairly across statuses; the loop name is
# ``users_db.DELETION_RECONCILE_LOOP``, the kill-switch name for that selection.
DELETION_RECONCILE_SCAN = GuardedScan('account_deletion_reconcile', page_size=100, max_pages=1)


def _report_grace_actions_failure(uid: str, record: dict, error: Exception) -> None:
    """Every failed grace admission retry is loud: alertable log plus deletion telemetry with attempts and age.

    The wipe stays blocked (Google may still charge), but the due date is still evaluated so the marker
    shows when the deletion is overdue instead of failing silently past its deadline.
    """
    now = datetime.now(timezone.utc)
    previous = record.get('grace_actions_failed_attempts')
    attempts = (previous if isinstance(previous, int) else 0) + 1
    intent_at = _deletion_due_at(record.get('wipe_intent_at'))
    age_seconds = int((now - intent_at).total_seconds()) if intent_at else None
    due_at = _deletion_due_at(record.get('wipe_due_at'))
    overdue = due_at is not None and due_at <= now
    log = logger.critical if overdue else logger.error
    log(
        'delete_account grace immediate-action retry failed for %s: attempts=%s age_seconds=%s overdue=%s error=%s',
        uid,
        attempts,
        age_seconds,
        overdue,
        sanitize(str(error)),
    )
    _emit_deletion_telemetry(
        uid,
        ACCOUNT_DELETION_WIPE_FAILED,
        {
            'failed_operations': ['grace_immediate_actions'],
            'retry_count': attempts,
            'age_seconds': age_seconds,
            'overdue': overdue,
            'terminal': False,
        },
    )
    try:
        deletion_grace_db.record_grace_actions_failure(uid, attempts, overdue)
    except Exception as persist_error:
        logger.error('delete_account grace failure persist failed for %s: %s', uid, sanitize(str(persist_error)))


def _reconcile_deletion_record(record: dict, tally: Tally) -> bool:
    """Run one reconciler candidate; True when it moved (wipe re-enqueued, or grace actions completed)."""
    uid = record.get('uid')
    if uid is not None and not isinstance(uid, str):
        tally['skipped'] += 1
        return False
    if not uid:
        tally['skipped'] += 1
        return False
    if record.get('wipe_status') == 'pending_deletion':
        if record.get('grace_actions_complete') is not True:
            job_id = record.get('wipe_job_id')
            if not isinstance(job_id, str) or not job_id:
                tally['skipped'] += 1
                return False
            try:
                _run_immediate_deletion_steps(uid)
                actions_completed = deletion_grace_db.mark_user_deletion_grace_actions_complete(uid, job_id)
            except Exception as error:
                _report_grace_actions_failure(uid, record, error)
                tally['skipped'] += 1
                return False
            if actions_completed is not True:
                tally['skipped'] += 1
                return False
        due_at = _deletion_due_at(record.get('wipe_due_at'))
        if due_at is None or due_at > datetime.now(timezone.utc):
            tally['skipped'] += 1
            # Completing the immediate actions moved the marker out of the actions lane.
            return record.get('grace_actions_complete') is not True
    # ``deleting_auth`` is a legacy durable intent from the former
    # two-transaction admission path. The worker now owns Firebase Auth
    # deletion, so a stale legacy intent is safe to claim even when the
    # Auth user still exists.
    if record.get('wipe_status') == 'deleting_auth':
        logger.info(f'delete_account reconciliation recovering legacy deleting_auth intent for {uid}')
    # Atomically claim the wipe to prevent concurrent re-enqueueing by
    # multiple workers. If the claim fails, another worker owns it.
    try:
        claimed_uid = users_db.claim_deletion_wipe(uid)
    except Exception as e:
        logger.error(f'delete_account reconciliation claim failed for {uid}: {sanitize(str(e))}')
        tally['skipped'] += 1
        return False
    if claimed_uid is None:
        tally['skipped'] += 1
        return False
    if record.get('wipe_status') == 'running':
        _emit_deletion_telemetry(
            uid,
            ACCOUNT_DELETION_WIPE_FAILED,
            {'failed_operations': ['stale_running_wipe'], 'retry_count': 0, 'terminal': False},
        )
    wipe_job_id = record.get('wipe_job_id')
    if not isinstance(wipe_job_id, str) or not wipe_job_id:
        try:
            wipe_job_id = users_db.ensure_deletion_wipe_job_id(uid)
        except Exception as e:
            logger.error(f'delete_account reconciliation job-id recovery failed for {uid}: {sanitize(str(e))}')
            _mark_wipe_failed_after_enqueue_error(uid, e)
            tally['skipped'] += 1
            return False
    if not isinstance(wipe_job_id, str) or not wipe_job_id:
        error = RuntimeError('deletion-wipe job id missing after recovery')
        logger.error(f'delete_account reconciliation cannot dispatch {uid}: {error}')
        _mark_wipe_failed_after_enqueue_error(uid, error)
        tally['skipped'] += 1
        return False
    try:
        # Reconciliation re-dispatches; it never executes. Calling the
        # mode-aware helper here made any inline process - a local run
        # against prod data - the wipe executor for every account it could
        # claim, which is how wipes ran outside the OIDC handler entirely.
        enqueue_account_deletion_wipe(wipe_job_id)
    except Exception as e:
        logger.error(f'delete_account reconciliation enqueue failed for {uid}: {sanitize(str(e))}')
        _mark_wipe_failed_after_enqueue_error(uid, e)
        tally['skipped'] += 1
        return False
    tally['requeued'] += 1
    logger.info(f'delete_account reconciliation re-enqueued wipe for {uid}')
    return True


def reconcile_pending_deletion_wipes(limit: int = 100) -> dict[str, int]:
    """Retry incomplete grace admission actions and re-enqueue due wipes.

    Called by a periodic worker (cron, Cloud Scheduler, or startup hook) to drain
    incomplete grace actions, retryable wipes, released legal holds, and blocked owner-storage wipes
    with a new approval or an explicit operator retry.

    Also recovers stale legacy ``'deleting_auth'`` records. The worker owns
    Firebase Auth deletion, so the durable intent itself is sufficient recovery
    authority; new admissions atomically create ``pending`` instead.

    Each wipe is atomically claimed via a Firestore transaction before
    re-enqueueing, so concurrent workers or overlapping scheduler runs cannot
    double-enqueue the same wipe.

    Returns a summary dict with counts of re-enqueued and skipped wipes (a record whose handling raised is
    skipped and also counted in ``row_errors``). Each pass exports the ``account_deletion_reconcile`` scan
    metrics and one ``event=scan_loop_pass`` line.
    """
    try:
        try:
            pending = users_db.get_pending_deletion_wipes(limit=limit)
        except Exception as e:
            logger.error(f'delete_account reconciliation query failed: {sanitize(str(e))}')
            return {'requeued': 0, 'skipped': 0, 'error': 1}

        tally: Tally = Tally()
        # One record that raises is counted and logged by type; the pass goes on (SCA-7909).
        scan = DELETION_RECONCILE_SCAN.run_rows(
            pending, lambda record: _reconcile_deletion_record(record, tally), extra=tally
        )
        requeued = tally['requeued']
        skipped = tally['skipped'] + scan.error
        if requeued:
            logger.info(f'delete_account reconciliation: re-enqueued {requeued}, skipped {skipped}')
        summary = {'requeued': requeued, 'skipped': skipped}
        if scan.error:
            summary['row_errors'] = scan.error
        return summary
    finally:
        account_deletion_recheck.run_monitoring_pass()
