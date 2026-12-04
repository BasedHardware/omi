"""Local HTTP provider responses shared by the Python and Go replay drivers."""

from contextlib import contextmanager
from functools import lru_cache
from hashlib import sha256
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
from secrets import token_bytes
import socket
from threading import Lock, Thread
from unittest.mock import patch
from urllib.parse import urlsplit

import tiktoken

from llm_gateway.idempotency_request import CredentialSource, canonical_request, parse_forwarded_byok_headers

_IDEMPOTENCY_KEY = re.compile(r'[A-Za-z0-9._:-]{1,128}')


@lru_cache(maxsize=1)
def _encoding():
    return tiktoken.get_encoding('cl100k_base')


def _tokens(text):
    return len(_encoding().encode_ordinary(text))


def _message_tokens(message):
    content = message.get('content')
    if isinstance(content, list):
        if any(part.get('type') != 'text' for part in content):
            raise ValueError('unsupported replay message content')
        content = ''.join(part['text'] for part in content)
    count = _tokens(content or '')
    if message.get('tool_calls'):
        count += _tokens(json.dumps(message['tool_calls'], ensure_ascii=False, sort_keys=True))
    return count


def _embeddings(values):
    if isinstance(values, str):
        values = [values]
    if values and all(type(value) is int for value in values):
        values = [values]
    return values, sum(_tokens(value) if isinstance(value, str) else len(value) for value in values)


def _record_tokens(state, feature, prompt, completion, *, embedding=False):
    # Store usage only. Never retain prompt contents in the replay report.
    calls = vars(state).setdefault('replay_token_calls', [])
    calls.append({'feature': feature, 'input': prompt, 'output': completion, 'embedding': embedding})


def response(state, feature):
    defaults = {
        'conv-structure': state.notes,
        'memory-l1': {
            'items': [
                {'text': text, 'archive_class': 'general', 'evidence_quotes': [text], 'confidence': 'high'}
                for text in state.memories
            ]
        },
        'conv-discard': {'discard': False},
        'conv-folder': {'folder_id': 'replay-folder', 'confidence': 0.95, 'reasoning': 'Synthetic planning'},
        'conv-app-result': 'Synthetic app summary.',
        'memory-l2': {'decisions': []},
        'memories': {'memories': []},
        'chat-extraction': {'people': [], 'topics': [], 'entities': [], 'dates': []},
        'goals': [{'goal_id': 'replay-goal', 'found': True, 'value': 2, 'reasoning': 'Two agendas reviewed.'}],
    }
    return state.case.get('responses', {}).get(feature, defaults.get(feature))


