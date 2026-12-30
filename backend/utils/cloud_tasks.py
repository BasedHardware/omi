"""Cloud Tasks dispatch + OIDC verification for the v2 sync pipeline.

The /v2/sync-local-files fast path enqueues one named task per sync job;
Cloud Tasks POSTs it back to /v2/sync-jobs/run on the backend-sync service
with an OIDC token minted for SYNC_TASKS_INVOKER_SA.

All functions fail closed when the SYNC_TASKS_* env vars are unset: enqueue
raises and verification returns 403 — the handler ships in the shared image
to services that must never accept task traffic. A caller that has already
staged audio must not start an inline worker after an enqueue exception: a
lost create-task acknowledgement can mean the deterministic named task exists.
Quarantine recovery is separately fenced by RecoveryStore.start: its task and
inline fallback adopt the same paid token and cannot both invoke the provider.
"""

import json
import logging
import hashlib
import os
import re
import time
import uuid
from typing import Any, Dict, Iterable, NamedTuple, Optional
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from google.api_core.exceptions import AlreadyExists, FailedPrecondition, NotFound
from google.auth.transport import requests as google_auth_requests
from google.cloud import tasks_v2
from google.oauth2 import id_token
from google.protobuf import duration_pb2
from google.protobuf import timestamp_pb2

from config.backend_sync_workers import is_staging_sync_service
from database import speaker_evidence_verification as verification
from utils.log_sanitizer import sanitize

logger = logging.getLogger(__name__)

# Must match the queue's dispatchDeadline and the handler's request timeout
# (HTTP_SYNC_JOBS_RUN_TIMEOUT); see the run-lock TTL invariant in sync_jobs.py.
DISPATCH_DEADLINE_SECONDS = 1500

# Shared by the production admission boundary and the hermetic recorder. A
# recorder-local allowlist previously rejected new durable fields only after
# admission had already returned 202.
SYNC_JOB_TASK_PAYLOAD_KEYS = frozenset(
    {
        'schema_version',
        'job_id',
        'uid',
        'raw_blob_paths',
        'source',
        'should_lock',
        'conversation_id',
        'recording_session_id',
        'audio_start_seconds',
        'audio_end_seconds',
        'geolocation',
        'client_device_id',
        'client_platform',
        'enqueued_at',
        'lane',
        'capture_time_trust',
        'recording_age_seconds',
        'content_id',
        'ledger_fence_mode',
    }
)
SYNC_JOB_SEQUENCED_TASK_PAYLOAD_KEYS = SYNC_JOB_TASK_PAYLOAD_KEYS | {'sequencer_epoch'}
# Present only when the upload carried parsed S1 capture-evidence claims
# (routers/sync.py). An exact-set check without this key raised ValueError at
# enqueue for every claims-bearing upload and wedged that uid's sequencer.
# ``budget_deferrals`` rides only on handler-budget replacement tasks: the count
# of whole-budget attempts the job has already spent (routers/sync.py).
# ``redrive_mode`` rides only on operator-built redrive payloads and must survive
# budget replacements and sequencer re-dispatch (utils/sync/minimal_redrive.py).
SYNC_JOB_OPTIONAL_TASK_PAYLOAD_KEYS = frozenset(
    {
        'capture_evidence_claims',
        'capture_received_at',
        'budget_deferrals',
        'redrive_mode',
        'raw_capture_paths',
        'worker_eligible',
    }
)


def sync_job_payload_keys_valid(keys: Iterable[str], *, allow_sequenced: bool = True) -> bool:
    """True when keys are a durable sync job schema plus only optional keys."""
    core = frozenset(keys) - SYNC_JOB_OPTIONAL_TASK_PAYLOAD_KEYS
    if core == SYNC_JOB_TASK_PAYLOAD_KEYS:
        return True
    return allow_sequenced and core == SYNC_JOB_SEQUENCED_TASK_PAYLOAD_KEYS


_tasks_client: Optional[tasks_v2.CloudTasksClient] = None
_google_auth_request: Optional[google_auth_requests.Request] = None


class AccountDeletionTaskAuthentication(NamedTuple):
    """Verified Cloud Tasks identity plus its narrowly scoped audience lane."""

    retry_count: int


def _get_tasks_client() -> tasks_v2.CloudTasksClient:
    global _tasks_client
    if _tasks_client is None:
        _tasks_client = tasks_v2.CloudTasksClient()
    return _tasks_client


def _get_auth_request() -> google_auth_requests.Request:
    global _google_auth_request
    if _google_auth_request is None:
        _google_auth_request = google_auth_requests.Request()
    return _google_auth_request


def _handler_url() -> str:
    return os.getenv('SYNC_TASKS_HANDLER_URL', '')


def _oidc_audience() -> str:
    return os.getenv('SYNC_TASKS_OIDC_AUDIENCE') or _handler_url()


def _audio_merge_handler_url() -> str:
    return os.getenv('AUDIO_MERGE_HANDLER_URL', '')


