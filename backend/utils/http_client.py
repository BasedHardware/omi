"""Shared httpx.AsyncClient instances for outbound HTTP.

Implements Lane 1 of the 3-lane async architecture (issue #6369):
- Connection pooling per service
- Bounded concurrency via asyncio.Semaphore
- Per-target circuit breakers for webhooks
- Latest-wins dropping for audio-byte-level calls

Lifecycle: clients are lazily created on first use and should be closed
at application shutdown via ``close_all_clients()``.
"""

import asyncio
import codecs
import contextlib
import ipaddress
import logging
import socket
import threading
import time
import zlib
from collections import defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any
from urllib.parse import urlparse

import httpx

try:
    import brotli as _brotli  # type: ignore[import-not-found]
except ImportError:
    try:
        import brotlicffi as _brotli  # type: ignore[import-not-found]
    except ImportError:
        _brotli = None

logger = logging.getLogger(__name__)


WEBHOOK_BODY_CAP = 64 * 1024
TOOL_BODY_CAP = 512 * 1024


class ResponseTooLarge(Exception):
    """The decoded response exceeded the caller's byte budget."""

    def __init__(self, status_code: int | None = None):
        self.status_code = status_code
        super().__init__('Response body exceeded size limit')


def _bounded_headers(headers: dict[str, Any] | None) -> dict[str, Any]:
    merged = dict(headers or {})
    if not any(str(k).lower() == 'accept-encoding' for k in merged):
        merged['Accept-Encoding'] = 'gzip, deflate'
    return merged


def _response_encoding(response: httpx.Response) -> str:
    raw = response.headers.get('content-encoding') or ''
    codings = [part.strip().lower() for part in raw.split(',') if part.strip()]
    codings = [coding for coding in codings if coding != 'identity']
    if not codings:
        return ''
    if len(codings) == 1 and codings[0] in ('gzip', 'x-gzip', 'deflate'):
        return codings[0]
    if len(codings) == 1 and codings[0] == 'br':
        return 'br' if _brotli is not None else ''
    raise httpx.DecodingError(f'Unsupported Content-Encoding: {raw!r}')


def _exceeds_declared_length(response: httpx.Response, limit: int, encoding: str) -> bool:
    req = getattr(response, '_request', None)
    if req is not None and req.method.upper() == 'HEAD':
        return False
    if encoding:
        return False
    raw_length = response.headers.get('content-length')
    if not raw_length:
        return False
    try:
        return int(raw_length) > limit
    except ValueError:
        return False


class _StreamDecompressor:
    """Incremental content-encoding decompressor shared by sync/async bounded reads and text streams."""

    def __init__(self, encoding: str):
        self._mode = encoding
        self._saw_bytes = False
        self._decompressor: Any = None
        if encoding in ('gzip', 'x-gzip'):
            self._decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
        elif encoding == 'deflate':
            self._decompressor = zlib.decompressobj(zlib.MAX_WBITS)
        elif encoding == 'br' and _brotli is not None:
            self._decompressor = _brotli.Decompressor()

    @property
    def is_identity(self) -> bool:
        return self._decompressor is None

    @property
    def has_pending_output(self) -> bool:
        if self._decompressor is None:
            return False
        if self._mode == 'br':
            can_accept = getattr(self._decompressor, 'can_accept_more_data', None)
            return bool(callable(can_accept) and not can_accept())
        return bool(self._decompressor.unconsumed_tail)

    @property
    def unconsumed_tail(self) -> bytes:
        if self._decompressor is None or self._mode == 'br':
            return b''
        return self._decompressor.unconsumed_tail

    def decompress(self, raw_chunk: bytes, max_length: int) -> bytes:
        if self._decompressor is None:
            return raw_chunk
        if self._mode == 'br':
            try:
                decoded = self._decompressor.process(raw_chunk, output_buffer_limit=max_length)
            except TypeError as exc:
                raise httpx.DecodingError('Bounded brotli decompression unsupported by installed library') from exc
            except Exception as exc:
                raise httpx.DecodingError(str(exc)) from exc
            self._saw_bytes = True
            return decoded
        try:
            decoded = self._decompressor.decompress(raw_chunk, max_length)
        except zlib.error as exc:
            if self._mode == 'deflate' and not self._saw_bytes:
                self._decompressor = zlib.decompressobj(-zlib.MAX_WBITS)
                try:
                    decoded = self._decompressor.decompress(raw_chunk, max_length)
                except zlib.error as retry_exc:
                    raise httpx.DecodingError(str(retry_exc)) from retry_exc
            else:
                raise httpx.DecodingError(str(exc)) from exc
        self._saw_bytes = True
        return decoded

    def flush(self) -> bytes:
        if self._decompressor is None:
            return b''
        if self._mode == 'br':
            finish = getattr(self._decompressor, 'finish', None)
            if callable(finish):
                try:
                    return finish() or b''
                except Exception as exc:
                    raise httpx.DecodingError(str(exc)) from exc
            return b''
        try:
            return self._decompressor.flush()
        except zlib.error as exc:
            raise httpx.DecodingError(str(exc)) from exc


class _BoundedBodyDecoder:
    """Decode wire chunks up to `limit` bytes without expanding compression bombs."""

    def __init__(self, encoding: str, limit: int, status_code: int | None = None):
        self._limit = limit
        self._status_code = status_code
        self._body = bytearray()
        self._stream = _StreamDecompressor(encoding)

    def feed(self, raw_chunk: bytes) -> None:
        if not raw_chunk:
            return
        remaining = self._limit - len(self._body)
        if self._stream.is_identity:
            if len(raw_chunk) > remaining:
                raise ResponseTooLarge(self._status_code)
            self._body.extend(raw_chunk)
            return
        decoded = self._stream.decompress(raw_chunk, remaining + 1)
        if len(decoded) > remaining or self._stream.has_pending_output:
            raise ResponseTooLarge(self._status_code)
        self._body.extend(decoded)

    def finish(self) -> bytes:
        if self._stream.has_pending_output:
            raise ResponseTooLarge(self._status_code)
        flushed = self._stream.flush()
        if len(flushed) > self._limit - len(self._body):
            raise ResponseTooLarge(self._status_code)
        self._body.extend(flushed)
        return bytes(self._body)


