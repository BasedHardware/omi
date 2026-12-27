"""Stored PCM iteration and invocation-scoped I/O shared by speaker readers."""

import threading
import time
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from google.api_core.exceptions import (
    DeadlineExceeded,
    InternalServerError,
    RetryError,
    ServiceUnavailable,
    TooManyRequests,
)

from utils.other import storage
from utils.other.private_sync_get_metrics import Reader, object_get_reader
from utils.other.raw_audio_read import select_raw_pcm

MAX_SPEAKER_DOWNLOADS = 32
MAX_SPEAKER_BYTES = 64 * 1024 * 1024
MAX_SPEAKER_READ_SECONDS = 30.0
# Widened sessions hold decoded PCM across embedding, so they share one pool per process.
MAX_SPEAKER_PCM_POOL_BYTES = 512 * 1024 * 1024
# Reentrant: a collected session's __del__ can run on a thread already holding this lock.
_pcm_pool_lock = threading.RLock()
_pcm_pool_bytes = 0


class AudioChunkReadSession:
    """One lazy listing, decoded cache and storage budget per teaching invocation."""

    def __init__(self, uid: str, conversation_id: str, sample_rate: int = 16000):
        self.uid, self.conversation_id, self.sample_rate = uid, conversation_id, sample_rate
        self._chunks: Optional[List[Dict[str, Any]]] = None
        self.cache: Dict[str, Tuple[Optional[bytes], str]] = {}
        self.last_chunk: Optional[Dict[str, Any]] = None
        self.reason = 'missing_blob'
        self.downloads = 0
        self.bytes = 0
        self.pcm_bytes = 0
        # Callers that keep a window-level proof may widen the object count; decoded
        # PCM stays cached for the session, so that caller also caps its memory.
        self.max_downloads: Optional[int] = None
        self.max_pcm_bytes: Optional[int] = None
        self.deadline = time.monotonic() + MAX_SPEAKER_READ_SECONDS
        self.lock = threading.Lock()
        self.limit_hit = False
        # Populated by the conversation reader only after decoded coverage and
        # non-overlap are proven for each window. None retains legacy readers.
        self.verified_segment_ids: Optional[set[str]] = None

    def move_to(self, conversation_id: str) -> None:
        """Read another recording of the same card under the same budget and path-keyed cache."""
        if conversation_id != self.conversation_id:
            self.conversation_id, self._chunks = conversation_id, None

    def in_budget(self):
        if self.limit_hit or time.monotonic() >= self.deadline:
            self.reason = 'download_limit'
            self.limit_hit = True
            return False
        return True

    @property
    def chunks(self):
        from google.cloud.storage.retry import DEFAULT_RETRY

        if self._chunks is None:
            if not self.in_budget():
                return []
            remaining = self.deadline - time.monotonic()
            try:
                listed = storage.list_audio_chunks(
                    self.uid,
                    self.conversation_id,
                    timeout=min(1.0, remaining),
                    retry=DEFAULT_RETRY.with_timeout(min(1.0, remaining)),
                    deadline=self.deadline,
                )
                self._chunks = [
                    {**chunk, 'span': dict(chunk['span'])} if isinstance(chunk.get('span'), dict) else dict(chunk)
                    for chunk in listed
                ]
            except (
                TimeoutError,
                RetryError,
                DeadlineExceeded,
                InternalServerError,
                ServiceUnavailable,
                TooManyRequests,
            ):
                self.reason = 'download_limit'
                self.limit_hit = True
                self._chunks = []
        return self._chunks

    @object_get_reader(Reader.SPEAKER_EVIDENCE)
    def fetch(self, path: str) -> Optional[bytes]:
        from google.cloud.storage.retry import DEFAULT_RETRY

        # Main's merger fans out. One lock serializes actual I/O and budget
        # reservations; retries consume the same count and byte allowance.
        with self.lock:
            if not self.in_budget():
                return None
            if path in self.cache:
                pcm, reason = self.cache[path]
                if pcm is None:
                    self.reason = reason
                return pcm
            chunk = next((c for c in self.chunks if c['path'] == path), None)
            if chunk is None:
                self.reason = 'missing_blob'
                self.cache[path] = (None, self.reason)
                return None
            size = chunk.get('size')
            remaining = self.deadline - time.monotonic()
            semaphore = storage.get_storage_chunk_semaphore()
            if not semaphore.acquire(timeout=max(0, remaining)):
                self.reason, self.limit_hit = 'download_limit', True
                return None
            try:
                # Wrap the leaf with the SDK default transient predicate/backoff,
                # refreshing timeout and charging every attempt, including 503s.
                session = self
                bucket = storage.get_private_cloud_sync_bucket()

                class BudgetedBlob:
                    def download_as_bytes(self, **kwargs):
                        maximum = MAX_SPEAKER_BYTES - session.bytes
                        if (
                            not session.in_budget()
                            or session.downloads
                            >= (MAX_SPEAKER_DOWNLOADS if session.max_downloads is None else session.max_downloads)
                            or maximum <= 0
                            or (size is not None and size > maximum)
                        ):
                            session.reason, session.limit_hit = 'download_limit', True
                            raise TimeoutError('speaker audio budget exhausted')
                        session.downloads += 1
                        # Reserve the maximum transferable bytes on each attempt,
                        # including failed attempts. Unknown sizes read a bounded
                        # range to detect budget truncation, never decode it.
                        allowance = size if size is not None else maximum
                        session.bytes += allowance
                        download_kwargs: Dict[str, Any] = {
                            'timeout': max(0.001, session.deadline - time.monotonic()),
                            'retry': None,
                            'end': allowance - 1,
                        }
                        generation = chunk.get('generation')
                        if generation is not None:
                            download_kwargs['if_generation_match'] = generation
                        data = bucket.blob(path).download_as_bytes(**download_kwargs)
                        if size is None and len(data) >= allowance:
                            session.reason, session.limit_hit = 'download_limit', True
                            raise TimeoutError('unknown object exceeds speaker byte allowance')
                        return data

                retry = DEFAULT_RETRY.with_timeout(max(0.001, self.deadline - time.monotonic()))
                # Retry the download, not decode/decrypt failures.
                proxy = BudgetedBlob()
                downloaded = retry(proxy.download_as_bytes)()

                class DownloadedBlob:
                    def download_as_bytes(self, **kwargs):
                        return downloaded

                class DownloadedBucket:
                    def blob(self, name):
                        return DownloadedBlob()

                self.reason = 'missing_blob'
                pcm = storage.download_and_decode_chunk_blob(
                    DownloadedBucket(),
                    path,
                    self.uid,
                    self.sample_rate,
                    on_failure=self._failure,
                )
                if self.max_pcm_bytes is not None and not self._reserve_pcm(len(pcm or b'')):
                    self.reason, self.limit_hit = 'download_limit', True
                if not self.in_budget():
                    return None
                self.cache[path] = (pcm, self.reason)
                return pcm
            except storage.NotFound:
                self.reason = 'missing_blob'
                self.cache[path] = (None, self.reason)
                return None
            except Exception:
                if not self.in_budget():
                    self.reason = 'download_limit'
                else:
                    self.reason = 'download_failed'
                # Transient failures never become permanent missing-audio cache entries.
                return None
            finally:
                semaphore.release()

    def _failure(self, reason: str):
        self.reason = reason

    def _reserve_pcm(self, size: int) -> bool:
        global _pcm_pool_bytes
        if self.max_pcm_bytes is not None and self.pcm_bytes + size > self.max_pcm_bytes:
            return False
        with _pcm_pool_lock:
            if _pcm_pool_bytes + size > MAX_SPEAKER_PCM_POOL_BYTES:
                return False
            _pcm_pool_bytes += size
        self.pcm_bytes += size
        return True

    def release_pcm(self) -> None:
        """Return this session's decoded PCM to the pool; its cached proofs are gone after this."""
        global _pcm_pool_bytes
        with self.lock:
            size, self.pcm_bytes = self.pcm_bytes, 0
            self.cache.clear()
        with _pcm_pool_lock:
            _pcm_pool_bytes -= size

    def __del__(self):
        if getattr(self, 'pcm_bytes', 0):
            self.release_pcm()