def _audio_merge_oidc_audience() -> str:
    handler = _audio_merge_handler_url()
    if is_staging_sync_service():
        audience = os.getenv('SYNC_TASKS_OIDC_AUDIENCE', '')
        host = urlsplit(audience).hostname or ''
        if (
            audience == f'https://{host}'
            and re.fullmatch(r'backend-sync-staging-[a-z0-9-]+\.a\.run\.app', host)
            and handler in {f'https://probe-w{arm}---{host}/v2/audio-merge-jobs/run' for arm in (1, 2)}
        ):
            # Cloud Run authenticates a tag request against its base service URL.
            return audience
    return handler


def _account_deletion_oidc_audience() -> str:
    return os.getenv('ACCOUNT_DELETION_TASKS_OIDC_AUDIENCE') or os.getenv('ACCOUNT_DELETION_HANDLER_URL', '')


def _invoker_sa() -> str:
    return os.getenv('SYNC_TASKS_INVOKER_SA', '')


def get_sync_tasks_max_attempts() -> int:
    # Must mirror the queue's maxAttempts (documented invariant).
    return int(os.getenv('SYNC_TASKS_MAX_ATTEMPTS', '5'))


def is_cloud_tasks_dispatch_enabled() -> bool:
    return os.getenv('SYNC_DISPATCH_MODE', 'inline') == 'cloud_tasks'


def is_sync_backfill_routing_enabled() -> bool:
    return os.getenv('SYNC_BACKFILL_ROUTING_ENABLED', 'false').lower() == 'true'


def is_audio_merge_dispatch_enabled() -> bool:
    return os.getenv('AUDIO_MERGE_DISPATCH_MODE', 'inline') == 'cloud_tasks'


# The production customer data plane, per INV-DATA-1
# (product/invariants/data-plane-continuity.md).
PRODUCTION_DATA_PROJECTS = frozenset({'based-hardware'})


def is_account_deletion_dispatch_enabled() -> bool:
    return os.getenv('ACCOUNT_DELETION_DISPATCH_MODE', 'inline') == 'cloud_tasks'


def assert_inline_account_deletion_permitted() -> None:
    """Refuse to execute a wipe in-process against production data.

    ``OMI_ENV_STAGE`` is unset on a developer machine, so the production guard
    below returns early there while ``.env`` still points at the production
    project. That combination made a local backend run a wipe executor for real
    accounts. The project a process is pointed at is the honest test, and it is
    one no local run can forget to set.
    """
    project = (os.getenv('GOOGLE_CLOUD_PROJECT') or os.getenv('SYNC_TASKS_PROJECT') or '').strip()
    if project and project in PRODUCTION_DATA_PROJECTS:
        raise RuntimeError(
            f'refusing inline account-deletion execution against production project {project!r}; '
            'set ACCOUNT_DELETION_DISPATCH_MODE=cloud_tasks so the OIDC handler owns the wipe'
        )


def validate_account_deletion_dispatch_configuration() -> None:
    """Reject a production process that could execute deletion wipes inline.

    Account deletion is intentionally different from sync's staged rollout: an
    accepted deletion request must have one durable, OIDC-protected execution
    owner. Keeping this check at process startup prevents a missing deploy
    binding from silently falling back to the in-process dispatcher.
    """
    if os.getenv('OMI_ENV_STAGE', '').strip().lower() != 'prod':
        return

    if not is_account_deletion_dispatch_enabled():
        raise RuntimeError('production requires ACCOUNT_DELETION_DISPATCH_MODE=cloud_tasks')

    required_env = (
        'SYNC_TASKS_PROJECT',
        'SYNC_TASKS_LOCATION',
        'SYNC_TASKS_INVOKER_SA',
        'SYNC_TASKS_HANDLER_URL',
        'ACCOUNT_DELETION_TASKS_QUEUE',
        'ACCOUNT_DELETION_HANDLER_URL',
    )
    missing = [name for name in required_env if not os.getenv(name, '').strip()]
    if missing:
        raise RuntimeError(f'production account-deletion Cloud Tasks config is incomplete: {", ".join(missing)}')

    assert_account_deletion_queue_exists()


def assert_account_deletion_queue_exists(client: Any = None) -> None:
    """Prove the configured queue resolves, not merely that its name is set.

    Reading env vars said "configured" for a month while the queue did not
    exist, so every dispatch 404'd behind an accepted deletion request. Only a
    definitive NotFound fails startup; an unreachable Cloud Tasks API is an
    unanswered question, not a proven absence.
    """
    project = os.getenv('SYNC_TASKS_PROJECT', '').strip()
    location = os.getenv('SYNC_TASKS_LOCATION', '').strip()
    queue = os.getenv('ACCOUNT_DELETION_TASKS_QUEUE', '').strip()
    if not all([project, location, queue]):
        return
    resolved = client or _get_tasks_client()
    try:
        resolved.get_queue(name=resolved.queue_path(project, location, queue))
    except NotFound as exc:
        raise RuntimeError(
            f'account-deletion Cloud Tasks queue {queue!r} does not exist in {project}/{location}; '
            'an accepted deletion request would have no executor'
        ) from exc
    except Exception as exc:  # noqa: BLE001 - availability is not absence
        logger.warning('account-deletion queue existence probe inconclusive: %s', sanitize(str(exc)))


CONVERSATION_BATCH_PURGE_PATH = '/v1/conversations/deletion-batch-purges/run'


