"""Count authenticated private-sync object GET attempts at the HTTP boundary."""

import inspect
import os
import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from enum import StrEnum
from urllib.parse import parse_qs, urlsplit

from prometheus_client import Counter

from config.record_wal_storage import canonical_regional_bucket


class Reader(StrEnum):
    RECEIPT_READBACK = 'receipt_readback'
    PLAYBACK_INVENTORY = 'playback_inventory'
    PLAYBACK_MEDIA = 'playback_media'
    ARCHIVE_RECONCILE = 'archive_reconcile'
    BATCH_SOURCE = 'batch_source'
    SYNC_RECOVERY = 'sync_recovery'
    SPEAKER_EVIDENCE = 'speaker_evidence'
    OTHER = 'other'


OBJECT_GETS = Counter(
    'omi_private_sync_object_get_total',
    'Authenticated HTTP attempts to read one object from the configured private-sync bucket',
    ('reader', 'kind'),
)
GCS_READ_HTTP = Counter(
    'omi_gcs_read_http_total',
    'GCS read HTTP requests, successful LIST pages and SDK retries',
    ('bucket_role', 'method', 'event'),
)

REGIONAL_METADATA = Counter(
    'omi_regional_audio_metadata_total',
    'Individual metadata GET attempts on the regional audio bucket by workload',
    ('purpose',),
)

# Classify on the worker stack, including synchronous helpers below an executor boundary.
# Only these fixed values can reach the metric.
_REGIONAL_PURPOSES = {
    'utils.sync.playback': 'playback',
    'utils.conversations.v3.audio': 'playback',
    'utils.batch_pipeline.live': 'admission',
    'utils.batch_pipeline.record_partial': 'admission',
    'utils.batch_pipeline.record_retry_audio': 'retry',
    'utils.batch_pipeline.record_seal_repair': 'repair',
    'utils.batch_pipeline.record_orphan_repair': 'repair',
    'utils.batch_pipeline.record_projection_rebuild': 'repair',
    'utils.batch_pipeline.record_gap_fill': 'repair',
    'utils.batch_pipeline.record_lease_append': 'repair',
    'utils.batch_pipeline.no_speech': 'close',
    'utils.conversations.quiet_finalization': 'close',
    'utils.batch_pipeline.recording_part_intake': 'late_upload',
    'utils.batch_pipeline.recording_coverage': 'late_upload',
    'utils.batch_pipeline.record_retained_ack': 'ack',
    'utils.conversations.merge_conversations': 'merge',
}


def _is_retained_walker(frame) -> bool:
    # The retained walker is a shared generator. Its consumer identifies
    # admission, partial continuation, lease append, gap fill or repair.
    return (
        frame.f_globals.get('__name__') == 'utils.batch_pipeline.live'
        and frame.f_code.co_name == 'retained_record_units'
    )


def _regional_purpose(frame) -> str:
    while frame is not None:
        purpose = _REGIONAL_PURPOSES.get(frame.f_globals.get('__name__'))
        if purpose and not _is_retained_walker(frame):
            return purpose
        frame = frame.f_back
    return 'other'


# SCA-6215: the reader label is shared by about 15 call paths, so a cost model
# cannot tell which one makes the reads. This counter adds the first
# first-party caller outside the storage plumbing, and also counts LISTs.
# Observation only: an error here is swallowed, and the caller set is capped.
# storage_class names the object's class as GCS returned it: the payload GET's
# x-goog-storage-class header or the metadata GET's storageClass field. Only
# Coldline objects bill retrieval and Coldline Class B, so this splits the
# Coldline reader out without a second counter. LISTs, failed reads and reads
# with no class report "none"; the label is a fixed enum.
CALLS = Counter(
    'omi_private_sync_call_total',
    'Private-sync bucket GET and LIST attempts by reader, first first-party caller and object storage class',
    ('reader', 'caller', 'kind', 'storage_class'),
)
_STORAGE_CLASSES = frozenset({'standard', 'nearline', 'coldline', 'archive'})
_STORAGE_CLASS_FIELD = re.compile(rb'"storageClass"\s*:\s*"([A-Za-z_]+)"')
_BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) + os.sep
_PLUMBING_MODULES = frozenset(
    {
        __name__,
        'utils.other.raw_audio_read',
        'utils.other.storage',
        'utils.other.local_storage',
        'utils.other.gcs_audio_discovery',
        'utils.other.gcs_read_reuse',
        'utils.other.audio_chunks',
        'utils.other.audio_frame_table',
        # Shared batch readers and their timing wrapper: without these, every retained-audio
        # read would be attributed to the helper instead of the workload that asked for it.
        'utils.batch_pipeline.leaf_timings',
        'utils.batch_pipeline.source_audio',
        'utils.batch_pipeline.artifacts',
    }
)
_MAX_CALLERS = 64
_callers: set[str] = set()
_callers_lock = threading.Lock()