def _prepare_bounded_read(response: httpx.Response, limit: int) -> tuple[bytes | None, _BoundedBodyDecoder | None]:
    if getattr(response, 'is_stream_consumed', False):
        content = response.content
        if len(content) > limit:
            raise ResponseTooLarge(response.status_code)
        return content, None
    encoding = _response_encoding(response)
    if _exceeds_declared_length(response, limit, encoding):
        raise ResponseTooLarge(response.status_code)
    return None, _BoundedBodyDecoder(encoding, limit, response.status_code)


async def read_bounded(response: httpx.Response, limit: int) -> bytes:
    already_consumed = getattr(response, 'is_stream_consumed', False)
    try:
        cached, decoder = _prepare_bounded_read(response, limit)
        if decoder is None:
            assert cached is not None
            return cached
        async for raw_chunk in response.aiter_raw():
            decoder.feed(raw_chunk)
        return decoder.finish()
    except (ResponseTooLarge, httpx.DecodingError):
        if not already_consumed:
            await response.aclose()
        raise


def read_bounded_sync(response: httpx.Response, limit: int) -> bytes:
    already_consumed = getattr(response, 'is_stream_consumed', False)
    try:
        cached, decoder = _prepare_bounded_read(response, limit)
        if decoder is None:
            assert cached is not None
            return cached
        for raw_chunk in response.iter_raw():
            decoder.feed(raw_chunk)
        return decoder.finish()
    except (ResponseTooLarge, httpx.DecodingError):
        if not already_consumed:
            response.close()
        raise


async def iter_decoded_text(response: httpx.Response, chunk_limit: int = 16 * 1024) -> AsyncIterator[str]:
    """Yield UTF-8 text chunks while bounding compressed stream expansion per step."""
    utf8 = codecs.getincrementaldecoder('utf-8')(errors='replace')
    if getattr(response, 'is_stream_consumed', False):
        text = utf8.decode(response.content, final=True)
        if text:
            yield text
        return
    try:
        encoding = _response_encoding(response)
    except httpx.DecodingError:
        await response.aclose()
        raise
    decompressor = _StreamDecompressor(encoding)
    async for raw_chunk in response.aiter_raw():
        if not raw_chunk:
            continue
        if decompressor.is_identity:
            for start in range(0, len(raw_chunk), chunk_limit):
                yield utf8.decode(raw_chunk[start : start + chunk_limit])
            continue
        pending = raw_chunk
        while pending or decompressor.has_pending_output:
            try:
                decoded = decompressor.decompress(pending, chunk_limit)
            except httpx.DecodingError:
                await response.aclose()
                raise
            if decoded:
                yield utf8.decode(decoded)
            pending = decompressor.unconsumed_tail
            if not pending and decompressor.has_pending_output and not decoded:
                await response.aclose()
                raise httpx.DecodingError('Stalled compressed stream')
    try:
        flushed = decompressor.flush()
    except httpx.DecodingError:
        await response.aclose()
        raise
    if flushed:
        for start in range(0, len(flushed), chunk_limit):
            yield utf8.decode(flushed[start : start + chunk_limit])
    final = utf8.decode(b'', final=True)
    if final:
        yield final


def materialized_response(response: httpx.Response, body: bytes) -> httpx.Response:
    # read_bounded already decoded content encodings. Restore the wire headers only
    # after construction so HTTPX doesn't decompress the body a second time.
    result = httpx.Response(
        response.status_code, content=body, request=response.request, extensions=response.extensions
    )
    result.headers = response.headers
    return result


async def send_bounded(
    client: httpx.AsyncClient, method: str, url: str, *, max_bytes: int, **kwargs: Any
) -> httpx.Response:
    headers = _bounded_headers(kwargs.pop('headers', None))
    async with client.stream(method, url, headers=headers, **kwargs) as response:
        return materialized_response(response, await read_bounded(response, max_bytes))


def send_bounded_sync(client: httpx.Client, method: str, url: str, *, max_bytes: int, **kwargs: Any) -> httpx.Response:
    headers = _bounded_headers(kwargs.pop('headers', None))
    with client.stream(method, url, headers=headers, **kwargs) as response:
        return materialized_response(response, read_bounded_sync(response, max_bytes))


class UnsafeWebhookURLError(Exception):
    """Raised when a developer-configured webhook/callback URL resolves to a
    non-public address (private LAN, loopback, or the 169.254.169.254-style
    cloud metadata range) — blocks SSRF via app webhook_url / setup_completed_url."""


# RFC 6598 carrier-grade NAT shared address space (100.64.0.0/10). Python's
# ipaddress flags neither is_private nor is_reserved for this range, so without
# an explicit check a developer-configured webhook that resolves here would be
# wrongly accepted as "public" — it is not globally reachable and must be
# rejected for SSRF protection.
_CGNAT_NETWORK = ipaddress.ip_network('100.64.0.0/10')