def _conversation_batch_purge_handler_url() -> str:
    """Same backend-sync host as the account-deletion handler, different path."""
    deletion_url = os.getenv('ACCOUNT_DELETION_HANDLER_URL', '').strip()
    if not deletion_url:
        return ''
    parts = urlsplit(deletion_url)
    if not parts.scheme or not parts.netloc:
        return ''
    return f'{parts.scheme}://{parts.netloc}{CONVERSATION_BATCH_PURGE_PATH}'


def conversation_erasure_queues() -> tuple[str, ...]:
    """Queues that may hold a batch-purge or erasure task, dispatch target first.

    These units run on their own queue (``CONVERSATION_ERASURE_TASKS_QUEUE``) so a
    cleanup burst cannot queue in front of account wipes. Unset, they stay on
    ``ACCOUNT_DELETION_TASKS_QUEUE``, where revisions predating the split also
    sent them; those tasks run there, so that queue is always the second place to look.
    """
    dedicated = os.getenv('CONVERSATION_ERASURE_TASKS_QUEUE', '').strip()
    shared = os.getenv('ACCOUNT_DELETION_TASKS_QUEUE', '').strip()
    return tuple(dict.fromkeys(queue for queue in (dedicated, shared) if queue))


def is_conversation_batch_purge_dispatch_configured() -> bool:
    """Conversation batch purges use the account-deletion handler host and invoker identity."""
    return bool(
        is_account_deletion_dispatch_enabled()
        and conversation_erasure_queues()
        and _conversation_batch_purge_handler_url()
        and _invoker_sa()
    )


def conversation_batch_purge_task_id(job_id: str, generation: int) -> str:
    # One name per dispatch generation: a completed, deleted or still-reserved
    # name (Cloud Tasks keeps them for up to 24 h) never swallows a redrive.
    return f'conversation-batch-purge-{job_id}-g{int(generation)}'


def conversation_erasure_task_id(job_id: str, generation: int) -> str:
    return f'conversation-erasure-{job_id}-g{int(generation)}'


def _conversation_batch_purge_task_name(
    job_id: str, generation: int, erasure: bool, session_audio: bool, partial_erasure: bool
) -> str:
    if partial_erasure:
        return f'conversation-partial-erasure-{job_id}-g{int(generation)}'
    if session_audio:
        return f'session-audio-purge-{job_id}-g{int(generation)}'
    return (conversation_erasure_task_id if erasure else conversation_batch_purge_task_id)(job_id, generation)


def enqueue_conversation_batch_purge(
    job_id: str,
    generation: int,
    *,
    erasure: bool = False,
    session_audio: bool = False,
    partial_erasure: bool = False,
    queue: Optional[str] = None,
) -> None:
    """Dispatch one generation of a durable purge (or accepted-delete erasure) obligation to backend-sync.

    The payload stays opaque. An erasure carries ``kind``; a consumer that predates
    it looks the id up among purge obligations, answers ``missing``, and the
    erasure is redriven. A consumer that predates ``session_audio`` or ``partial_erasure`` drops the unknown kind
    without touching anything, and it is redriven too. ``queue`` defaults to the first of ``conversation_erasure_queues``.
    """
    payload: dict = {'job_id': job_id, 'generation': int(generation)}
    if erasure:
        payload['kind'] = 'erasure'
    if session_audio:
        payload['kind'] = 'session_audio'
    if partial_erasure:
        payload['kind'] = 'partial_erasure'
    enqueue_named_task(
        queue or next(iter(conversation_erasure_queues()), ''),
        _conversation_batch_purge_handler_url(),
        _conversation_batch_purge_task_name(job_id, generation, erasure, session_audio, partial_erasure),
        payload,
        audience=_conversation_batch_purge_handler_url(),
        invoker_sa=_invoker_sa(),
    )


def conversation_batch_purge_task_pending(
    job_id: str,
    generation: int,
    *,
    erasure: bool = False,
    session_audio: bool = False,
    partial_erasure: bool = False,
) -> bool:
    """Whether this generation's task is still in a queue (waiting, delivering, or between retries).

    Only an authoritative NotFound in every queue that may hold it proves it gone;
    any other probe failure raises.
    """
    name = _conversation_batch_purge_task_name(job_id, generation, erasure, session_audio, partial_erasure)
    return any(named_task_exists(queue, name) for queue in conversation_erasure_queues())


def conversation_batch_purge_consumer_ready() -> Optional[bool]:
    """Probe the live handler URL without credentials: does the serving consumer have the route?

    The new handler rejects the unauthenticated probe with its own 403
    ("Missing bearer token"); a revision without the route answers 404/405.
    None means the probe itself failed (network), which proves nothing.
    """
    url = _conversation_batch_purge_handler_url()
    if not url:
        return False
    try:
        response = _get_auth_request()(
            url, method='POST', body=b'{}', headers={'Content-Type': 'application/json'}, timeout=5
        )
    except Exception as exc:  # noqa: BLE001 - an unreachable probe is an unanswered question
        logger.warning('conversation batch purge consumer probe failed: %s', type(exc).__name__)
        return None
    if response.status in (404, 405):
        return False
    try:
        detail = json.loads(response.data or b'{}').get('detail')
    except Exception:  # noqa: BLE001
        detail = None
    return response.status == 403 and detail == 'Missing bearer token'


