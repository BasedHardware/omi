"""The loopback provider stub: serves `given.providers` and logs every outbound call.

A call that matches no row gets a 599 and is recorded as unmatched, which fails the case:
there is no default response on either side of the harness.
"""

from __future__ import annotations

import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from .snapshot import compact, sha256_hex

# Base-URL variables the backend's provider clients read. Every one is pointed at the stub
# before the app is imported, so a provider call can only land here or on the network guard.
PROVIDER_BASE_URL_ENV = (
    'OPENAI_BASE_URL',
    'OPENAI_API_BASE',
    'ANTHROPIC_BASE_URL',
    'OPENROUTER_BASE_URL',
    'OMI_LLM_GATEWAY_URL',
)


def redirect_github_api(stub_url: str) -> None:
    """Route the hard-coded provider API origins to the loopback stub, retaining path and query."""
    import httpx

    target = httpx.URL(stub_url)

    def aim(request: 'httpx.Request') -> None:
        if request.url.host in {'api.github.com', 'api.clickup.com', 'app.asana.com', 'todoist.com', 'api.todoist.com', 'tasks.googleapis.com', 'oauth2.googleapis.com'}:
            request.url = request.url.copy_with(scheme='http', host=target.host, port=target.port)

    sync_send, async_send = httpx.HTTPTransport.handle_request, httpx.AsyncHTTPTransport.handle_async_request

    def handle_request(self, request):
        aim(request)
        return sync_send(self, request)

    async def handle_async_request(self, request):
        aim(request)
        return await async_send(self, request)

    httpx.HTTPTransport.handle_request = handle_request
    httpx.AsyncHTTPTransport.handle_async_request = handle_async_request


def redirect_twilio_api(stub_url: str) -> None:
    from twilio.http.http_client import TwilioHttpClient

    target = urlsplit(stub_url)
    send = TwilioHttpClient.request

    def request(self, method, url, *args, **kwargs):
        source = urlsplit(url)
        if source.hostname == 'api.twilio.com':
            url = urlunsplit((target.scheme, target.netloc, source.path, source.query, ''))
        return send(self, method, url, *args, **kwargs)

    TwilioHttpClient.request = request


def body_digest(raw: bytes) -> str:
    """sha256 of the body's compact canonical JSON, or of the raw bytes when it is not JSON."""
    try:
        return sha256_hex(compact(json.loads(raw)))
    except ValueError:
        return sha256_hex(raw)


def prompt_bytes(raw: bytes) -> int:
    """UTF-8 bytes of every string value in a JSON request body: countable without a tokenizer."""
    try:
        value = json.loads(raw)
    except ValueError:
        return len(raw)

    def walk(node: Any) -> int:
        if isinstance(node, str):
            return len(node.encode('utf-8'))
        if isinstance(node, dict):
            return sum(walk(child) for child in node.values())
        if isinstance(node, list):
            return sum(walk(child) for child in node)
        return 0

    return walk(value)


class ProviderStub:
    def __init__(self, rows: list[dict]):
        self.rows = rows
        self.calls: list[dict] = []
        self.unmatched: list[dict] = []
        self.prompt_bytes = 0
        self._lock = threading.Lock()
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def _serve(self):
                length = int(self.headers.get('content-length') or 0)
                raw = self.rfile.read(length) if length else b''
                path, _, query = self.path.partition('?')
                status, payload = stub.answer(self.command, path, raw, tuple(parse_qsl(query, keep_blank_values=True)))
                if path == '/api/v2/data/llms/models' and self.headers.get('x-api-key') != 'fixture-model-key':
                    stub.unmatched.append({'method': self.command, 'path': path})
                data = payload if isinstance(payload, bytes) else json.dumps(payload).encode('utf-8')
                self.send_response(status)
                self.send_header('content-type', 'application/json')
                self.send_header('content-length', str(len(data)))
                if path.endswith('.unavailable') and status == 200:
                    # Download replaces the metadata the Storage client just loaded.
                    generation = dict(parse_qsl(query)).get('ifGenerationMatch')
                    if generation:
                        self.send_header('x-goog-generation', generation)
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _serve

            def log_message(self, *args):  # the call log is the record; no access log
                del args

        self._server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self._server.server_address[1]}'
        self._thread = threading.Thread(target=self._server.serve_forever, name='parity-provider-stub', daemon=True)
        self._thread.start()

    def answer(self, method: str, path: str, raw: bytes, query: tuple[tuple[str, str], ...] = ()) -> tuple[int, Any]:
        text = raw.decode('utf-8', errors='replace')
        with self._lock:
            for row in self.rows:
                match = row.get('match', {})
                if match.get('path') not in (None, '', path):
                    continue
                if match.get('method') not in (None, '', method):
                    continue
                if not all(needle in text for needle in match.get('body_contains', [])):
                    continue
                if not all(
                    (name, value) in query
                    for field in ('query', 'query_contains')
                    for name, value in (match.get(field) or {}).items()
                ):
                    continue
                lane = row['lane']
                if lane.startswith('diagnostics.'):
                    # A Storage multipart boundary varies per request. Keep the actual name and bytes.
                    import email
                    import email.policy

                    boundary = raw.split(b'\r\n', 1)[0][2:]
                    header = b'Content-Type: multipart/related; boundary="' + boundary + b'"\r\n\r\n'
                    meta, data = email.message_from_bytes(header + raw, policy=email.policy.default).iter_parts()
                    path = json.loads(meta.get_payload(decode=True))['name']
                    digest = sha256_hex(data.get_payload(decode=True))
                else:
                    digest = body_digest(raw)
                self.calls.append({'lane': lane, 'method': method, 'path': path, 'body_sha256': digest})
                if lane == 'audio.task':
                    task = json.loads(raw)['task']
                    http = task['httpRequest']
                    http['body'] = json.loads(base64.b64decode(http['body']))
                    self.calls[-1]['task'] = task
                if lane.startswith('llm.'):
                    self.prompt_bytes += prompt_bytes(raw)
                respond = row.get('respond', {})
                if respond.get('base64'):
                    return int(respond.get('status', 200)), base64.b64decode(respond['base64'], validate=True)
                return int(respond.get('status', 200)), respond.get('json', {})
            self.unmatched.append({'method': method, 'path': path})
        return 599, {'error': 'parity: no given.providers row matches this call'}

    def llm_calls(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for call in self.calls:
            if call['lane'].startswith('llm.'):
                counts[call['lane']] = counts.get(call['lane'], 0) + 1
        return counts

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