def _first_party_caller(frame) -> str:
    while frame is not None:
        module = frame.f_globals.get('__name__', '')
        filename = frame.f_code.co_filename
        if _is_retained_walker(frame):
            frame = frame.f_back
            continue
        if filename.startswith(_BACKEND_ROOT) and 'site-packages' not in filename and module not in _PLUMBING_MODULES:
            caller = f'{module}:{frame.f_code.co_name}'
            with _callers_lock:
                if caller in _callers:
                    return caller
                if len(_callers) < _MAX_CALLERS:
                    _callers.add(caller)
                    return caller
            return 'overflow'
        frame = frame.f_back
    return 'unknown'


def _storage_class(kind: str, response, streamed: bool) -> str:
    if response is None or kind == 'list':
        return 'none'
    try:
        if not 200 <= response.status_code < 300:
            return 'none'
        if kind == 'payload':
            value = response.headers.get('x-goog-storage-class') or ''
        elif streamed:
            return 'none'  # Never read a streamed body the caller has not consumed yet.
        else:
            match = _STORAGE_CLASS_FIELD.search(response.content)
            value = match.group(1).decode() if match else ''
    except Exception:
        return 'none'  # An unreadable response still counts the call.
    value = value.lower()
    if not value:
        return 'none'
    return value if value in _STORAGE_CLASSES else 'other'


def _count_call(call: tuple[str, str, str] | None, response, kwargs) -> None:
    if call is None:
        return
    try:
        CALLS.labels(*call, _storage_class(call[2], response, bool(kwargs.get('stream')))).inc()
    except Exception:
        pass  # Caller attribution must not interfere with the storage operation.


_reader = ContextVar('private_sync_get_reader', default=Reader.OTHER)
_retry_state: ContextVar[list[str] | None] = ContextVar('gcs_read_retry_state', default=None)
_GCS_URL_PREFIXES = ('https://storage.googleapis.com/', 'https://storage.mtls.googleapis.com/')


def observed_read(call, *args, state=None, **kwargs):
    token = _retry_state.set(state)
    try:
        return call(*args, **kwargs)
    finally:
        _retry_state.reset(token)


@contextmanager
def object_get_reader(reader: Reader) -> Iterator[None]:
    token = _reader.set(reader)
    try:
        yield
    finally:
        _reader.reset(token)


def instrument_storage_session(session, bucket_name: str) -> None:
    """Observe prepared requests after auth without changing the SDK transport."""
    send = session.send
    regional = canonical_regional_bucket()
    bucket_roles = {
        name: role
        for name, role in (
            (os.getenv('BUCKET_BATCH_PIPELINE', '').strip(), 'batch_staging'),
            (os.getenv('BUCKET_AUDIO_DERIVED', '').strip(), 'derived'),
            (bucket_name, 'private_sync'),
        )
        if name
    }

    def observe(request):
        if request.method != 'GET' or not request.url.startswith(_GCS_URL_PREFIXES):
            return None
        target = urlsplit(request.url)
        path = target.path.removeprefix('/download')
        if not path.startswith('/storage/v1/b/'):
            return None
        bucket, _, resource = path.removeprefix('/storage/v1/b/').partition('/')
        role = bucket_roles.get(bucket)
        if role is None:
            if (
                regional
                and bucket == regional
                and resource.startswith('o/')
                and resource[2:]
                and '/' not in resource[2:]
            ):
                if parse_qs(target.query).get('alt') != ['media']:
                    REGIONAL_METADATA.labels(_regional_purpose(inspect.currentframe())).inc()
            return None
        if resource == 'o':
            return role, 'list'
        if resource.startswith('o/') and resource[2:] and '/' not in resource[2:]:
            kind = 'payload' if parse_qs(target.query).get('alt') == ['media'] else 'metadata'
            if role == 'private_sync':
                OBJECT_GETS.labels(_reader.get().value, kind).inc()
            return role, kind
        return None

    def send_with_metric(request, **kwargs):
        state = _retry_state.get()
        call = None
        try:
            read = observe(request)
            if read is not None:
                role, method = read
                GCS_READ_HTTP.labels(role, method, 'attempt').inc()
                if state is not None:
                    if state and state[0] == request.url:
                        GCS_READ_HTTP.labels(role, method, 'retry').inc()
                    state[:] = [request.url]
                if role == 'private_sync':
                    try:
                        call = (_reader.get().value, _first_party_caller(inspect.currentframe()), method)
                    except Exception:
                        pass  # Caller attribution must not interfere with transport metrics.
        except Exception:
            # Observability never changes the storage operation.
            read = None
        try:
            response = send(request, **kwargs)
        except BaseException:
            _count_call(call, None, kwargs)
            raise
        # Counted once per attempt, after the response, so the object's class is known.
        _count_call(call, response, kwargs)
        try:
            if read is not None and 200 <= response.status_code < 300:
                role, method = read
                if state is not None:
                    state.clear()
                if method == 'list':
                    GCS_READ_HTTP.labels(role, method, 'page').inc()
        except Exception:
            pass
        return response

    session.send = send_with_metric