def is_listen_finalization_dispatch_enabled() -> bool:
    """Whether platform-key listen finalization uses its durable worker."""
    return os.getenv('LISTEN_FINALIZATION_DISPATCH_MODE', 'inline') == 'cloud_tasks'


def _listen_finalization_tasks_binding() -> tuple[str, str, str, str, str]:
    return (
        os.getenv('SYNC_TASKS_PROJECT', ''),
        os.getenv('SYNC_TASKS_LOCATION', ''),
        os.getenv('LISTEN_FINALIZATION_TASKS_QUEUE', ''),
        _listen_finalization_handler_url(),
        _listen_finalization_invoker_sa(),
    )


def is_listen_finalization_dispatch_configured() -> bool:
    """Retain the existing live-admission mode and nonempty-binding contract."""
    return is_listen_finalization_dispatch_enabled() and all(_listen_finalization_tasks_binding())


def is_listen_finalization_tasks_configured() -> bool:
    """Validate the replay worker binding without changing live admission.

    This is syntax validation, not a queue-existence or IAM probe. Validate the
    raw values used by enqueue, rather than accepting whitespace after strip().
    """
    project, location, queue, url, invoker = _listen_finalization_tasks_binding()
    if not (
        re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.:-]*', project)
        and re.fullmatch(r'[a-z]+(?:-[a-z]+)+[0-9]+', location)
        and re.fullmatch(r'[A-Za-z0-9-]{1,100}', queue)
        and re.fullmatch(
            r'[a-z0-9](?:[a-z0-9-]*[a-z0-9])?@(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.iam|developer)\.gserviceaccount\.com',
            invoker,
        )
    ):
        return False
    if not url or len(url) > 2083 or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in url):
        return False
    try:
        parsed = urlsplit(url)
        return bool(
            parsed.scheme in ('http', 'https')
            and parsed.hostname
            and len(parsed.hostname) <= 253
            and all(
                re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', label)
                for label in parsed.hostname.split('.')
            )
            and parsed.username is None
            and parsed.password is None
            and '#' not in url
            and (parsed.port is None or 0 < parsed.port <= 65535)
        )
    except ValueError:
        return False


def get_account_deletion_tasks_max_attempts() -> int:
    return int(os.getenv('ACCOUNT_DELETION_TASKS_MAX_ATTEMPTS', get_sync_tasks_max_attempts()))


def get_listen_finalization_tasks_max_attempts() -> int:
    """Must mirror the dedicated finalization queue's maxAttempts setting."""
    return int(os.getenv('LISTEN_FINALIZATION_TASKS_MAX_ATTEMPTS', get_sync_tasks_max_attempts()))


class TaskBindingError(RuntimeError):
    """An incomplete or invalid binding prevented a Cloud Tasks request."""


def _require_queue_name(queue: str) -> None:
    if '/' in queue:
        raise TaskBindingError('Cloud Tasks requires a bare queue name')


def enqueue_named_task(
    queue: str,
    url: str,
    task_id: str,
    payload: Dict[str, Any],
    *,
    audience: Optional[str] = None,
    invoker_sa: Optional[str] = None,
    schedule_at: Optional[int] = None,
    timeout: Optional[float] = None,
    dispatch_deadline_seconds: int = DISPATCH_DEADLINE_SECONDS,
) -> bool:
    """Enqueue one named HTTP task. Duplicate names are treated as success —
    Cloud Tasks deduplicates named tasks. Any other failure raises.

    ``timeout`` bounds the create call with no client retry; unset keeps the library default.
    Returns False when the name was refused as a duplicate, True when this call created the task."""
    project = os.getenv('SYNC_TASKS_PROJECT', '')
    location = os.getenv('SYNC_TASKS_LOCATION', '')
    selected_invoker_sa = invoker_sa or _invoker_sa()
    if not all([project, location, queue, url, selected_invoker_sa]):
        raise TaskBindingError('Cloud Tasks dispatch enabled but task env vars are incomplete')
    _require_queue_name(queue)

    client = _get_tasks_client()
    parent = client.queue_path(project, location, queue)
    task = tasks_v2.Task(
        name=client.task_path(project, location, queue, task_id),
        http_request=tasks_v2.HttpRequest(
            http_method=tasks_v2.HttpMethod.POST,
            url=url,
            headers={'Content-Type': 'application/json'},
            body=json.dumps(payload).encode(),
            oidc_token=tasks_v2.OidcToken(
                service_account_email=selected_invoker_sa,
                audience=audience or _oidc_audience(),
            ),
        ),
        dispatch_deadline=duration_pb2.Duration(seconds=dispatch_deadline_seconds),
        schedule_time=timestamp_pb2.Timestamp(seconds=schedule_at) if schedule_at is not None else None,
    )
    try:
        bounded = {'timeout': timeout, 'retry': None} if timeout is not None else {}
        client.create_task(parent=parent, task=task, **bounded)  # type: ignore[reportUnknownMemberType]  # google.cloud.tasks_v2 partially untyped
    except AlreadyExists:
        logger.info('task %s already enqueued, skipping duplicate', task_id)
        return False
    return True