def _is_unsafe_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    mapped = getattr(ip, 'ipv4_mapped', None)
    if mapped is not None:
        ip = mapped
    # 6to4 (2002::/16) and Teredo (2001::/32) embed an IPv4 target; judge that
    # address too instead of relying on the runtime's is_private table.
    embedded = getattr(ip, 'sixtofour', None) or (getattr(ip, 'teredo', None) or (None, None))[1]
    if embedded is not None and _is_unsafe_ip(embedded):
        return True
    if isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NETWORK:
        return True
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local  # covers the 169.254.169.254 cloud metadata address
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def assert_public_http_url(url: str) -> str:
    """Reject webhook/callback URLs that don't point at a public host.

    Returns the first resolved IP address (as a string). Callers that go on
    to make the actual request MUST connect to that exact address (see
    `pin_to_resolved_ip` / `safe_request_target`) rather than letting the
    HTTP client re-resolve the hostname — otherwise a DNS record can be
    swapped between this check and the real connect (DNS rebinding), and
    this validation is worthless.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https'):
        raise UnsafeWebhookURLError(f'Unsupported URL scheme: {parsed.scheme!r}')

    hostname = parsed.hostname
    if not hostname:
        raise UnsafeWebhookURLError('URL has no hostname')

    try:
        addrinfo = socket.getaddrinfo(hostname, None)
    except socket.gaierror as e:
        raise UnsafeWebhookURLError(f'Could not resolve host {hostname!r}: {e}')

    first_safe_ip: str | None = None
    for _family, _type, _proto, _canonname, sockaddr in addrinfo:
        ip = ipaddress.ip_address(sockaddr[0])
        if _is_unsafe_ip(ip):
            raise UnsafeWebhookURLError(f'{hostname!r} resolves to non-public address {ip}')
        if first_safe_ip is None:
            first_safe_ip = str(ip)

    if first_safe_ip is None:
        # getaddrinfo() succeeded but returned zero records — treat like a resolution failure.
        raise UnsafeWebhookURLError(f'Could not resolve host {hostname!r}: no addresses returned')

    return first_safe_ip


def assert_public_http_url_all(url: str) -> list[str]:
    """Return every resolved public IP for `url` in answer order.

    Same validation contract as `assert_public_http_url` — any
    private/loopback/link-local/reserved answer rejects the whole URL — but
    keeps all safe answers so pinned delivery can fall back across them.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https'):
        raise UnsafeWebhookURLError(f'Unsupported URL scheme: {parsed.scheme!r}')

    hostname = parsed.hostname
    if not hostname:
        raise UnsafeWebhookURLError('URL has no hostname')

    try:
        addrinfo = socket.getaddrinfo(hostname, None)
    except socket.gaierror as e:
        raise UnsafeWebhookURLError(f'Could not resolve host {hostname!r}: {e}')

    safe_ips: list[str] = []
    for _family, _type, _proto, _canonname, sockaddr in addrinfo:
        ip = ipaddress.ip_address(sockaddr[0])
        if _is_unsafe_ip(ip):
            raise UnsafeWebhookURLError(f'{hostname!r} resolves to non-public address {ip}')
        text = str(ip)
        if text not in safe_ips:
            safe_ips.append(text)

    if not safe_ips:
        raise UnsafeWebhookURLError(f'Could not resolve host {hostname!r}: no addresses returned')

    return safe_ips


def pin_to_resolved_ip(url: str, resolved_ip: str) -> tuple[str, dict]:
    """Rewrite `url` to connect directly to `resolved_ip` instead of trusting
    a second DNS lookup at connect time. Returns (pinned_url, extra) where
    `extra` carries the `Host` header and TLS `sni_hostname` extension the
    caller must merge into its request so the original hostname is still
    used for virtual-host routing and certificate verification — the
    connection targets the pinned IP, but looks and authenticates exactly
    like a normal request to the original hostname.
    """
    parsed = urlparse(url)
    hostname = parsed.hostname or ''
    host_header = f'[{hostname}]' if ':' in hostname else hostname
    netloc = f'[{resolved_ip}]' if ':' in resolved_ip else resolved_ip
    if parsed.port:
        netloc += f':{parsed.port}'
        host_header += f':{parsed.port}'
    if '@' in parsed.netloc:
        netloc = parsed.netloc.rsplit('@', 1)[0] + '@' + netloc
    pinned_url = parsed._replace(netloc=netloc).geturl()
    extra = {'headers': {'Host': host_header}, 'extensions': {'sni_hostname': hostname}}
    return pinned_url, extra


def safe_request_target(url: str) -> tuple[str, dict]:
    """Validate `url` (see `assert_public_http_url`) and return the
    (pinned_url, extra_kwargs) pair callers should actually request —
    closing the DNS-rebinding gap in one step. Raises UnsafeWebhookURLError
    for anything private/loopback/link-local/reserved/unresolvable."""
    resolved_ip = assert_public_http_url(url)
    return pin_to_resolved_ip(url, resolved_ip)


PINNED_FALLBACK_ERRORS = (httpx.ConnectError, httpx.ConnectTimeout)


async def safe_request_targets_async(url: str) -> list[tuple[str, dict]]:
    """`safe_request_targets` with the blocking DNS lookup off the event loop."""
    from utils.executors import db_executor, run_blocking

    return await run_blocking(db_executor, safe_request_targets, url)


