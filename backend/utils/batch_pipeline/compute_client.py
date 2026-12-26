"""Small OIDC spend-admission client for the GPU image; no legacy dependencies."""

import http.client
import json
import logging
import math
import os
import queue
import ssl
import threading
import time
from typing import Callable, cast
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request

from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.id_token import fetch_id_token

from config.batch_pipeline_providers import phrase_canary_expired
from utils.batch_pipeline.contracts import LeasedWork
from utils.batch_pipeline.worker_metrics import VOCABULARY_REQUESTS

logger = logging.getLogger(__name__)

# The server deadline this worker asks for, and the HTTP timeout that covers it
# with transport headroom. A server that predates the header keeps its own 4s.
ADMISSION_DEADLINE_SECONDS = 8.0
AUTHORIZE_TIMEOUT_SECONDS = 9
COMMIT_WAKE_TIMEOUT_SECONDS = 3
RECEIPT_MAX_BYTES = 65536
# With phrase vocabularies (SCA-9157): at most 8 owners x 100 phrases ride along.
VOCABULARY_RECEIPT_MAX_BYTES = 262144
VOCABULARY_HEADER = 'X-Omi-Phrase-Vocabulary'
MAX_VOCABULARY_PHRASES = 100
MAX_VOCABULARY_HASH_CHARS = 64

# owner_id -> (vocab_hash, phrases). Set only by a worker whose phrase boosting is
# armed; None (the default) sends no header, so the server reads no vocabulary.
VocabularySink = Callable[[dict[str, tuple[str, tuple[str, ...]]]], None]
_vocabulary_sink: VocabularySink | None = None


def set_vocabulary_sink(sink: VocabularySink | None) -> None:
    """Ask every authorize call for owners' phrase vocabularies and hand them to ``sink``."""
    global _vocabulary_sink
    _vocabulary_sink = sink


def parse_vocabularies(value: object, owners: set[str]) -> dict[str, tuple[str, tuple[str, ...]]]:
    """Well-formed entries for leased owners only. Never raises: a bad entry is dropped, never a bad receipt."""
    if not isinstance(value, dict):
        return {}
    out = {}
    for owner_id, row in value.items():
        if owner_id not in owners or not isinstance(row, dict):
            continue
        vocab_hash, phrases = row.get('hash'), row.get('phrases')
        if not isinstance(vocab_hash, str) or len(vocab_hash) > MAX_VOCABULARY_HASH_CHARS:
            continue
        if not isinstance(phrases, list) or len(phrases) > MAX_VOCABULARY_PHRASES:
            continue
        if not all(isinstance(phrase, str) for phrase in phrases):
            continue
        out[owner_id] = (vocab_hash, tuple(phrases))
    return out


class InvalidReceipt(ValueError):
    """The authority replied, but did not supply a usable fenced receipt."""


def failure_outcome(error):
    if isinstance(error, TimeoutError) or (isinstance(error, URLError) and isinstance(error.reason, TimeoutError)):
        return 'timeout'
    return 'invalid_receipt' if isinstance(error, InvalidReceipt) else 'transport'


_STALE_SOCKET_ERRORS = (
    http.client.RemoteDisconnected,
    http.client.BadStatusLine,
    ConnectionResetError,
    BrokenPipeError,
)


class _PooledResponse:
    def __init__(self, pool, key, conn, response):
        self._pool = pool
        self._key = key
        self._conn = conn
        self._response = response
        self._reusable = False

    def __enter__(self):
        return self

    def read(self, amt=None):
        data = self._response.read(amt)
        self._reusable = not self._response.will_close and self._response.isclosed()
        return data

    def close(self):
        conn, self._conn = self._conn, None
        if conn is None:
            return
        if self._reusable:
            self._pool.release(self._key, conn)
        else:
            try:
                self._response.close()
            finally:
                conn.close()

    def __exit__(self, exc_type, _exc, _tb):
        if exc_type is not None:
            self._reusable = False
        self.close()
        return False