def named_task_exists(queue: str, task_id: str) -> bool:
    """Probe scheduling custody only; never request a task's FULL payload view.

    Only an authoritative NotFound permits replacing an exhausted wake. A
    permission/transport error must preserve the old name and durable debt.
    """
    project, location = os.getenv('SYNC_TASKS_PROJECT', ''), os.getenv('SYNC_TASKS_LOCATION', '')
    if not all((project, location, queue, task_id)):
        raise RuntimeError('Cloud Tasks watchdog binding is incomplete')
    _require_queue_name(queue)
    client = _get_tasks_client()
    try:
        client.get_task(
            request=tasks_v2.GetTaskRequest(
                name=client.task_path(project, location, queue, task_id),
                response_view=tasks_v2.Task.View.BASIC,
            ),
            retry=None,
            timeout=3,
        )
        return True
    except NotFound:
        return False


def run_named_task_now(queue: str, task_id: str) -> bool:
    """Dispatch a scheduled named task now instead of at its schedule time.

    False when the task is gone (it already ran) or is not in a state to be forced; True when
    Cloud Tasks accepted the dispatch. Any other failure raises."""
    project, location = os.getenv('SYNC_TASKS_PROJECT', ''), os.getenv('SYNC_TASKS_LOCATION', '')
    if not all((project, location, queue, task_id)):
        raise RuntimeError('Cloud Tasks binding is incomplete')
    client = _get_tasks_client()
    try:
        client.run_task(
            request=tasks_v2.RunTaskRequest(name=client.task_path(project, location, queue, task_id)),
            retry=None,
            timeout=3,
        )
    except (NotFound, FailedPrecondition):
        return False
    return True


def enqueue_sync_job(payload: Dict[str, Any], *, dispatch_attempt: int = 0, schedule_at: Optional[int] = None) -> None:
    """Enqueue one named HTTP task for a sync job.

    Sequenced redrives use a persisted dispatch attempt in the task name while
    retaining the execution epoch in the payload. Re-enqueueing that attempt is
    idempotent; a later attempt can bypass a deleted task's name tombstone.

    Duplicate names are success. Callers retry the same name a bounded number
    of times, then retain staged retry material if acknowledgement remains
    uncertain; they never fall back inline after submitting this task.

    Queue selection stays on the main queue unless SYNC_BACKFILL_ROUTING_ENABLED
    is true, the payload lane is backfill, and both SYNC_BACKFILL_TASKS_QUEUE
    and SYNC_BACKFILL_TASKS_HANDLER_URL are set. Missing backfill env falls
    back to the main queue so a job is never dropped.

    The two-lane split was collapsed in #10400 after a customer incident: every
    offline upload classifies as backfill (no server capture proof), and the
    backfill worker then admitted only a few jobs at once, so Cloud Tasks
    retried the surplus with exponential backoff until recordings sat
    unprocessed for many hours. Restoring the split is gated default-off
    because the backfill worker is now maxScale 30 / concurrency 1
    (request-based) rather than the ~4-dispatch lane that caused the incident.
    The lane label is always carried on the payload for metering and reporting.
    """
    if not sync_job_payload_keys_valid(payload):
        raise ValueError('sync job payload does not match the durable worker schema')
    sequencer_epoch = payload.get('sequencer_epoch')
    if sequencer_epoch is not None and (not isinstance(sequencer_epoch, int) or sequencer_epoch <= 0):
        raise ValueError('sync job sequencer epoch must be a positive integer')
    task_id = f"{payload['job_id']}-s{sequencer_epoch}" if sequencer_epoch is not None else str(payload['job_id'])
    if dispatch_attempt:
        if sequencer_epoch is None or dispatch_attempt < 0:
            raise ValueError('sync job dispatch attempt requires a sequencer epoch and a positive value')
        task_id += f'-d{dispatch_attempt}'
    _enqueue_sync_job_routed(payload, task_id, schedule_at)


def _enqueue_sync_job_routed(payload: Dict[str, Any], task_id: str, schedule_at: Optional[int]) -> None:
    """Create one named sync-job task, preferring the gated backfill queue."""
    schedule_options: Dict[str, Any] = {'schedule_at': schedule_at} if schedule_at is not None else {}
    if payload.get('lane') == 'backfill' and is_sync_backfill_routing_enabled():
        queue = os.getenv('SYNC_BACKFILL_TASKS_QUEUE', '').strip()
        handler_url = os.getenv('SYNC_BACKFILL_TASKS_HANDLER_URL', '').strip()
        if queue and handler_url:
            enqueue_named_task(
                queue,
                handler_url,
                task_id,
                payload,
                audience=os.getenv('SYNC_BACKFILL_TASKS_OIDC_AUDIENCE') or handler_url,
                **schedule_options,
            )
            return
    enqueue_named_task(os.getenv('SYNC_TASKS_QUEUE', ''), _handler_url(), task_id, payload, **schedule_options)


