"""Run the serving gateway with an isolated HTTP upstream and Firestore meter."""

import asyncio
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from http.client import HTTPConnection
import os
import socket
from threading import Event, Lock, Thread
from unittest.mock import patch

import httpx
import uvicorn
from google.cloud.firestore_v1.base_query import FieldFilter
from starlette.requests import Request

from testing.finalization_replay import metrics
from testing.finalization_replay.gateway_v2 import is_notes_submission
from testing.finalization_replay.read_sources import ReadSources

SERVICE_TOKEN = 'replay-only'
MANAGED_KEY = 'fake-key-for-hermetic-replay'
BYOK_KEY = 'replay-only-vendor-key'
_request = ContextVar('replay_gateway_request', default=None)


class IncompleteGatewayAccounting(RuntimeError):
    """The case did not observe all expected durable gateway accounting."""


class GatewayCase:
    def __init__(self):
        self.operations = Counter()
        self.read_sources = ReadSources()
        self.requests = Counter()
        self.request_ids = set()
        self.upstream = Counter()
        self.lock = Lock()
        self.drained = False
        self.injected_byok_requests = 0
        self.v2_posts = 0

    def add_firestore_operations(self, **counts):
        with self.lock:
            self.operations.update(counts)

    def billed_operations(self):
        return {
            'reads': self.operations['document_reads'] + self.operations['query_documents'],
            'writes': self.operations['writes'],
            'deletes': self.operations['deletes'],
        }

    def evidence(self, finalization):
        return {
            'gateway_operations': self.billed_operations(),
            'gateway_read_sources': self.read_sources.rows(),
            'finalization_operations': {
                'reads': finalization['document_reads'] + finalization['query_documents'],
                'writes': finalization['writes'],
                'deletes': finalization['deletes'],
            },
            'gateway_requests': sum(self.requests.values()),
            'v2_notes_posts': self.v2_posts,
            'bridge_injected_byok_requests': self.injected_byok_requests,
            'gateway_request_statuses': dict(self.requests),
            'upstream_provider_calls': sum(self.upstream.values()),
            'upstream_provider_calls_by_payer': dict(Counter(payer for _, _, payer in self.upstream.elements())),
            'accounting_drained': self.drained,
        }


class GatewayBridge:
    def __init__(self, client, fixture):
        self.client = client
        self.fixture = fixture
        self.case = None
        self.rollups = Counter()
        self.verified_attempts = set()

    def begin_case(self):
        self.case = GatewayCase()
        return self.case

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            await self.app(scope, receive, send)
            return
        request = Request(scope, receive)
        feature = ''
        body_json = None
        if request.method == 'POST':
            try:
                body_json = await request.json()
                feature = request_json_model(body_json)
            except ValueError:
                pass
        case = self.case
        state = self.fixture.state
        owner = request.headers.get('x-omi-user-uid', '')
        key = request.headers.get('idempotency-key')
        if is_notes_submission(request.method, scope['path'], feature, key):
            case.v2_posts += 1
        token = _request.set((case, feature, owner, key))

        async def observe(message):
            if message['type'] == 'http.response.start':
                headers = dict(message['headers'])
                if request_id := headers.get(b'x-omi-idempotency-key') or headers.get(b'x-omi-request-id'):
                    case.request_ids.add(request_id.decode('ascii'))
                case.requests[f"{request.method} {scope['path']} {message['status']}"] += 1
            await send(message)

        try:
            # Replay the bytes consumed while extracting the fixture lane.
            body = await request.body() if request.method == 'POST' else b''
            sent = False

            async def replay_receive():
                nonlocal sent
                if not sent:
                    sent = True
                    return {'type': 'http.request', 'body': body, 'more_body': False}
                return await receive()

            await self.app(scope, replay_receive, observe)
        finally:
            _request.reset(token)

    def forward(self, method, path, headers, body):
        forwarded = {
            name: value
            for name, value in headers.items()
            if name.lower() not in {'host', 'connection', 'content-length', 'accept-encoding'}
        }
        # Workerd's stored-row seam skips BYOK eligibility. This fixture marks
        # the payer at the gateway boundary, as in the archived replay.
        if path.startswith('/v1/chat/completions') and self.fixture.state.case.get('own_key'):
            if 'X-Omi-Byok-Openai-Key' not in headers:
                forwarded['X-Omi-Byok-Openai-Key'] = BYOK_KEY
                with self.case.lock:
                    self.case.injected_byok_requests += 1
        connection = HTTPConnection('127.0.0.1', self.port, timeout=25)
        try:
            connection.request(method, path, body=body, headers=forwarded)
            response = connection.getresponse()
            returned_headers = {
                name: value
                for name, value in response.getheaders()
                if name.lower() in {'content-type', 'x-omi-idempotency-key', 'retry-after', 'x-omi-request-id'}
            }
            return response.status, returned_headers, response.read()
        finally:
            connection.close()

    def upstream_body(self, body, headers):
        payer = {f'Bearer {BYOK_KEY}': 'byok', f'Bearer {MANAGED_KEY}': 'omi'}[headers['Authorization']]
        with self.case.lock:
            self.case.upstream[headers['X-Replay-Request-Id'], headers['X-Replay-Owner'], payer] += 1
        return body | {'model': headers['X-Replay-Lane']}

    def drain(self):
        from database.llm_gateway_accounting import ATTEMPTS_COLLECTION, USER_DAYS_COLLECTION, _hashed_uid
        from llm_gateway.gateway.accounting_sink import (
            _background_persistence_tasks,
            drain_accounting_persistence_tasks,
        )

        case = self.case

        async def wait():
            await drain_accounting_persistence_tasks()
            if _background_persistence_tasks:
                raise IncompleteGatewayAccounting('gateway still has pending accounting writes')

        asyncio.run_coroutine_threadsafe(wait(), self.loop).result(timeout=15)
        with metrics.suspend_meter():
            attempts = self.client.collection(ATTEMPTS_COLLECTION)
            rollups = self.client.collection(USER_DAYS_COLLECTION)
            expected_rollups = Counter()
            request_ids = case.request_ids | {request_id for request_id, _, _ in case.upstream}

            observed = Counter()
            new_attempts = set()
            for request_id in request_ids:
                for attempt in attempts.where(filter=FieldFilter('request_id', '==', request_id)).stream():
                    if attempt.id in self.verified_attempts:
                        continue
                    new_attempts.add(attempt.id)
                    row = attempt.to_dict()
                    uid = row.get('user_uid') or ''
                    observed[request_id, uid, row.get('payer')] += 1
                    if uid:
                        expected_rollups[f"{row['date']}_{_hashed_uid(uid)}"] += 1
            if observed != case.upstream:
                raise IncompleteGatewayAccounting('attempt ledger does not match upstream calls')
            for rollup_id, increment in expected_rollups.items():
                row = rollups.document(rollup_id).get().to_dict() or {}
                if row.get('attempts') != self.rollups[rollup_id] + increment:
                    raise IncompleteGatewayAccounting('user-day rollup does not match attributed attempts')
            self.rollups.update(expected_rollups)
            self.verified_attempts.update(new_attempts)
        if any(
            int(status) >= 400 and not (method == 'GET' and status == '404')
            for method, _, status in (key.split(' ') for key in case.requests)
        ):
            raise RuntimeError(f'gateway rejected replay requests: {dict(case.requests)}')
        case.drained = True