class _KeepAlivePool:
    """Thread-safe stdlib HTTP/HTTPS keep-alive pool (zero third-party imports)."""

    def __init__(self, *, maxsize: int = 8):
        self._maxsize = maxsize
        self._ssl_context = ssl.create_default_context()
        self._lock = threading.Lock()
        self._pools: dict[tuple[str, str, int], queue.LifoQueue] = {}

    def _bucket(self, key: tuple[str, str, int]) -> queue.LifoQueue:
        with self._lock:
            bucket = self._pools.get(key)
            if bucket is None:
                bucket = queue.LifoQueue(maxsize=self._maxsize)
                self._pools[key] = bucket
            return bucket

    def acquire(self, scheme: str, host: str, port: int, timeout: float):
        key = (scheme, host, port)
        bucket = self._bucket(key)
        try:
            conn = bucket.get_nowait()
            conn.timeout = timeout
            if conn.sock is not None:
                conn.sock.settimeout(timeout)
            return key, conn, True
        except queue.Empty:
            if scheme == 'https':
                conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=self._ssl_context)
            else:
                conn = http.client.HTTPConnection(host, port, timeout=timeout)
            return key, conn, False

    def release(self, key: tuple[str, str, int], conn):
        bucket = self._bucket(key)
        try:
            bucket.put_nowait(conn)
        except queue.Full:
            conn.close()

    def clear(self):
        with self._lock:
            buckets = list(self._pools.values())
            self._pools.clear()
        for bucket in buckets:
            while True:
                try:
                    conn = bucket.get_nowait()
                except queue.Empty:
                    break
                try:
                    conn.close()
                except OSError:
                    pass


def _https_base(url: str) -> str:
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.query or parsed.fragment:
        raise ValueError('explicit HTTPS batch service URL required')
    return url.rstrip('/')