async def pinned_request(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    headers: dict | None = None,
    max_bytes: int | None = None,
    headers_for_attempt: Callable[[], dict] | None = None,
    before_attempt: Callable[[Exception | None], Awaitable[None]] | None = None,
    **kwargs: Any,
) -> httpx.Response:
    """Request a developer-controlled URL (MCP server, chat tool, OAuth endpoint).

    Raises UnsafeWebhookURLError when any resolved address is non-public. Otherwise
    tries each checked address in order (falling through only on connect failures),
    keeping the original Host and TLS SNI; redirects are never followed, since a
    redirect could leave the checked address.
    """
    last_error: Exception | None = None
    for pinned_url, pin in await safe_request_targets_async(url):
        if before_attempt is not None:
            await before_attempt(last_error)
        try:
            options: dict[str, Any] = dict(
                headers={**(headers or {}), **(headers_for_attempt() if headers_for_attempt else {}), **pin['headers']},
                extensions=pin['extensions'],
                follow_redirects=False,
                **kwargs,
            )
            if max_bytes is not None:
                return await send_bounded(client, method, pinned_url, max_bytes=max_bytes, **options)
            return await client.request(method, pinned_url, **options)
        except PINNED_FALLBACK_ERRORS as e:
            last_error = e
    assert last_error is not None  # safe_request_targets never returns an empty list
    raise last_error


@contextlib.asynccontextmanager
async def pinned_stream(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    targets: list[tuple[str, dict]] | None = None,
    *,
    before_attempt: Callable[[Exception | None], Awaitable[None]] | None = None,
):
    """Open a GET stream to a user-supplied URL through the public-address guard,
    trying each checked address in order (see `pinned_request`). `targets` are the
    checked addresses when the caller looked them up itself."""
    last_error: Exception | None = None
    for pinned_url, pin in targets or await safe_request_targets_async(url):
        if before_attempt is not None:
            await before_attempt(last_error)
        cm = client.stream(
            'GET',
            pinned_url,
            headers={**_bounded_headers(headers), **pin['headers']},
            extensions=pin['extensions'],
            follow_redirects=False,
        )
        try:
            stream = await cm.__aenter__()
        except PINNED_FALLBACK_ERRORS as e:
            last_error = e
            continue
        try:
            yield stream
        finally:
            await cm.__aexit__(None, None, None)
        return
    assert last_error is not None  # safe_request_targets never returns an empty list
    raise last_error


def safe_request_targets(url: str) -> list[tuple[str, dict]]:
    """Pin `url` to every safe resolved address, best candidate first.

    Like ``safe_request_target`` but preserves HTTPX's normal fallback across
    public answers: dual-stack or multi-A endpoints should not lose delivery
    just because the first answer is unreachable. Any unsafe answer in the
    full set still rejects the target outright.
    """
    parsed = urlparse(url)
    hostname = parsed.hostname or ''
    addresses = assert_public_http_url_all(url)
    seen: list[str] = []
    targets: list[tuple[str, dict]] = []
    for resolved_ip in addresses:
        if resolved_ip in seen:
            continue
        seen.append(resolved_ip)
        targets.append(pin_to_resolved_ip(url, resolved_ip))
    if not targets:
        raise UnsafeWebhookURLError(f'Could not resolve host {hostname!r}: no usable addresses returned')
    return targets


# ---------------------------------------------------------------------------
# Circuit breaker for webhook targets
# ---------------------------------------------------------------------------

_CIRCUIT_BREAKER_FAILURE_THRESHOLD = 5
_CIRCUIT_BREAKER_RECOVERY_TIMEOUT = 30  # seconds
_CIRCUIT_BREAKER_HALF_OPEN_MAX = 1  # probes allowed in half-open


class WebhookCircuitBreaker:
    """Per-target circuit breaker for outbound webhook HTTP calls.

    States:
      CLOSED  — normal operation, failures counted
      OPEN    — target is down, calls short-circuited
      HALF_OPEN — recovery probe allowed (single request)

    Thread-safe: uses only time.monotonic() and simple int/bool fields with
    no asyncio primitives.  Safe to call from multiple threads / event loops
    (e.g. asyncio.run() in sync FastAPI endpoints, executor threads).
    httpx.AsyncClient instances are likewise thread-safe (httpcore is
    thread-safe), but their pooled connections are not portable across event
    loops, so both they and the semaphores are keyed by loop ID.
    """

    __slots__ = (
        '_failures',
        '_last_failure_time',
        '_last_access_time',
        '_last_probe_time',
        '_state',
        '_half_open_in_flight',
        '_url',
    )

    def __init__(self, url: str):
        self._url = url
        self._failures = 0
        self._last_failure_time = 0.0
        self._last_access_time = time.monotonic()
        self._last_probe_time = 0.0
        self._state = 'closed'
        self._half_open_in_flight = 0

    @property
    def state(self) -> str:
        if self._state == 'open':
            if time.monotonic() - self._last_failure_time >= _CIRCUIT_BREAKER_RECOVERY_TIMEOUT:
                self._state = 'half_open'
                self._half_open_in_flight = 0
        return self._state

    @property
    def last_access_time(self) -> float:
        return self._last_access_time

    def allow_request(self) -> bool:
        self._last_access_time = time.monotonic()
        s = self.state
        if s == 'closed':
            return True
        if s == 'half_open':
            now = time.monotonic()
            if now - self._last_probe_time >= _CIRCUIT_BREAKER_RECOVERY_TIMEOUT:
                self._half_open_in_flight = 0  # a probe that never reported back must not block the target for good
            if self._half_open_in_flight < _CIRCUIT_BREAKER_HALF_OPEN_MAX:
                self._half_open_in_flight += 1
                self._last_probe_time = now
                return True
            return False
        return False  # open

    def release_unused_probe(self) -> None:
        """A local policy check canceled delivery before the endpoint was contacted."""
        if self._state == 'half_open' and self._half_open_in_flight:
            self._half_open_in_flight -= 1

    def record_success(self):
        self._failures = 0
        self._state = 'closed'
        self._half_open_in_flight = 0

    def record_failure(self):
        self._failures += 1
        self._last_failure_time = time.monotonic()
        if self._failures >= _CIRCUIT_BREAKER_FAILURE_THRESHOLD:
            self._state = 'open'
            logger.warning(f'Circuit breaker OPEN for webhook: {self._url[:80]}')


