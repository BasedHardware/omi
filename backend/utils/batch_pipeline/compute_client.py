"""Small OIDC spend-admission client for the GPU image; no legacy dependencies."""

import http.client
import json
import math
import os
import threading
import time
from urllib.parse import urlsplit
from urllib.request import Request
from urllib.error import URLError

import urllib3
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.id_token import fetch_id_token

from utils.batch_pipeline.contracts import LeasedWork

# The server deadline this worker asks for, and the HTTP timeout that covers it
# with transport headroom. A server that predates the header keeps its own 4s.
ADMISSION_DEADLINE_SECONDS = 8.0
AUTHORIZE_TIMEOUT_SECONDS = 9
COMMIT_WAKE_TIMEOUT_SECONDS = 3


class InvalidReceipt(ValueError):
    """The authority replied, but did not supply a usable fenced receipt."""


def failure_outcome(error):
    if isinstance(error, (TimeoutError, urllib3.exceptions.TimeoutError)) or (
        isinstance(error, URLError) and isinstance(error.reason, TimeoutError)
    ):
        return 'timeout'
    return 'invalid_receipt' if isinstance(error, InvalidReceipt) else 'transport'


def _is_stale_socket_error(error: BaseException) -> bool:
    if isinstance(error, urllib3.exceptions.NewConnectionError):
        return True
    if not isinstance(error, urllib3.exceptions.ProtocolError):
        return False
    return any(
        isinstance(arg, (http.client.RemoteDisconnected, ConnectionResetError, BrokenPipeError)) for arg in error.args
    )


class ComputeClient:
    def __init__(self, base_url: str, audience: str, stage: str, *, token=None, send=None):
        parsed = urlsplit(base_url)
        if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.query or parsed.fragment:
            raise ValueError('explicit HTTPS batch service URL required')
        if not audience or stage not in {'prod', 'dev'}:
            raise ValueError('explicit worker audience and runtime stage required')
        self.url = base_url.rstrip('/') + '/v2/batch-pipeline/authorize-compute'
        self.base_url = base_url.rstrip('/')
        self.audience, self.stage = audience, stage
        self._token_source = token or (lambda: fetch_id_token(GoogleRequest(), audience))
        # One thread-safe connection pool per worker authority. Never replay a POST.
        self._pool = urllib3.PoolManager(maxsize=8, retries=False)
        self._send = send
        self._token, self._refresh_at = '', 0.0
        self._lock = threading.Lock()

    def _post(self, request, *, timeout, retry_stale_socket: bool = False):
        if self._send is not None:
            return self._send(request, timeout=timeout)
        for attempt in range(2 if retry_stale_socket else 1):
            try:
                response = self._pool.request(
                    'POST',
                    request.full_url,
                    body=request.data,
                    headers=dict(request.header_items()),
                    timeout=timeout,
                    redirect=False,
                    preload_content=False,
                    decode_content=False,
                )
            except urllib3.exceptions.HTTPError as error:
                self._pool.clear()
                if retry_stale_socket and attempt == 0 and _is_stale_socket_error(error):
                    continue
                raise
            if response.status != 200:
                response.close()
                raise OSError(f'compute HTTP {response.status}')
            return response

    def __call__(self, leases: list[LeasedWork]) -> dict:
        with self._lock:
            if time.monotonic() >= self._refresh_at:
                self._token = self._token_source()
                self._refresh_at = time.monotonic() + 300
            token = self._token
        body = {
            'stage': self.stage,
            'leases': [{'segment_id': lease.item.segment_id, 'token': lease.token} for lease in leases],
        }
        request = Request(
            self.url,
            data=json.dumps(body).encode(),
            method='POST',
            headers={
                'Content-Type': 'application/json',
                'Authorization': f'Bearer {token}',
                'X-Omi-Admission-Seconds': str(ADMISSION_DEADLINE_SECONDS),
            },
        )
        try:
            with self._post(request, timeout=AUTHORIZE_TIMEOUT_SECONDS, retry_stale_socket=True) as response:
                raw = response.read(65537)
            if len(raw) > 65536:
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
            return result
        except Exception:
            self._refresh_at = 0.0
            raise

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
        if type(accepted) is not int or not 0 <= accepted <= len(owner_ids):
            raise ValueError('invalid commit wake receipt')
        return accepted


def from_env() -> ComputeClient:
    return ComputeClient(
        os.getenv('BATCH_PIPELINE_API_URL', '').strip(),
        os.getenv('BATCH_PIPELINE_WORKER_AUDIENCE', '').strip(),
        os.getenv('OMI_ENV_STAGE', '').strip().lower(),
    )


def shadow_from_env() -> ComputeClient:
    base = os.getenv('BATCH_PIPELINE_SHADOW_RECOVERY_API_URL', '').strip()
    return ComputeClient(base, base, os.getenv('OMI_ENV_STAGE', '').strip().lower())
