"""Bounded memo for verified GCS reads within one authorized operation."""

from operator import itemgetter
import threading
import time

from cachetools import LRUCache
from prometheus_client import Counter
from config.refactor_modes import default_on
from database.audio_timeline import parse_span_blob_metadata
from utils.other.private_sync_get_metrics import observed_read

CALLS_AVOIDED = Counter(
    'omi_gcs_read_calls_avoided_total',
    'GCS calls skipped by verified read reuse, before replacement calls',
    ('change', 'method'),
)
PAYLOAD_BYTES_AVOIDED = Counter(
    'omi_gcs_read_payload_bytes_avoided_total',
    'Previously measured GCS object payload bytes skipped by read reuse',
    ('change',),
)
REPLACEMENT_CALLS = Counter(
    'omi_gcs_read_replacement_calls_total',
    'Additional GCS calls for verifying known keys or recovering stale metadata',
    ('change', 'method'),
)
WAVE1_EVENTS = Counter(
    'omi_gcs_wave1_events_total',
    'GCS Wave 1 discovery and metadata reuse outcomes',
    ('change', 'event'),
)

# Only for audio discovery. Erasure, holds and version scans require their own full metadata.
_LIST_FIELDS_FLAG_KEY = 'PRIVATE_SYNC_LIST_FIELDS_ENABLED'
_DISCOVERY_FIELDS = 'nextPageToken,prefixes,items(name,bucket,generation,metageneration,size,metadata,timeCreated,md5Hash,crc32c,storageClass)'


def admission_reuse_enabled() -> bool:
    return default_on('PRIVATE_SYNC_ADMISSION_REUSE_ENABLED')


def discovery_fields() -> dict[str, str]:
    return {'fields': _DISCOVERY_FIELDS} if default_on(_LIST_FIELDS_FLAG_KEY) else {}


LIST_PROOF_SECONDS = 15
MAX_MEMO_LIST_ENTRIES = 1024


def remember_chunk_metadata(memo, bucket, uid, blob, expires):
    generation = getattr(blob, 'generation', None)
    metageneration = getattr(blob, 'metageneration', None)
    metadata = getattr(blob, 'metadata', None) or {}
    span = parse_span_blob_metadata(metadata)
    # A projection must still verify live receipt or raw coverage before it
    # can return audio. Only the encoded payload path can fence its own proof.
    if (
        type(generation) is int
        and generation > 0
        and type(metageneration) is int
        and metageneration > 0
        and 'framed_receipt' not in metadata
        and not (span and span['sample_rate'] == 16000 and metadata.get('pcm_sha256'))
    ):
        memo.put(
            ('chunk_metadata', bucket, uid, blob.name, generation),
            (expires, metageneration),
            len(blob.name),
        )


def chunk_metadata(memo, bucket, uid, path, generation):
    if memo is None or generation is None or not default_on('PRIVATE_SYNC_VERIFIED_METADATA_REUSE_ENABLED'):
        return None
    observed = memo.get(('chunk_metadata', bucket, uid, path, generation))
    if observed is None or time.monotonic() >= observed[0]:
        return None
    return observed[1]


def completed_listing(bucket, uid, conversation_id, prefix, *, bounds, kwargs, memo):
    """Replay only an exhausted bucket iterator with the same scope and bounds."""
    bucket_key = getattr(bucket, 'name', None)
    if not isinstance(bucket_key, str) or not bucket_key:
        bucket_key = id(bucket)
    key = ('list', bucket_key, uid, conversation_id, prefix, bounds, kwargs.get('fields')) if memo is not None else None
    observed = memo.get(key) if memo is not None else None
    if observed is not None:
        expires, entries = observed
        if time.monotonic() < expires:
            avoided('playback_list', 'list')
            for blob in entries:
                yield blob, expires
            return
        WAVE1_EVENTS.labels('playback_list', 'stale').inc()

    iterator = iter(bucket.list_blobs(prefix=prefix, **kwargs))
    entries = [] if memo is not None else None
    expires = time.monotonic() + LIST_PROOF_SECONDS
    retry_state = []
    while True:
        try:
            blob = observed_read(next, iterator, state=retry_state)
        except StopIteration:
            break
        if entries is not None:
            if len(entries) < MAX_MEMO_LIST_ENTRIES:
                entries.append(blob)
            else:
                entries = None
        yield blob, expires
    if memo is not None and entries is not None:
        # Retain SDK objects privately. Callers only read their listing fields.
        memo.put(key, (expires, tuple(entries)), len(entries) * 12288)


def avoided(change, method, *, payload_bytes=0):
    CALLS_AVOIDED.labels(change, method).inc()
    if payload_bytes:
        PAYLOAD_BYTES_AVOIDED.labels(change).inc(payload_bytes)


class ReadMemo:
    """The caller owns its lifetime. Only successful, immutable proofs enter."""

    def __init__(self, max_bytes=16 * 1024 * 1024):
        self._cache = LRUCache(maxsize=max_bytes, getsizeof=itemgetter(1))
        self._lock = threading.Lock()

    def get(self, key):
        with self._lock:
            entry = self._cache.get(key)
        return entry[0] if entry is not None else None

    def put(self, key, value, retained_bytes):
        # Even entries with no payload consume memory for their key and bookkeeping.
        weight = retained_bytes + 512
        if weight <= self._cache.maxsize:
            with self._lock:
                self._cache[key] = (value, weight)