def request_json_model(body):
    return body.get('model', '') if isinstance(body, dict) else ''


@contextmanager
def gateway_bridge(client, fixture, connect, connect_ex):
    from database import _client
    from llm_gateway.gateway.executor import ProviderRegistry
    from llm_gateway.gateway.idempotency_store import ACTIVE_SECRET_ENV, DATA_PLANE_ENV
    from llm_gateway.gateway.providers import OpenAICompatibleChatCompletionProvider
    from llm_gateway.gateway.vertex_diagnostics import request_id_context
    from llm_gateway.main import app
    from llm_gateway.routers.dependencies import get_provider_registry
    from testing.finalization_replay.providers import allow_provider_port

    async def identify_upstream(request):
        _, feature, uid, idempotency_key = _request.get()
        request.headers.update(
            {
                'X-Replay-Lane': feature,
                'X-Replay-Owner': uid,
                'X-Replay-Request-Id': idempotency_key or request_id_context.get(),
            }
        )

    bridge = GatewayBridge(client, fixture)
    bridge.app = app
    ready = Event()
    original_active_state = metrics._active_state

    def active_state():
        state = original_active_state()
        current = _request.get()
        return current[0] if state is not None and current else state

    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]

        class Server(uvicorn.Server):
            async def startup(self, sockets=None):
                await super().startup(sockets)
                bridge.loop = asyncio.get_running_loop()
                ready.set()

        server = Server(uvicorn.Config(bridge, access_log=False, log_config=None, lifespan='on'))

        async def serve():
            async with httpx.AsyncClient(event_hooks={'request': [identify_upstream]}, trust_env=False) as upstream:
                registry = ProviderRegistry(
                    {
                        name: OpenAICompatibleChatCompletionProvider(
                            base_url=f'http://127.0.0.1:{fixture.server_port}/upstream/v1',
                            http_client=upstream,
                        )
                        for name in ('openai', 'gemini', 'anthropic', 'openrouter', 'perplexity')
                    }
                )
                with patch.dict(app.dependency_overrides, {get_provider_registry: lambda: registry}):
                    await server.serve(sockets=[listener])

        with (
            allow_provider_port(port, connect, connect_ex),
            patch.object(metrics, '_active_state', active_state),
            patch.object(_client, 'get_pinned_data_plane_firestore_client', lambda project: client),
            patch.dict(
                os.environ,
                {
                    DATA_PLANE_ENV: client.project,
                    ACTIVE_SECRET_ENV: "synthetic-replay-notes-secret-0000",
                    'OMI_LLM_GATEWAY_SERVICE_TOKEN': SERVICE_TOKEN,
                    'LLM_GATEWAY_IDEMPOTENCY_ENVIRONMENT': 'local',
                    'LLM_GATEWAY_ACCOUNTING_ENABLED': '1',
                    'OPENAI_API_KEY': MANAGED_KEY,
                    'LLM_GATEWAY_ACCOUNTING_WRITE_TIMEOUT_SECONDS': '8',
                },
            ),
        ):
            # Set up the upstream on the gateway loop, so client shutdown also runs there.
            thread = Thread(target=lambda: asyncio.run(serve()))
            thread.start()
            try:
                if not ready.wait(15) or not server.started:
                    raise RuntimeError('replay gateway startup failed')
                bridge.port = port
                fixture.gateway = bridge
                yield bridge
            finally:
                fixture.gateway = None
                server.should_exit = True
                thread.join(timeout=20)
                if thread.is_alive():
                    raise RuntimeError('replay gateway did not stop')
