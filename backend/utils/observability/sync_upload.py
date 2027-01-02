"""Measure server-observed upload admission without reading bodies or changing sync."""

import asyncio
import traceback
from itertools import chain

from prometheus_client import Counter, Histogram
from starlette.datastructures import Headers

from config.request_clock import bounded_hold_state, parse_upload_age_ms, recovered_label
from utils.observability.fleet import record_upload
from utils.other.list_budget import ListReadBudgetExhausted
from utils.sync.capture_end import parse_trace

UPLOAD_PATHS = frozenset({'/v1/sync-local-files', '/v2/sync-local-files'})
_HOLD_LABELS = ('hold_state', 'recovered', 'gate')
_HOLD_BUCKETS = (1, 5, 15, 30, 60, 120, 300, 360, 600, 900, 1200, 1800, 3600, 7200, 14400, 86400)

HOLD_AGE = Histogram(
    'omi_batch_pipeline_upload_hold_age_seconds',
    'Client-reported age of the oldest sealed file when a held upload is sent',
    _HOLD_LABELS,
    buckets=_HOLD_BUCKETS,
)
HOLD_DURATION = Histogram(
    'omi_batch_pipeline_upload_hold_duration_seconds',
    'Client-reported time from WAL seal to hold release',
    _HOLD_LABELS,
    buckets=_HOLD_BUCKETS,
)
POST_RELEASE_WAIT = Histogram(
    'omi_batch_pipeline_upload_post_release_wait_seconds',
    'Client-reported time from WAL hold release to multipart send',
    _HOLD_LABELS,
    buckets=_HOLD_BUCKETS,
)
RECOVERY_LABEL_MISMATCH = Counter(
    'omi_batch_pipeline_upload_recovery_label_mismatch_total',
    'Mobile WAL uploads with missing or inconsistent recovery telemetry',
    ['direction'],
)
RECOVERY_COMPARISONS = Counter(
    'omi_batch_pipeline_upload_recovery_label_comparisons_total',
    'Mobile WAL uploads evaluated against their journal recovery state',
    ['journal_state'],
)
_JOURNAL_STATES = ('fresh', 'recovered', 'mixed')
for _direction in ('fresh_labelled_recovered', 'recovered_labelled_fresh', 'missing'):
    RECOVERY_LABEL_MISMATCH.labels(_direction)
for _state in _JOURNAL_STATES:
    RECOVERY_COMPARISONS.labels(_state)


def compare_recovery_label(journal_state: str | None, reported_recovery: str | None, hold_state: str | None) -> None:
    if journal_state is None and bounded_hold_state(hold_state) in ('none', 'unknown'):
        # Legacy and flag-off uploads may omit the fresh label.
        return
    if journal_state not in _JOURNAL_STATES:
        RECOVERY_LABEL_MISMATCH.labels('missing').inc()
        return

    RECOVERY_COMPARISONS.labels(journal_state).inc()
    if reported_recovery not in ('0', '1'):
        RECOVERY_LABEL_MISMATCH.labels('missing').inc()
    elif reported_recovery == '1' and journal_state != 'recovered':
        RECOVERY_LABEL_MISMATCH.labels('fresh_labelled_recovered').inc()
    elif reported_recovery == '0' and journal_state != 'fresh':
        RECOVERY_LABEL_MISMATCH.labels('recovered_labelled_fresh').inc()


def observe_hold_age(
    age_ms, hold_state, recovered, *, upload_trace, received_at, hold_duration_ms=None, post_release_wait_ms=None
):
    age = parse_upload_age_ms(age_ms)
    state = bounded_hold_state(hold_state)
    duration = parse_upload_age_ms(hold_duration_ms) if state not in ('none', 'unknown') else None
    wait = parse_upload_age_ms(post_release_wait_ms) if state not in ('none', 'unknown') else None
    if age is None and duration is None and wait is None:
        return
    trace = parse_trace(upload_trace, received_at=received_at) if isinstance(upload_trace, str) else None
    labels = (state, recovered_label(recovered), trace[0] if trace else 'other')
    for histogram, milliseconds in ((HOLD_AGE, age), (HOLD_DURATION, duration), (POST_RELEASE_WAIT, wait)):
        if milliseconds is not None:
            histogram.labels(*labels).observe(milliseconds / 1000)


class SyncUploadMetricsMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope['method'] != 'POST' or scope['path'].rstrip('/') not in UPLOAD_PATHS:
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        platform, channel = headers.get('x-app-platform'), headers.get('x-build-channel')
        record_upload('started', platform, channel)
        outcome = 'failed'

        async def measured_send(message):
            nonlocal outcome
            if message['type'] == 'http.response.start':
                status = message['status']
                outcome = (
                    'accepted'
                    if status == 202
                    else ('completed' if 200 <= status < 300 and status != 207 else 'failed')
                )
            await send(message)

        try:
            await self.app(scope, receive, measured_send)
        finally:
            record_upload(outcome, platform, channel)


def log_ingest_failure(logger, error: Exception, intake_started: float) -> None:
    """Identify the deepest backend call site without rendering arguments, source or exception text."""
    operation = 'sync_local_files_v2'
    rpc = ''
    started = intake_started
    frames = traceback.walk_tb(error.__traceback__)
    if isinstance(error, ListReadBudgetExhausted) and error.__cause__ is not None:
        # The read budget translates DeadlineExceeded. Only its cause retains the GAPIC frame.
        frames = chain(frames, traceback.walk_tb(error.__cause__.__traceback__))
    for frame, line in frames:
        module = frame.f_globals.get('__name__', '')
        if module == 'utils.executors' and frame.f_code.co_name == 'run_blocking':
            # Includes executor queue time. Outside an offload, report elapsed intake time.
            started = frame.f_locals.get('blocking_started', started)
        elif module == 'database.rpc_deadline':
            # Only the GAPIC wrapper closes over a method from the fixed Firestore method list.
            if frame.f_code.co_qualname == '_bounded_gapic.<locals>.bounded':
                rpc = f" rpc={frame.f_locals['name']}"
        elif module in ('database.firestore_document_probe', 'database.firestore_read_scope'):
            # SDK read instrumentation wraps DocumentReference.get below the application caller.
            continue
        elif module.startswith(('database.', 'utils.', 'routers.')):
            operation = f'{module}.{frame.f_code.co_name}:{line}'
    logger.error(
        'event=sync_ingest outcome=failed exception_type=%s operation=%s%s elapsed_ms=%d',
        type(error).__name__,
        operation,
        rpc,
        int((asyncio.get_running_loop().time() - started) * 1000),
    )