def chunk_start(chunk) -> float:
    return chunk.get('span', {}).get('start', chunk['timestamp'])


def chunk_end_upper_bound(chunk, sample_rate: int) -> Optional[float]:
    span = chunk.get('span')
    if span:
        return span['start'] + span['samples'] / span['sample_rate']
    # Ciphertext adds framing/authentication bytes, so its size is a safe
    # upper bound on raw PCM duration. Encoded Opus size is not a duration.
    if chunk['path'].endswith(('.bin', '.enc')) and not chunk['path'].endswith('.opus.enc'):
        if chunk.get('size') is not None:
            return chunk['timestamp'] + chunk['size'] / (2 * sample_rate) + 0.000501
    return None


def iter_audio_chunk_pcm(
    uid: str,
    conversation_id: str,
    wanted: Callable[[float, Optional[float]], bool],
    sample_rate: int = 16000,
    *,
    single_chunks_only: bool = False,
    newest_first: bool = False,
    max_downloads: Optional[int] = None,
    session: Optional[AudioChunkReadSession] = None,
    window_start: Optional[float] = None,
    chunk_filter: Optional[Callable[[Dict[str, Any]], bool]] = None,
) -> Iterator[Tuple[float, bytes]]:
    """Yield individual decoded blobs; an optional session shares listing/cache/budget.

    Other transcription/matching readers retain their existing admission policy.
    """
    bucket = storage.get_private_cloud_sync_bucket()
    chunks = session.chunks if session is not None else storage.list_audio_chunks(uid, conversation_id)
    chunks = sorted((c for c in chunks if chunk_filter is None or chunk_filter(c)), key=chunk_start)
    indexes = range(len(chunks) - 1, -1, -1) if newest_first else range(len(chunks))
    downloads = 0
    cached_path, cached_pcm = None, None
    for index in indexes:
        chunk = chunks[index]
        next_start = chunk_start(chunks[index + 1]) if index + 1 < len(chunks) else None
        if not wanted(chunk_start(chunk), next_start):
            continue
        if single_chunks_only and chunk.get('is_batch') and not chunk.get('span'):
            if session is not None:
                session.reason = 'unverified_batch'
            continue
        upper_end = chunk_end_upper_bound(chunk, sample_rate)
        if window_start is not None and upper_end is not None and upper_end <= window_start:
            continue
        needs_download = chunk['path'] not in session.cache if session is not None else cached_path != chunk['path']
        if needs_download and max_downloads is not None and downloads >= max_downloads:
            if session is not None:
                session.reason = 'download_limit'
            break
        if needs_download:
            downloads += 1
        if session is not None:
            session.last_chunk = chunk
            pcm = session.fetch(chunk['path'])
        else:
            if needs_download:
                with storage.get_storage_chunk_semaphore():
                    cached_pcm = storage.download_and_decode_chunk_blob(bucket, chunk['path'], uid, sample_rate)
                cached_path = chunk['path']
            pcm = cached_pcm
        if pcm:
            if chunk['path'].startswith(f'raw-live/{uid}/') or 'raw_offset_samples' in chunk:
                pcm = select_raw_pcm(pcm, chunk, sample_rate)
            yield chunk_start(chunk), pcm