# Global registry of per-target circuit breakers
_webhook_circuit_breakers: dict[str, WebhookCircuitBreaker] = {}
_CIRCUIT_BREAKER_MAX_ENTRIES = 500
_CIRCUIT_BREAKER_IDLE_TTL = 3600  # seconds — evict entries idle for 1 hour


def get_webhook_circuit_breaker(url: str) -> WebhookCircuitBreaker:
    """Get or create a circuit breaker for a webhook target URL.

    Keyed by the URL path (scheme + host + path, without query params) so that
    different webhook endpoints on the same host are isolated from each other.
    Evicts stale entries when the registry grows beyond _CIRCUIT_BREAKER_MAX_ENTRIES.
    """
    try:
        # Strip query params but keep scheme + host + path
        key = url.split('?')[0].split('#')[0]
    except (IndexError, AttributeError):
        key = url
    if key not in _webhook_circuit_breakers:
        if len(_webhook_circuit_breakers) > _CIRCUIT_BREAKER_MAX_ENTRIES:
            _evict_stale_circuit_breakers()
        _webhook_circuit_breakers[key] = WebhookCircuitBreaker(key)
    return _webhook_circuit_breakers[key]


def _evict_stale_circuit_breakers():
    """Remove circuit breaker entries not accessed for longer than _CIRCUIT_BREAKER_IDLE_TTL.

    Uses _last_access_time (updated on every allow_request call) so actively
    used breakers are never evicted, regardless of failure state.
    """
    now = time.monotonic()
    stale_keys = [
        k for k, cb in _webhook_circuit_breakers.items() if now - cb.last_access_time > _CIRCUIT_BREAKER_IDLE_TTL
    ]
    for k in stale_keys:
        del _webhook_circuit_breakers[k]
    if stale_keys:
        logger.info(f'Evicted {len(stale_keys)} stale circuit breakers, {len(_webhook_circuit_breakers)} remaining')


# ---------------------------------------------------------------------------
# Latest-wins tracking for audio byte webhook calls
# ---------------------------------------------------------------------------

_latest_wins_versions: dict[str, int] = defaultdict(int)
_latest_wins_last_seen: dict[str, float] = {}
_LATEST_WINS_MAX_ENTRIES = 10000
_LATEST_WINS_IDLE_TTL = 600  # seconds — evict UIDs idle for 10 minutes


def latest_wins_start(uid: str) -> int:
    """Increment and return the current version for a uid's audio byte call."""
    _latest_wins_versions[uid] += 1
    _latest_wins_last_seen[uid] = time.monotonic()
    if len(_latest_wins_versions) > _LATEST_WINS_MAX_ENTRIES:
        _evict_stale_latest_wins()
    return _latest_wins_versions[uid]


def latest_wins_check(uid: str, version: int) -> bool:
    """Return True if this version is still the latest for the uid."""
    return _latest_wins_versions.get(uid, 0) == version


def _evict_stale_latest_wins():
    """Remove latest-wins entries for UIDs not seen recently."""
    now = time.monotonic()
    stale_uids = [uid for uid, last_seen in _latest_wins_last_seen.items() if now - last_seen > _LATEST_WINS_IDLE_TTL]
    for uid in stale_uids:
        _latest_wins_versions.pop(uid, None)
        _latest_wins_last_seen.pop(uid, None)
    if stale_uids:
        logger.info(f'Evicted {len(stale_uids)} stale latest-wins entries, {len(_latest_wins_versions)} remaining')


# ---------------------------------------------------------------------------
# Semaphores for bounded concurrency per client type
# ---------------------------------------------------------------------------
# Semaphores are event-loop-bound in Python's asyncio. Since sync FastAPI
# endpoints use asyncio.run() which creates a new event loop each call,
# we key semaphores by event loop ID so each loop gets its own instance.
# The main FastAPI event loop (used by async endpoints) shares one set.

_semaphores: dict[tuple[int, str], asyncio.Semaphore] = {}
_SEMAPHORE_CACHE_MAX = 100  # Prune when cache exceeds this size


def _get_semaphore(name: str, limit: int) -> asyncio.Semaphore:
    """Get or create a semaphore for the current event loop.

    Keyed by (loop_id, name) so each event loop gets its own set. This is
    necessary because asyncio.run() in sync FastAPI endpoints creates a
    fresh event loop per call, and semaphores are loop-bound.

    The main FastAPI event loop (used by async endpoints) reuses the same
    loop_id for the lifetime of the process, so its semaphores are stable.
    Entries from short-lived asyncio.run() loops are pruned when the cache
    grows beyond _SEMAPHORE_CACHE_MAX to prevent unbounded growth.
    """
    try:
        loop = asyncio.get_running_loop()
        key = (id(loop), name)
    except RuntimeError:
        # No running loop — create unbound semaphore (will bind on first acquire)
        return asyncio.Semaphore(limit)
    if key not in _semaphores:
        # Prune stale entries from destroyed loops when cache grows large
        if len(_semaphores) > _SEMAPHORE_CACHE_MAX:
            _evict_foreign_loop_semaphores(id(loop))
        _semaphores[key] = asyncio.Semaphore(limit)
    return _semaphores[key]


def _evict_foreign_loop_semaphores(live_loop_id: int) -> None:
    """Drop semaphores belonging to loops other than the one running now.

    Mirrors _evict_stale_circuit_breakers / _evict_stale_latest_wins: remove only what is
    stale. A blanket clear() also dropped the running loop's own entry, so the next caller
    got a fresh Semaphore while in-flight tasks still held permits on the old one — briefly
    allowing twice the concurrency the limit exists to cap.
    """
    for key in [k for k in _semaphores if k[0] != live_loop_id]:
        del _semaphores[key]