def enqueue_audio_merge_job(payload: Dict[str, Any]) -> None:
    """Enqueue one named merge task per (conversation, audio_file).

    Task name am-{conversation_id}-{audio_file_id} dedupes concurrent enqueues
    from /urls polling; the handler's artifact-exists check covers the rest.

    The normal OIDC audience is the merge handler URL. Isolated staging tags use the base service URL.
    backend-sync-backfill clones backend-sync's env and overlays
    SYNC_TASKS_HANDLER_URL / SYNC_TASKS_OIDC_AUDIENCE onto the backfill
    worker; AUDIO_MERGE_HANDLER_URL still names backend-sync. Minting the
    sync-jobs audience for a merge task makes backend-sync reject it 403.

    schema_version 2 = conversation-level artifact build: the name embeds the
    audio_files fingerprint so a rebuild after late chunks gets a fresh name
    and isn't swallowed by the named-task tombstone. 'amc-' cannot collide with
    per-part names (audio_file ids are UUIDv4).
    """
    handler_url = _audio_merge_handler_url()
    enqueue_named_task(
        os.getenv('AUDIO_MERGE_TASKS_QUEUE', ''),
        handler_url,
        _audio_merge_task_id(payload),
        payload,
        audience=_audio_merge_oidc_audience(),
    )


def _audio_merge_task_id(payload: Dict[str, Any]) -> str:
    # Demand tasks use a separate hourly name so a drained eager task or a
    # deleted/expired artifact cannot tombstone a first play. Run locks still
    # coalesce requests straddling the hour boundary.
    suffix = f"-d{int(payload['requested_at'] // 3600)}" if payload.get('on_demand') else ''
    if not payload.get('on_demand') and payload.get('playback_epoch'):
        suffix = f"-r{payload['playback_epoch']}"
    if payload.get('recovery_epoch'):
        # The failed marker generation is stable across polls and hour changes.
        # One failed retry rewrites the marker and starts a fresh cooldown.
        suffix = f"-r{payload['recovery_epoch']}"
    if payload.get('schema_version') == 2:
        return f"amc-{payload['conversation_id']}-{payload['fingerprint']}{suffix}"
    return f"am-{payload['conversation_id']}-{payload['audio_file_id']}{suffix}"


def enqueue_audio_merge_job_deferred(payload: Dict[str, Any], delay_seconds: int) -> None:
    """Schedule a named replacement, deduping replays of the same deferral.

    Include both counters so interleaving fence and readiness deferrals
    cannot reuse a predecessor's name.
    """
    task_id = _audio_merge_task_id(payload)
    if payload.get('destructive_deferrals'):
        task_id += f"-dd{payload['destructive_deferrals']}"
    if payload.get('piece_readiness_deferrals'):
        task_id += f"-pr{payload['piece_readiness_deferrals']}"
    handler_url = _audio_merge_handler_url()
    enqueue_named_task(
        os.getenv('AUDIO_MERGE_TASKS_QUEUE', ''),
        handler_url,
        task_id,
        payload,
        audience=_audio_merge_oidc_audience(),
        schedule_at=int(time.time()) + delay_seconds,
    )


def account_deletion_queue_path() -> str:
    project = os.getenv('SYNC_TASKS_PROJECT', '')
    location = os.getenv('SYNC_TASKS_LOCATION', '')
    queue = os.getenv('ACCOUNT_DELETION_TASKS_QUEUE', '')
    if not all((project, location, queue)):
        return ''
    return tasks_v2.CloudTasksClient.queue_path(project, location, queue)


def enqueue_account_deletion_wipe(wipe_job_id: str, *, verification_uid: str = '') -> None:
    """Wake one durable deletion job without exposing a user identifier.

    The Firestore job is canonical. Cloud Tasks diagnostics must not contain a
    Firebase uid; the OIDC handler resolves the uid only after looking up this
    opaque job identifier.
    """
    if not wipe_job_id:
        raise ValueError('wipe_job_id must be non-empty')
    job_hash = hashlib.sha256(wipe_job_id.encode('utf-8')).hexdigest()[:32]
    task_id = f"account-delete-{job_hash}-{uuid.uuid4().hex}"

    payload = {'job_id': wipe_job_id}
    task = (
        verification.reserve_task(verification_uid, wipe_job_id, account_deletion_queue_path(), task_id)
        if verification_uid
        else None
    )
    if task is not None:
        payload[verification.TASK_FIELD] = task.run.token
    created = enqueue_named_task(
        os.getenv('ACCOUNT_DELETION_TASKS_QUEUE', ''),
        os.getenv('ACCOUNT_DELETION_HANDLER_URL', ''),
        task_id,
        payload,
        audience=_account_deletion_oidc_audience(),
    )
    if created and task is not None:
        verification.confirm_enqueue(task)


def _listen_finalization_handler_url() -> str:
    return os.getenv('LISTEN_FINALIZATION_TASKS_HANDLER_URL', '')


def _listen_finalization_audience() -> str:
    return os.getenv('LISTEN_FINALIZATION_TASKS_OIDC_AUDIENCE') or _listen_finalization_handler_url()


def _listen_finalization_invoker_sa() -> str:
    return os.getenv('LISTEN_FINALIZATION_TASKS_INVOKER_SA') or _invoker_sa()


