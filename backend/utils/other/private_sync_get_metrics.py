"""Count authenticated private-sync object GET attempts at the HTTP boundary."""

import inspect
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from enum import StrEnum
from urllib.parse import parse_qs, urlsplit

from prometheus_client import Counter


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
# SCA-6215: the reader label is shared by about 15 call paths, so a cost model
# cannot tell which one makes the reads. This counter adds the first
# first-party caller outside the storage plumbing, and also counts LISTs.
# Observation only: an error here is swallowed, and the caller set is capped.
CALLS = Counter(
    'omi_private_sync_call_total',
    'Private-sync bucket GET and LIST attempts by reader and first first-party caller',
    ('reader', 'caller', 'kind'),
)
_BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) + os.sep
_PLUMBING_MODULES = frozenset(
    {
        __name__,
        'utils.other.raw_audio_read',
        'utils.other.storage',
        'utils.other.local_storage',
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


_reader = ContextVar('private_sync_get_reader', default=Reader.OTHER)
_GCS_URL_PREFIXES = ('https://storage.googleapis.com/', 'https://storage.mtls.googleapis.com/')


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
    object_prefix = f'/storage/v1/b/{bucket_name}/o/'
    download_prefix = f'/download{object_prefix}'

    def send_with_metric(request, **kwargs):
        try:
            if request.method == 'GET' and request.url.startswith(_GCS_URL_PREFIXES):
                target = urlsplit(request.url)
                prefix = download_prefix if target.path.startswith(download_prefix) else object_prefix
                object_part = target.path[len(prefix) :]
                kind = None
                if target.path.startswith(prefix) and object_part and '/' not in object_part:
                    alt = parse_qs(target.query).get('alt')
                    kind = 'payload' if alt == ['media'] else 'metadata'
                    OBJECT_GETS.labels(_reader.get().value, kind).inc()
                elif target.path == object_prefix[:-1]:
                    kind = 'list'
                if kind is not None:
                    CALLS.labels(_reader.get().value, _first_party_caller(inspect.currentframe()), kind).inc()
        except Exception:
            pass  # An observation failure must never change the storage operation.
        return send(request, **kwargs)

    session.send = send_with_metric