def get_webhook_semaphore() -> asyncio.Semaphore:
    return _get_semaphore('webhook', 64)


def get_chat_tool_semaphore() -> asyncio.Semaphore:
    """Dedicated semaphore for 120s chat tool calls so they cannot starve 1Hz webhooks."""
    return _get_semaphore('chat_tool', 32)


def get_maps_semaphore() -> asyncio.Semaphore:
    return _get_semaphore('maps', 8)


def get_auth_semaphore() -> asyncio.Semaphore:
    return _get_semaphore('auth', 20)


def get_messaging_media_semaphore() -> asyncio.Semaphore:
    """Bound downloaded buffers and media preparation per serving event loop."""
    return _get_semaphore('messaging_media', 8)


def get_stt_semaphore() -> asyncio.Semaphore:
    return _get_semaphore('stt', 8)


def get_stt_aux_semaphore() -> asyncio.Semaphore:
    """Dedicated semaphore for background VAD & speaker-embedding calls, isolated from live streaming STT."""
    return _get_semaphore('stt_aux', 16)


# Batch provider-STT vendor calls (Velma batch POST, Soniox async submit+poll). Above the
# backend-integration request concurrency (40) so the socket pool, not this bound, never
# serializes awaited calls; Cloud Tasks queue concurrency is the real throttle.
BATCH_VENDOR_CONCURRENCY = 64


def get_batch_vendor_semaphore() -> asyncio.Semaphore:
    return _get_semaphore('batch_vendor', BATCH_VENDOR_CONCURRENCY)


def get_stt_proxy_semaphore() -> asyncio.Semaphore:
    return _get_semaphore('stt_proxy', 4)


def get_stt_probe_semaphore() -> asyncio.Semaphore:
    return _get_semaphore('stt_probe', 4)


def get_tts_semaphore() -> asyncio.Semaphore:
    return _get_semaphore('tts', 32)


def get_llm_gateway_semaphore() -> asyncio.Semaphore:
    return _get_semaphore('llm_gateway', 24)


def get_desktop_gemini_semaphore() -> asyncio.Semaphore:
    """Bound concurrent desktop Gemini calls per event loop.

    The proxy accepts large multimodal bodies, so an upstream stall must not be
    allowed to turn every request into a new socket and an unbounded in-memory
    body. The client pool uses the same limit below.
    """
    return _get_semaphore('desktop_gemini', 32)


# ---------------------------------------------------------------------------
# Shared httpx.AsyncClient instances
# ---------------------------------------------------------------------------

_clients: dict[int, tuple[asyncio.AbstractEventLoop, dict[str, httpx.AsyncClient]]] = {}
_loopless_clients: dict[str, httpx.AsyncClient] = {}