class ComputeClient:
    def __init__(
        self,
        base_url: str,
        audience: str,
        stage: str,
        *,
        token=None,
        send=None,
        admission_url: str = '',
        admission_token=None,
    ):
        self.base_url = _https_base(base_url)
        if not audience or stage not in {'prod', 'dev'}:
            raise ValueError('explicit worker audience and runtime stage required')
        # Only authorize-compute may move to another host, whose OIDC audience is its URL (SCA-5987
        # Track 1A). Every other worker RPC stays on base_url with the worker audience.
        admission_base = _https_base(admission_url) if admission_url else self.base_url
        self.url = admission_base + '/v2/batch-pipeline/authorize-compute'
        self.admission_audience = admission_base if admission_url else audience
        self.audience, self.stage = audience, stage
        self._token_source = token or (lambda: fetch_id_token(GoogleRequest(), audience))
        # One thread-safe stdlib keep-alive pool per worker authority.
        self._pool = _KeepAlivePool(maxsize=8)
        self._send = send
        self._token, self._refresh_at = '', 0.0
        # A separate token cache only when admission needs another audience.
        self._admission_source = None
        if self.admission_audience != audience:
            self._admission_source = admission_token or (
                lambda: fetch_id_token(GoogleRequest(), self.admission_audience)
            )
        self._admission_token, self._admission_refresh_at = '', 0.0
        self._lock = threading.Lock()

    def _admission_bearer(self) -> str:
        with self._lock:
            if self._admission_source is None:
                if time.monotonic() >= self._refresh_at:
                    self._token = self._token_source()
                    self._refresh_at = time.monotonic() + 300
                return cast(str, self._token)
            if time.monotonic() >= self._admission_refresh_at:
                self._admission_token = cast(str, self._admission_source())
                self._admission_refresh_at = time.monotonic() + 300
            return self._admission_token

    def _expire_admission_bearer(self) -> None:
        if self._admission_source is None:
            self._refresh_at = 0.0
        else:
            self._admission_refresh_at = 0.0

    def _post(self, request, *, timeout, retry_stale_socket: bool = False):
        if self._send is not None:
            return self._send(request, timeout=timeout)
        parsed = urlsplit(request.full_url)
        scheme = parsed.scheme
        host = parsed.hostname
        port = parsed.port or (443 if scheme == 'https' else 80)
        target = parsed.path or '/'
        if parsed.query:
            target = f'{target}?{parsed.query}'
        headers = dict(request.header_items())
        headers.setdefault('Connection', 'keep-alive')
        for attempt in range(2 if retry_stale_socket else 1):
            key, conn, reused = self._pool.acquire(scheme, host, port, timeout)
            try:
                conn.request('POST', target, body=request.data, headers=headers)
                response = conn.getresponse()
            except Exception as error:
                conn.close()
                self._pool.clear()
                if retry_stale_socket and attempt == 0 and reused and isinstance(error, _STALE_SOCKET_ERRORS):
                    continue
                raise
            if response.status != 200:
                try:
                    response.close()
                finally:
                    conn.close()
                raise OSError(f'compute HTTP {response.status}')
            return _PooledResponse(self._pool, key, conn, response)
        raise AssertionError('unreachable')

    def __call__(self, leases: list[LeasedWork]) -> dict:
        token = self._admission_bearer()
        sink = None if phrase_canary_expired() else _vocabulary_sink
        limit = VOCABULARY_RECEIPT_MAX_BYTES if sink is not None else RECEIPT_MAX_BYTES
        body = {
            'stage': self.stage,
            'leases': [{'segment_id': lease.item.segment_id, 'token': lease.token} for lease in leases],
        }
        headers = {
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {token}',
            'X-Omi-Admission-Seconds': str(ADMISSION_DEADLINE_SECONDS),
        }
        if sink is not None:
            headers[VOCABULARY_HEADER] = '1'
            VOCABULARY_REQUESTS.inc()
        request = Request(self.url, data=json.dumps(body).encode(), method='POST', headers=headers)
        try:
            with self._post(request, timeout=AUTHORIZE_TIMEOUT_SECONDS, retry_stale_socket=True) as response:
                raw = response.read(limit + 1)
            if len(raw) > limit:
                raise InvalidReceipt('oversized spend admission response')
            try:
                result = json.loads(raw)
            except (ValueError, UnicodeError, RecursionError):
                raise InvalidReceipt('invalid spend admission JSON') from None
            identities = {lease.item.segment_id for lease in leases}
            if not isinstance(result, dict) or not isinstance(result.get('allowed'), list):
                raise InvalidReceipt('invalid spend admission receipt')
            if any(not isinstance(value, str) or value not in identities for value in result['allowed']):
                raise InvalidReceipt('foreign spend admission receipt')
            retries = result.get('retry_after') or {}
            if not isinstance(retries, dict) or any(
                key not in identities
                or type(value) not in {int, float}
                or not math.isfinite(value)
                or not 1 <= value <= 86400
                for key, value in retries.items()
            ):
                raise InvalidReceipt('invalid spend admission retry receipt')
            held_reason = result.get('held_reason') or {}
            if not isinstance(held_reason, dict) or any(
                key not in identities or not isinstance(value, str) or not 1 <= len(value) <= 64
                for key, value in held_reason.items()
            ):
                raise InvalidReceipt('invalid spend admission hold receipt')
        except Exception:
            self._expire_admission_bearer()
            raise
        # Vocabularies are a hint beside the receipt: never part of it, never able to fail it.
        vocabularies = result.pop('vocabularies', None)
        if sink is not None:
            try:
                if vocabularies is None:
                    # A server without the field (older, or rolled back): forget the allowed owners'
                    # earlier vocabularies so they decode unboosted, never on stale phrases.
                    allowed = set(result['allowed'])
                    owners = {lease.item.owner_id for lease in leases if lease.item.segment_id in allowed}
                    parsed = {owner_id: ('', ()) for owner_id in owners}
                else:
                    parsed = parse_vocabularies(vocabularies, {lease.item.owner_id for lease in leases})
                if parsed:
                    sink(parsed)
            except Exception as error:
                logger.warning('event=batch_phrase_vocabulary_sink_failed exception_type=%s', type(error).__name__)
        return result

    def shadow_recover(self, segment_id: str) -> dict:
        with self._lock:
            if time.monotonic() >= self._refresh_at:
                self._token = self._token_source()
                self._refresh_at = time.monotonic() + 300
            token = self._token
        request = Request(
            self.base_url + '/v2/batch-pipeline/shadow-recover',
            data=json.dumps({'stage': self.stage, 'segment_id': segment_id}).encode(),
            method='POST',
            headers={'Content-Type': 'application/json', 'Authorization': f'Bearer {token}'},
        )
        # No application retry: the backend durably starts the intent once.
        with self._post(request, timeout=600) as response:
            raw = response.read(4097)
        if len(raw) > 4096:
            raise ValueError('oversized shadow recovery response')
        return json.loads(raw)

    def shadow_project(self, segment_id: str, payload: dict) -> dict:
        """Ephemeral body, one attempt; no queue, persisted transcript or retry."""
        body = json.dumps({'stage': self.stage, 'segment_id': segment_id, 'payload': payload}, allow_nan=False).encode()
        if len(body) > 8 * 1024 * 1024:
            raise ValueError('bounded shadow projection payload required')
        with self._lock:
            if time.monotonic() >= self._refresh_at:
                self._token = self._token_source()
                self._refresh_at = time.monotonic() + 300
            token = self._token
        request = Request(
            self.base_url + '/v2/batch-pipeline/shadow-project',
            data=body,
            method='POST',
            headers={'Content-Type': 'application/json', 'Authorization': f'Bearer {token}'},
        )
        with self._post(request, timeout=5) as response:
            raw = response.read(4097)
        if len(raw) > 4096:
            raise ValueError('bounded shadow projection receipt required')
        receipt = json.loads(raw)
        if not isinstance(receipt, dict) or receipt.get('status') not in {
            'planned',
            'empty',
            'not_eligible',
            'budget_skipped',
            'busy',
            'error',
        }:
            raise ValueError('invalid shadow projection receipt')
        return receipt

    def commit_wake(self, owner_ids: list[str]) -> int:
        """Reliability experiment commit_wake: tell the serving backend which owners just got a commit.

        One attempt with a short timeout. The wake is a hint; the serving sweep stays the backstop.
        """
        with self._lock:
            if time.monotonic() >= self._refresh_at:
                self._token = self._token_source()
                self._refresh_at = time.monotonic() + 300
            token = self._token
        request = Request(
            self.base_url + '/v2/batch-pipeline/commit-wake',
            data=json.dumps({'stage': self.stage, 'owner_ids': owner_ids}).encode(),
            method='POST',
            headers={'Content-Type': 'application/json', 'Authorization': f'Bearer {token}'},
        )
        try:
            with self._post(request, timeout=COMMIT_WAKE_TIMEOUT_SECONDS) as response:
                raw = response.read(4097)
        except Exception:
            self._refresh_at = 0.0
            raise
        if len(raw) > 4096:
            raise ValueError('bounded commit wake receipt required')
        receipt = json.loads(raw)
        accepted = receipt.get('accepted') if isinstance(receipt, dict) else None
        if not isinstance(accepted, int) or isinstance(accepted, bool) or not 0 <= accepted <= len(owner_ids):
            raise ValueError('invalid commit wake receipt')
        return accepted


def from_env() -> ComputeClient:
    return ComputeClient(
        os.getenv('BATCH_PIPELINE_API_URL', '').strip(),
        os.getenv('BATCH_PIPELINE_WORKER_AUDIENCE', '').strip(),
        os.getenv('OMI_ENV_STAGE', '').strip().lower(),
        admission_url=os.getenv('BATCH_PIPELINE_ADMISSION_API_URL', '').strip(),
    )


def shadow_from_env() -> ComputeClient:
    base = os.getenv('BATCH_PIPELINE_SHADOW_RECOVERY_API_URL', '').strip()
    return ComputeClient(base, base, os.getenv('OMI_ENV_STAGE', '').strip().lower())
