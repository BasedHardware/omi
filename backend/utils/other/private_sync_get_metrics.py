"""Count authenticated private-sync object GET attempts at the HTTP boundary."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from enum import StrEnum
import os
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
GCS_READ_HTTP = Counter(
    'omi_gcs_read_http_total',
    'GCS read HTTP requests, successful LIST pages and SDK retries',
    ('bucket_role', 'method', 'event'),
)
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
        try:
            read = observe(request)
            if read is not None:
                role, method = read
                GCS_READ_HTTP.labels(role, method, 'attempt').inc()
                if state is not None:
                    if state and state[0] == request.url:
                        GCS_READ_HTTP.labels(role, method, 'retry').inc()
                    state[:] = [request.url]
        except Exception:
            # Observability never changes the storage operation.
            read = None
        response = send(request, **kwargs)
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