@contextmanager
def provider_server():
    fingerprint_secret = token_bytes(32)
    operations_route = '/v1/chat/completions/operations'
    operations_v2_route = '/v1/chat/completions/operations-v2'
    keyed_routes = {operations_route, operations_v2_route}
    gateway_routes = keyed_routes | {'/v1/chat/completions', '/v1/embeddings'}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, _format, *_args):
            pass

        def _reply(self, status, result, key=None):
            raw = json.dumps(result).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            if key:
                self.send_header('X-Omi-Idempotency-Key', key.replace('\r', '').replace('\n', ''))
            self.end_headers()
            self.wfile.write(raw)

        def _gateway(self, body=None):
            status, headers, raw = self.server.gateway.forward(self.command, self.path, self.headers, body)
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _operation_key(self, route, key):
            if route == operations_route:
                return key
            owner = self.headers.get('X-Omi-User-Uid')
            if (
                self.headers.get('Authorization') != 'Bearer replay-only'
                or not owner
                or owner != getattr(self.server.state, "uid", None)
                or self.headers.get('X-Omi-Request-Id') != key
            ):
                return None
            return (route, owner, key)

        def do_GET(self):
            route, _, key = urlsplit(self.path).path.rpartition('/')
            if route in keyed_routes:
                if self.server.gateway:
                    self._gateway()
                    return
                if _IDEMPOTENCY_KEY.fullmatch(key):
                    operation_key = self._operation_key(route, key)
                    if operation_key is None:
                        self._reply(403, {})
                        return
                    with self.server.operation_lock:
                        saved = self.server.operations.get(operation_key)
                    if saved is not None:
                        self._reply(200, saved[1], key)
                        return
            self._reply(404, {'error': {'code': 'idempotency_not_found'}})

        def do_POST(self):
            key = None
            try:
                path = urlsplit(self.path).path
                raw = self.rfile.read(int(self.headers['Content-Length']))
                if self.server.gateway and path in gateway_routes:
                    self._gateway(raw)
                    return
                request_key = self.headers.get('Idempotency-Key')
                if path == '/v1/chat/completions' and request_key is not None:
                    self._reply(400, {'error': {'code': 'idempotency_operations_route_required'}})
                    return
                body = json.loads(raw)
                if path == '/internal/finalization/sync-reference' and self.server.reference is not None:
                    response_status, result = self.server.reference(body, self.headers)
                    self._reply(response_status, result)
                    return
                if path in keyed_routes:
                    key = request_key
                    if not key or not _IDEMPOTENCY_KEY.fullmatch(key):
                        raise ValueError('invalid replay operation identity')
                    operation_key = self._operation_key(path, key)
                    if operation_key is None:
                        self._reply(403, {})
                        return
                    forwarded = parse_forwarded_byok_headers(self.headers)
                    source = CredentialSource.SERVICE_FORWARDED_BYOK if forwarded else CredentialSource.OMI_MANAGED
                    canonical = canonical_request(body, source.value, forwarded)
                    fingerprint = hmac.digest(fingerprint_secret, canonical, 'sha256')
                    with self.server.operation_lock:
                        if operation_key not in self.server.operations:
                            result = self.server.dispatch('/v1/chat/completions', body, self.headers)
                            self.server.operations[operation_key] = fingerprint, result
                        committed_fingerprint, result = self.server.operations[operation_key]
                    if not hmac.compare_digest(fingerprint, committed_fingerprint):
                        self._reply(409, {'error': {'code': 'idempotency_conflict'}})
                        return
                else:
                    result = self.server.dispatch(path, body, self.headers)
                status = 200
                if path.startswith('/receive/') and path == f"/receive/{self.server.state.case.get('unavailable_app')}":
                    status = 503
            except Exception as error:
                self.server.errors.append(type(error).__name__)
                result, status = {'error': {'message': 'unknown replay provider request'}}, 400
            self._reply(status, result, key if status == 200 else None)

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        server.errors = []
        server.operations = {}
        server.operation_lock = Lock()
        server.reference = None
        server.gateway = None

        def dispatch(path, body, headers):
            state = server.state
            if path.startswith('/upstream/') and server.gateway:
                body = server.gateway.upstream_body(body, headers)
                path = path.removeprefix('/upstream')
            if path.startswith('/receive/'):
                key = headers.get('X-Omi-Idempotency-Key') or headers.get('Idempotency-Key')
                state.webhook(path.removeprefix('/receive/'), key, body)
                return {}
            if path == '/v1/embeddings':
                feature = body['model'].removeprefix('omi:auto:')
                values, prompt = _embeddings(body['input'])
                state.record_embedding_request(values)
                _record_tokens(state, feature, prompt, 0, embedding=True)
                return {
                    'object': 'list',
                    'data': [
                        {'object': 'embedding', 'index': i, 'embedding': [0.125, 0.25, 0.5]}
                        for i, _ in enumerate(values)
                    ],
                    'usage': {'prompt_tokens': prompt, 'total_tokens': prompt},
                }
            if path != '/v1/chat/completions':
                raise ValueError('unknown replay gateway endpoint')
            feature = body['model'].removeprefix('omi:auto:')
            fixture = response(state, feature)
            if fixture is None:
                raise ValueError('missing replay response')
            if feature == 'conv-structure' and hasattr(state, 'notes_prompt_hashes'):
                messages = []
                for message in body.get('messages', []):
                    content = message['content']
                    if isinstance(content, list) and all(
                        isinstance(part, dict) and part.keys() == {'type', 'text'} and part['type'] == 'text'
                        for part in content
                    ):
                        # Transport wrappers encode text parts or the same bare string.
                        content = ''.join(part['text'] for part in content)
                    messages.append({'role': message['role'], 'text': content})
                state.notes_prompt_hashes.append(sha256(json.dumps(messages, sort_keys=True).encode()).hexdigest())
            completion = fixture if isinstance(fixture, str) else json.dumps(fixture)
            prompt_tokens = sum(_message_tokens(message) for message in body.get('messages', []))
            if body.get('tools'):
                prompt_tokens += _tokens(json.dumps(body['tools'], ensure_ascii=False, sort_keys=True))
            completion_tokens = _tokens(completion)
            state.record_provider_call(feature, body.get('messages', []), completion)
            _record_tokens(state, feature, prompt_tokens, completion_tokens)
            return {
                'id': 'replay-response',
                'object': 'chat.completion',
                'created': 1,
                'model': body['model'],
                'choices': [
                    {
                        'index': 0,
                        'finish_reason': 'stop',
                        'message': {
                            'role': 'assistant',
                            'content': completion,
                        },
                    }
                ],
                'usage': {
                    'prompt_tokens': prompt_tokens,
                    'completion_tokens': completion_tokens,
                    'total_tokens': prompt_tokens + completion_tokens,
                },
            }

        server.dispatch = dispatch
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


@contextmanager
def allow_provider_port(port, connect, connect_ex):
    """Extend the existing network guard by exactly the owned server address."""
    guarded_connect, guarded_connect_ex = socket.socket.connect, socket.socket.connect_ex

    def allow(original, guarded):
        def call(sock, address):
            return (original if address == ('127.0.0.1', port) else guarded)(sock, address)

        return call

    with patch.object(socket.socket, 'connect', allow(connect, guarded_connect)), patch.object(
        socket.socket, 'connect_ex', allow(connect_ex, guarded_connect_ex)
    ):
        yield