def _get_client(name: str, factory: Callable[[], httpx.AsyncClient]) -> httpx.AsyncClient:
    """Get or create a shared client owned by the current event loop.

    Clients are per-loop for the same reason as `_get_semaphore`: a pooled
    keep-alive connection belongs to the event loop that opened it. Sync
    FastAPI endpoints run `asyncio.run()`, which closes its loop on return, so
    a process-wide client ends up holding connections whose loop is gone. The
    next request on a live loop makes the pool discard one, and closing it
    calls `write_eof()` on a freed uvloop handle — `RuntimeError: unable to
    perform operation on <TCPTransport closed=True ...>; the handler is
    closed`, which httpcore re-raises at the caller. In prod that surfaced as
    intermittent HTTP 500s on `/v1/apps/enable` and dropped app-integration
    webhook deliveries (~270/day).

    A finished loop's entry is dropped when the next loop appears — its
    clients cannot be closed (that is the same dead-handle error) and its
    sockets went down with the loop. Each entry keeps the loop itself, both to
    recognise that moment and so no two live entries can share an id.

    The main FastAPI event loop keeps one stable entry, so async callers — the
    hot paths — reuse their pool exactly as before.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        # No running loop: configuration inspection, not requests.
        by_name = _loopless_clients
    else:
        entry = _clients.get(id(loop))
        if entry is None or entry[0] is not loop:
            for cached_id, (cached_loop, _) in list(_clients.items()):
                if cached_loop.is_closed():
                    del _clients[cached_id]
                    for key in [k for k in _pinned_keepalive_last_used if k[0] == cached_id]:
                        del _pinned_keepalive_last_used[key]
            entry = (loop, {})
            _clients[id(loop)] = entry
        by_name = entry[1]
    client = by_name.get(name)
    if client is None:
        client = factory()
        by_name[name] = client
    return client


def _connection_limits(*, max_connections: int, max_keepalive_connections: int) -> httpx.Limits:
    return httpx.Limits(
        max_connections=max_connections,
        max_keepalive_connections=max_keepalive_connections,
    )


def get_webhook_client() -> httpx.AsyncClient:
    """Return a shared async HTTP client for webhook delivery.

    Uses aggressive connect timeout (2s) and 30s read timeout to match
    the previous per-call timeout=30 that partner webhooks relied on.
    """
    return _get_client(
        'webhook',
        lambda: httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=2.0),
            limits=_connection_limits(max_connections=64, max_keepalive_connections=16),
            trust_env=False,
        ),
    )


def get_pinned_delivery_client() -> httpx.AsyncClient:
    """Return the client used only for pinned webhook deliveries.

    Pinned URLs connect by resolved IP while presenting another hostname, so a
    pooled connection could be reused across hostnames and skip TLS
    verification of the next pinned target. Keep-alive is therefore disabled
    here; every other caller (including other webhook consumers such as the
    web-search gateway) keeps the pooled ``webhook`` client above and must not
    pay a TLS handshake per request.
    """
    return _get_client(
        'webhook_pinned',
        lambda: httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=2.0),
            limits=_connection_limits(max_connections=64, max_keepalive_connections=0),
            trust_env=False,
        ),
    )


_PINNED_KEEPALIVE_PREFIX = 'webhook_pinned_host:'
_PINNED_KEEPALIVE_MAX_HOSTS = 64
_PINNED_KEEPALIVE_IDLE_TTL = 90.0  # > keepalive_expiry (30s) + read timeout (30s)
_pinned_keepalive_last_used: dict[tuple[int, str], float] = {}


def get_pinned_keepalive_client(hostname: str) -> httpx.AsyncClient:
    """Return a hostname-scoped pooled client for high-frequency pinned webhooks.

    Scoping each pool to one verified TLS SNI hostname restores TCP/TLS keep-alive
    for 1Hz realtime audio/transcript webhooks while making cross-host TLS socket
    reuse structurally impossible even when two apps share an edge IP.
    """
    host = (hostname or '').strip().lower()
    if not host:
        return get_pinned_delivery_client()
    try:
        loop_id = id(asyncio.get_running_loop())
    except RuntimeError:
        return get_pinned_delivery_client()

    client_key = f'{_PINNED_KEEPALIVE_PREFIX}{host}'
    now = time.monotonic()
    entry = _clients.get(loop_id)
    by_name = entry[1] if entry is not None else {}

    if client_key not in by_name:
        host_keys = [k for k in by_name if k.startswith(_PINNED_KEEPALIVE_PREFIX)]
        if len(host_keys) >= _PINNED_KEEPALIVE_MAX_HOSTS:
            for stale_key in host_keys:
                if now - _pinned_keepalive_last_used.get((loop_id, stale_key), 0.0) > _PINNED_KEEPALIVE_IDLE_TTL:
                    by_name.pop(stale_key, None)
                    _pinned_keepalive_last_used.pop((loop_id, stale_key), None)
            host_keys = [k for k in by_name if k.startswith(_PINNED_KEEPALIVE_PREFIX)]
            if len(host_keys) >= _PINNED_KEEPALIVE_MAX_HOSTS:
                return get_pinned_delivery_client()

    _pinned_keepalive_last_used[(loop_id, client_key)] = now
    return _get_client(
        client_key,
        lambda: httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=2.0),
            limits=httpx.Limits(max_connections=16, max_keepalive_connections=8, keepalive_expiry=30.0),
            trust_env=False,
        ),
    )


def get_page_reader_client() -> httpx.AsyncClient:
    """Return the client for pages a person asks the chat to read, always through
    `pinned_stream`. No keep-alive, for the reason in `get_pinned_delivery_client`."""
    return _get_client(
        'page_reader',
        lambda: httpx.AsyncClient(
            timeout=httpx.Timeout(15.0, connect=5.0),
            limits=_connection_limits(max_connections=16, max_keepalive_connections=0),
            trust_env=False,
        ),
    )


def get_maps_client() -> httpx.AsyncClient:
    """Return a shared async HTTP client for Google Maps geocoding."""
    return _get_client(
        'maps',
        lambda: httpx.AsyncClient(
            timeout=httpx.Timeout(10.0, connect=2.0),
            limits=_connection_limits(max_connections=8, max_keepalive_connections=4),
        ),
    )


def get_auth_client() -> httpx.AsyncClient:
    """Return a shared async HTTP client for OAuth/auth token exchanges.

    Keep-alive is disabled (`max_keepalive_connections=0`) for the same reason
    as `get_tts_client()`: in Cloud Run we observed stale keep-alive sockets
    being reused after the remote (Google/Apple/Firebase token endpoints) or an
    intermediate NAT silently dropped them, raising asyncio's "handler is
    closed" RuntimeError mid-request. That surfaced as intermittent HTTP 500s
    on `/v1/auth/callback/{google,apple}` and `/v1/auth/token`, breaking both
    Sign in with Google and Sign in with Apple (both providers share this
    client). Auth token-exchange volume is low, so paying a TLS handshake per
    request is a fine trade for eliminating the stale-socket failures.
    """
    return _get_client(
        'auth',
        lambda: httpx.AsyncClient(
            timeout=httpx.Timeout(10.0, connect=2.0),
            limits=_connection_limits(max_connections=20, max_keepalive_connections=0),
        ),
    )


def get_stt_client() -> httpx.AsyncClient:
    """Return a shared async HTTP client for STT/ML services."""
    return _get_client(
        'stt',
        lambda: httpx.AsyncClient(
            timeout=httpx.Timeout(connect=5.0, read=60.0, write=30.0, pool=5.0),
            limits=_connection_limits(max_connections=8, max_keepalive_connections=4),
        ),
    )


def get_stt_aux_client() -> httpx.AsyncClient:
    """Return a dedicated async HTTP client for background VAD & speaker-embedding calls."""
    return _get_client(
        'stt_aux',
        lambda: httpx.AsyncClient(
            timeout=httpx.Timeout(connect=5.0, read=60.0, write=30.0, pool=5.0),
            limits=_connection_limits(max_connections=16, max_keepalive_connections=8),
        ),
    )


_sync_clients_lock = threading.Lock()
_stt_sync_client: httpx.Client | None = None


def get_stt_sync_client() -> httpx.Client:
    """Return a process-wide pooled sync HTTP client for blocking STT/embedding helpers."""
    global _stt_sync_client
    client = _stt_sync_client
    if client is not None and not client.is_closed:
        return client
    with _sync_clients_lock:
        if _stt_sync_client is None or _stt_sync_client.is_closed:
            _stt_sync_client = httpx.Client(
                timeout=httpx.Timeout(connect=5.0, read=60.0, write=30.0, pool=5.0),
                limits=_connection_limits(max_connections=16, max_keepalive_connections=8),
            )
        return _stt_sync_client


def get_batch_vendor_client() -> httpx.AsyncClient:
    """Shared async client for batch provider-STT vendor calls, isolated from listen's STT pool.

    A Velma batch POST holds its socket for the whole transcription (the API is synchronous),
    so it must never borrow the 8-connection pool latency-sensitive listen callers share.
    """
    return _get_client(
        'batch_vendor',
        lambda: httpx.AsyncClient(
            timeout=httpx.Timeout(300.0, connect=10.0),
            limits=_connection_limits(max_connections=BATCH_VENDOR_CONCURRENCY, max_keepalive_connections=16),
        ),
    )


def get_stt_proxy_client() -> httpx.AsyncClient:
    """Return a shared async HTTP client for the client-facing STT proxy route.

    Isolated from `get_stt_client()` on purpose: proxy uploads can hold a
    connection for minutes each, and the listen pipeline's latency-sensitive
    internal callers (VAD, speaker embedding, speech profile) share that pool
    without a semaphore — bulk user traffic must never starve them.

    Keep-alive is disabled for the same reason as `get_auth_client()` /
    `get_tts_client()`: volume is low and idle gaps are long, so a silently
    dropped keep-alive socket would surface as a RuntimeError (500) instead
    of a clean 502. A TLS handshake per request is noise next to GPU
    transcription time.
    """
    return _get_client(
        'stt_proxy',
        lambda: httpx.AsyncClient(
            timeout=httpx.Timeout(300.0, connect=5.0),
            limits=_connection_limits(max_connections=4, max_keepalive_connections=0),
        ),
    )


def get_tts_client() -> httpx.AsyncClient:
    """Return a shared async HTTP client for Gemini/legacy TTS streaming.

    Keep-alive is disabled (`max_keepalive_connections=0`) because in Cloud
    Run we observed stale keep-alive sockets being reused after the remote
    or an intermediate NAT silently dropped them, raising asyncio's
    "handler is closed" error and returning 502 to the client. TTS
    volume is low enough that paying a TLS handshake per request is fine,
    and the correctness win is worth it.
    """
    return _get_client(
        'tts',
        lambda: httpx.AsyncClient(
            timeout=httpx.Timeout(60.0, connect=5.0),
            limits=_connection_limits(max_connections=32, max_keepalive_connections=0),
        ),
    )


def get_web_fetch_client() -> httpx.AsyncClient:
    """Return a shared async HTTP client for fixed external sites (GitHub releases).

    Isolated from the webhook pool so slow external replies don't compete with
    partner webhook delivery slots. A user-supplied URL goes through `pinned_stream`.
    """
    return _get_client(
        'web_fetch',
        lambda: httpx.AsyncClient(
            timeout=httpx.Timeout(15.0, connect=5.0),
            limits=_connection_limits(max_connections=16, max_keepalive_connections=4),
        ),
    )


def get_llm_gateway_client() -> httpx.AsyncClient:
    """Return the shared async client for the internal LLM gateway."""
    return _get_client(
        'llm_gateway',
        lambda: httpx.AsyncClient(
            timeout=httpx.Timeout(20.0, connect=3.0),
            limits=_connection_limits(max_connections=24, max_keepalive_connections=12),
        ),
    )


def get_desktop_gemini_client() -> httpx.AsyncClient:
    """Return the pooled client for non-streaming desktop Gemini requests.

    ``read`` is the upstream idle/first-byte bound. The proxy owns a separate
    absolute logical deadline so these per-phase limits cannot accumulate into
    another multi-minute request.
    """
    return _get_client(
        'desktop_gemini',
        lambda: httpx.AsyncClient(
            timeout=httpx.Timeout(connect=10.0, read=70.0, write=15.0, pool=5.0),
            limits=_connection_limits(max_connections=32, max_keepalive_connections=16),
        ),
    )


def get_desktop_gemini_stream_client() -> httpx.AsyncClient:
    """Return the pooled client for streaming desktop Gemini requests.

    A 30-second read timeout is an idle-gap bound, not a total stream duration.
    Long healthy SSE responses remain valid while silent upstream sockets are
    released promptly.
    """
    return _get_client(
        'desktop_gemini_stream',
        lambda: httpx.AsyncClient(
            timeout=httpx.Timeout(connect=10.0, read=30.0, write=15.0, pool=5.0),
            limits=_connection_limits(max_connections=32, max_keepalive_connections=16),
        ),
    )


async def close_all_clients():
    """Close all shared HTTP clients. Call at app shutdown.

    Only this loop's clients can be closed: another loop's connections are
    already gone with it, and awaiting aclose() on them raises the dead-handle
    RuntimeError described in `_get_client`.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    _, own_clients = _clients.pop(id(loop), (None, {})) if loop is not None else (None, {})
    for client in own_clients.values():
        try:
            await client.aclose()
        except Exception as e:
            logger.warning(f"Error closing HTTP client: {e}")
    _clients.clear()
    _loopless_clients.clear()
    _pinned_keepalive_last_used.clear()
    global _stt_sync_client
    with _sync_clients_lock:
        sync_client = _stt_sync_client
        _stt_sync_client = None
    if sync_client is not None:
        try:
            sync_client.close()
        except Exception as e:
            logger.warning(f"Error closing sync STT HTTP client: {e}")
    # Reset stateful registries
    _semaphores.clear()
    _webhook_circuit_breakers.clear()
    _latest_wins_versions.clear()
    _latest_wins_last_seen.clear()