def listen_finalization_binding() -> dict[str, str]:
    return {
        'queue': os.getenv('LISTEN_FINALIZATION_TASKS_QUEUE', ''),
        'handler': _listen_finalization_handler_url(),
        'audience': _listen_finalization_audience(),
        'invoker_sa': _listen_finalization_invoker_sa(),
    }


def enqueue_listen_finalization_job(
    job_id: str, dispatch_generation: int, *, schedule_at: Optional[int] = None
) -> None:
    """Wake the finalizer with opaque routing data only.

    The Firestore job is canonical.  The task intentionally contains neither a
    uid nor any conversation/BYOK material so Cloud Tasks diagnostics cannot
    expose user content or credentials.
    """
    enqueue_named_task(
        os.getenv('LISTEN_FINALIZATION_TASKS_QUEUE', ''),
        _listen_finalization_handler_url(),
        f'listen-finalization-{job_id}-{dispatch_generation}',
        {'job_id': job_id, 'dispatch_generation': dispatch_generation},
        audience=_listen_finalization_audience(),
        invoker_sa=_listen_finalization_invoker_sa(),
        schedule_at=schedule_at,
    )


def verify_configured_cloud_tasks_oidc(
    request: Request, *, audience: str | list[str], invoker_sa: str, log_failure: bool = True
) -> int:
    """Verify a configured task audience and issuer; returns task retry count.

    Sync function on purpose — verify_oauth2_token fetches Google certs over
    HTTP, and FastAPI runs sync dependencies in the threadpool.
    """
    if not audience or not invoker_sa:
        # Env unset: this service is not a task target (e.g. main backend
        # running the shared image) — never accept task traffic.
        raise HTTPException(status_code=403, detail='Task dispatch not configured on this service')

    auth_header = request.headers.get('authorization', '')
    if not auth_header.startswith('Bearer '):
        raise HTTPException(status_code=403, detail='Missing bearer token')

    try:
        claims: Any = id_token.verify_oauth2_token(auth_header[len('Bearer ') :], _get_auth_request(), audience=audience)  # type: ignore[reportUnknownMemberType]  # google.oauth2.id_token partially untyped
    except Exception as e:
        # Distinguishes bad tokens from transient JWKS-fetch failures in logs
        if log_failure:
            logger.warning('OIDC token verification failed: %s', e)
        raise HTTPException(status_code=403, detail='Invalid OIDC token')

    if claims.get('email') != invoker_sa or not claims.get('email_verified'):
        raise HTTPException(status_code=403, detail='Unexpected token identity')

    try:
        return int(request.headers.get('x-cloudtasks-taskretrycount', '0'))
    except ValueError:
        return 0


def verify_cloud_tasks_oidc(request: Request) -> int:
    """FastAPI dependency for sync-job task routes."""
    return verify_configured_cloud_tasks_oidc(request, audience=_oidc_audience(), invoker_sa=_invoker_sa())


def verify_audio_merge_cloud_tasks_oidc(request: Request) -> int:
    """FastAPI dependency for audio-merge task routes.

    Audience is the merge handler URL so an enqueuer whose SYNC_TASKS_*
    audience names a different service (backend-sync-backfill) can still
    mint a token the merge handler will accept.
    """
    return verify_configured_cloud_tasks_oidc(request, audience=_audio_merge_oidc_audience(), invoker_sa=_invoker_sa())


def verify_account_deletion_cloud_tasks_oidc(request: Request) -> AccountDeletionTaskAuthentication:
    """Verify deletion tasks."""
    deletion_audience = _account_deletion_oidc_audience()
    retry_count = verify_configured_cloud_tasks_oidc(
        request,
        audience=deletion_audience,
        invoker_sa=_invoker_sa(),
        log_failure=False,
    )
    return AccountDeletionTaskAuthentication(retry_count=retry_count)


def verify_conversation_batch_purge_cloud_tasks_oidc(request: Request) -> int:
    """Audience is this handler's own URL, minted from the same env as the task URL."""
    return verify_configured_cloud_tasks_oidc(
        request, audience=_conversation_batch_purge_handler_url(), invoker_sa=_invoker_sa()
    )


FRAME_REQUEST_CLEANUP_QUEUE = 'frame-request-cleanup'
FRAME_REQUEST_CLEANUP_PATH = '/v1/frame-request-cleanups/run'
FRAME_REQUEST_CLEANUP_DISPATCH_DEADLINE_SECONDS = 15
FRAME_REQUEST_CLEANUP_DELAY_SECONDS = 60 * 60


def _frame_request_cleanup_handler_url() -> str:
    return os.getenv('FRAME_REQUEST_CLEANUP_TASKS_HANDLER_URL', '').strip()


def _frame_request_cleanup_audience() -> str:
    return os.getenv('FRAME_REQUEST_CLEANUP_TASKS_OIDC_AUDIENCE', '').strip() or _frame_request_cleanup_handler_url()


def is_frame_request_cleanup_dispatch_configured() -> bool:
    """True only when the deferred cleanup queue has a complete binding."""
    return bool(
        os.getenv('SYNC_TASKS_PROJECT', '').strip()
        and os.getenv('SYNC_TASKS_LOCATION', '').strip()
        and os.getenv('FRAME_REQUEST_CLEANUP_TASKS_QUEUE', '').strip() == FRAME_REQUEST_CLEANUP_QUEUE
        and _frame_request_cleanup_handler_url()
        and _invoker_sa()
    )


