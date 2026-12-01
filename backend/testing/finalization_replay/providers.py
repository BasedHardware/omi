"""Local HTTP provider responses shared by the Python and Go replay drivers."""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
from threading import Lock, Thread
from unittest.mock import patch
from urllib.parse import urlsplit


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
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, _format, *_args):
            pass

        def _respond(self, status, result, *, key=''):
            raw = json.dumps(result).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            if key:
                self.send_header('X-Omi-Idempotency-Key', key)
            self.end_headers()
            self.wfile.write(raw)

        def _keyed(self, route, key, body=None):
            owner = self.headers.get('X-Omi-User-Uid')
            if (
                self.headers.get('Authorization') != 'Bearer replay-only'
                or owner != self.server.state.uid
                or not key
                or self.headers.get('X-Omi-Request-Id') != key
            ):
                self._respond(403, {})
                return
            scope = (route, owner, key)
            with self.server.completion_lock:
                saved = self.server.completions.get(scope)
                if saved is None and body is not None:
                    result = self.server.dispatch('/v1/chat/completions', body, self.headers)
                    saved = self.server.completions[scope] = (body, result)
            if saved is None:
                self._respond(404, {'error': {'code': 'idempotency_not_found'}})
            elif body is not None and body != saved[0]:
                self._respond(409, {'error': {'code': 'idempotency_conflict'}})
            else:
                self._respond(200, saved[1], key=key)

        def do_GET(self):
            route, _, key = urlsplit(self.path).path.rpartition('/')
            if self.server.gateway and route in keyed_routes:
                self._gateway()
                return
            if route in keyed_routes:
                self._keyed(route, key)
            else:
                self._respond(404, {})

        def do_POST(self):
            try:
                path = urlsplit(self.path).path
                raw = self.rfile.read(int(self.headers['Content-Length']))
                if self.server.gateway and path in gateway_routes:
                    self._gateway(raw)
                    return
                body = json.loads(raw)
                if path in keyed_routes:
                    self._keyed(path, self.headers.get('Idempotency-Key'), body)
                    return
                if path == '/internal/finalization/sync-reference' and self.server.reference is not None:
                    status, result = self.server.reference(body, self.headers)
                else:
                    result = self.server.dispatch(path, body, self.headers)
                    status = 503 if path == f"/receive/{self.server.state.case.get('unavailable_app')}" else 200
            except Exception as error:
                self.server.errors.append(type(error).__name__)
                result, status = {'error': {'message': 'unknown replay provider request'}}, 400
            self._respond(status, result)

        def _gateway(self, body=None):
            status, headers, raw = self.server.gateway.forward(self.command, self.path, self.headers, body)
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    keyed_routes = {'/v1/chat/completions/operations', '/v1/chat/completions/operations-v2'}
    gateway_routes = keyed_routes | {'/v1/chat/completions', '/v1/embeddings'}
    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        server.errors = []
        server.reference = None
        server.gateway = None
        server.completions = {}
        server.completion_lock = Lock()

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
                values = body['input']
                if isinstance(values, str) or (values and all(type(value) is int for value in values)):
                    values = [values]
                tokens = state.record_embedding_request(values)
                if server.gateway:
                    state.replay_token_calls.append(
                        {
                            'feature': body['model'].removeprefix('omi:auto:'),
                            'input': tokens,
                            'output': 0,
                            'embedding': True,
                        }
                    )
                return {
                    'object': 'list',
                    'data': [
                        {'object': 'embedding', 'index': i, 'embedding': [0.125, 0.25, 0.5]}
                        for i, _ in enumerate(values)
                    ],
                    'usage': {'prompt_tokens': tokens, 'total_tokens': tokens},
                }
            if path != '/v1/chat/completions':
                raise ValueError('unknown replay gateway endpoint')
            feature = body['model'].removeprefix('omi:auto:')
            fixture = response(state, feature)
            if fixture is None:
                raise ValueError('missing replay response')
            completion = fixture if isinstance(fixture, str) else json.dumps(fixture, ensure_ascii=False)
            prompt_tokens, completion_tokens = state.record_provider_call(feature, body.get('messages', []), completion)
            if server.gateway:
                state.replay_token_calls.append(
                    {'feature': feature, 'input': prompt_tokens, 'output': completion_tokens, 'embedding': False}
                )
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
                            'content': fixture if isinstance(fixture, str) else json.dumps(fixture),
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