def enqueue_frame_request_cleanup(uid: str, conversation_id: str, storage_id: str) -> bool:
    """Schedule one delayed, point-addressed cleanup for a durable frame receipt."""
    owner = uid.strip()
    conversation = conversation_id.strip()
    storage = storage_id.strip()
    if not owner or not conversation or not storage or '/' in owner or '/' in conversation or '/' in storage:
        raise ValueError('frame cleanup identities are invalid')
    if os.getenv('FRAME_REQUEST_CLEANUP_TASKS_QUEUE', '').strip() != FRAME_REQUEST_CLEANUP_QUEUE:
        raise TaskBindingError('frame request cleanup queue is not configured')
    handler = _frame_request_cleanup_handler_url()
    invoker = _invoker_sa()
    if not handler or not _frame_request_cleanup_audience() or not invoker:
        raise TaskBindingError('frame request cleanup task binding is incomplete')

    digest = hashlib.sha256(f'{owner}\0{conversation}\0{storage}'.encode()).hexdigest()[:32]
    task_id = f'frame-cleanup-{digest}'
    return enqueue_named_task(
        FRAME_REQUEST_CLEANUP_QUEUE,
        handler,
        task_id,
        {'uid': owner, 'conversation_id': conversation, 'storage_id': storage},
        audience=_frame_request_cleanup_audience(),
        invoker_sa=invoker,
        schedule_at=int(time.time()) + FRAME_REQUEST_CLEANUP_DELAY_SECONDS,
        timeout=5,
        dispatch_deadline_seconds=FRAME_REQUEST_CLEANUP_DISPATCH_DEADLINE_SECONDS,
    )


def verify_frame_request_cleanup_cloud_tasks_oidc(request: Request) -> int:
    """Accept only the frame cleanup queue's authenticated backend-sync tasks."""
    queue = os.getenv('FRAME_REQUEST_CLEANUP_TASKS_QUEUE', '').strip()
    if queue != FRAME_REQUEST_CLEANUP_QUEUE or request.headers.get('x-cloudtasks-queuename') != queue:
        raise HTTPException(status_code=403, detail='Unexpected frame cleanup queue')
    return verify_configured_cloud_tasks_oidc(
        request,
        audience=_frame_request_cleanup_audience(),
        invoker_sa=_invoker_sa(),
        log_failure=False,
    )


def verify_listen_finalization_cloud_tasks_oidc(request: Request) -> int:
    """FastAPI dependency for the isolated listen finalization task route."""
    return verify_configured_cloud_tasks_oidc(
        request,
        audience=_listen_finalization_audience(),
        invoker_sa=_listen_finalization_invoker_sa(),
    )


IMPORT_JOBS_PATH = '/v2/internal/imports/limitless/run'


def _import_jobs_handler_url() -> str:
    return os.getenv('IMPORT_JOBS_HANDLER_URL', '').strip()


def _import_jobs_oidc_audience() -> str:
    return os.getenv('IMPORT_JOBS_TASKS_OIDC_AUDIENCE', '').strip() or _import_jobs_handler_url()


def _import_jobs_invoker_sa() -> str:
    return os.getenv('IMPORT_JOBS_TASKS_INVOKER_SA', '').strip() or _invoker_sa()


def is_import_jobs_dispatch_configured() -> bool:
    """True when durable Cloud Tasks dispatch is configured for Limitless import chunks."""
    return bool(
        os.getenv('SYNC_TASKS_PROJECT', '').strip()
        and os.getenv('SYNC_TASKS_LOCATION', '').strip()
        and os.getenv('IMPORT_JOBS_TASKS_QUEUE', '').strip()
        and _import_jobs_handler_url()
        and _import_jobs_invoker_sa()
    )


def enqueue_limitless_import_task(job_id: str, cursor_index: int, *, attempt: int = 0) -> bool:
    """Enqueue one named Limitless import chunk task.

    The task name embeds ``cursor_index`` (and optional ``attempt``) so chunk
    handoffs deduplicate without colliding with earlier or later chunks.
    """
    if not job_id:
        raise ValueError('job_id must be non-empty')
    cursor = int(cursor_index)
    task_id = f'limitless-import-{job_id}-c{cursor}'
    if attempt:
        task_id += f'-a{int(attempt)}'
    return enqueue_named_task(
        os.getenv('IMPORT_JOBS_TASKS_QUEUE', '').strip(),
        _import_jobs_handler_url(),
        task_id,
        {'job_id': job_id, 'cursor_index': cursor},
        audience=_import_jobs_oidc_audience(),
        invoker_sa=_import_jobs_invoker_sa(),
    )


def verify_import_jobs_cloud_tasks_oidc(request: Request) -> int:
    """FastAPI dependency for the Limitless import Cloud Tasks worker route."""
    return verify_configured_cloud_tasks_oidc(
        request,
        audience=_import_jobs_oidc_audience(),
        invoker_sa=_import_jobs_invoker_sa(),
    )
