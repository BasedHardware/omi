"""Exercise hosted auth through the Firestore SDK, including its implicit transaction RPCs."""

import asyncio
from datetime import datetime, timedelta, timezone
import threading
from unittest.mock import Mock

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from google.api_core.exceptions import DeadlineExceeded, PermissionDenied, RetryError, ServiceUnavailable
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.cloud.firestore_v1 import _helpers, types
from google.cloud.firestore_v1.services.firestore.transports.grpc import FirestoreGrpcTransport
import grpc
import httpx
import pytest

from database import _client, fsr_read_cache, mcp_auth_read, mcp_oauth, redis_db, rpc_deadline
from database.outbox import Outcome
from routers import batch_provider_stt, mcp_sse
from utils import db_preflight, executors
from utils.batch_pipeline.serving import Serving
from utils.executors import MonitoredThreadPoolExecutor
from utils.mcp_server import auth, transport

LEGACY = 'Bearer omi_mcp_' + 'a' * 32
OAUTH = 'Bearer test-token'
DETAIL = 'MCP authentication is temporarily unavailable. Please retry shortly.'


class AuthRPCs:
    """Only replace the network. Each successful RPC spends half a simulated second."""

    def __init__(self):
        self.now = 0.0
        self.calls = []
        self.stall = None
        self.deletion_status = None

    def call(self, name, *, timeout, retry, metadata):
        self.calls.append(name)
        assert timeout == 5 - self.now > 0
        if name in ('token', 'grant'):
            assert retry._timeout == timeout
        elif name == 'key':
            assert not retry._predicate(ServiceUnavailable('stream interrupted'))
        else:
            assert retry is None
        if name == self.stall:
            self.now += timeout
            raise DeadlineExceeded(name)
        self.now += 0.5

    def run_query(self, request, **options):
        self.call('key', **options)
        doc = types.Document(
            name=request['parent'] + '/mcp_api_keys/k',
            fields=_helpers.encode_dict({'user_id': 'u', 'last_used_at': datetime.now(timezone.utc)}),
        )
        return iter([types.RunQueryResponse(document=doc)])

    def batch_get_documents(self, request, **options):
        path = request['documents'][0]
        collection = path.split('/')[-2]
        if collection in ('mcp_oauth_access_tokens', 'mcp_oauth_grants'):
            token = collection == 'mcp_oauth_access_tokens'
            self.call('token' if token else 'grant', **options)
            data = dict(
                uid='u', client_id='app', resource=auth.MCP_RESOURCE_URL, scopes=['memories.read'], revoked_at=None
            )
            if token:
                data.update(grant_id='g', expires_at=datetime.now(timezone.utc) + timedelta(hours=1))
            else:
                data.update(id='g', status='active')
            doc = types.Document(name=path, fields=_helpers.encode_dict(data))
            return iter([types.BatchGetDocumentsResponse(found=doc)])
        self.call(collection, **options)
        if collection == 'account_deletions' and self.deletion_status:
            doc = types.Document(name=path, fields=_helpers.encode_dict({'wipe_status': self.deletion_status}))
            return iter([types.BatchGetDocumentsResponse(found=doc)])
        if self.stall == 'rollback':
            raise ServiceUnavailable('read rejected')
        return iter([types.BatchGetDocumentsResponse(missing=path)])

    def begin_transaction(self, request, **options):
        self.call('begin', **options)
        return types.BeginTransactionResponse(transaction=b'txn')

    def commit(self, request, **options):
        name = 'commit' if request['transaction'] else 'repair' if len(request['writes']) == 2 else 'last_used'
        self.call(name, **options)
        return types.CommitResponse(write_results=[types.WriteResult() for _ in request['writes']])

    def rollback(self, request, **options):
        self.call('rollback', **options)


@pytest.fixture
def hosted(monkeypatch):
    monkeypatch.setattr(_client, '_mcp_auth_clients', {})
    # Use the real cache clients and signing code against an empty Redis store.
    redis = Mock()
    redis.get.return_value = redis.eval.return_value = None
    redis.exists.return_value = 0
    redis.set.return_value = True
    monkeypatch.setattr(redis_db, 'r', redis)
    monkeypatch.setattr(fsr_read_cache, 'lever_enabled', lambda *_: False)
    monkeypatch.setenv('ACCOUNT_CUTOVER_ENFORCEMENT', 'on')
    monkeypatch.setattr(transport, 'log_mcp_request', Mock())
    monkeypatch.setattr(transport, 'schedule_mcp_active', Mock())
    monkeypatch.setattr(transport, '_charge_admission', Mock())
    monkeypatch.delenv('MCP_AUTH_EXECUTOR', raising=False)
    app = FastAPI()
    app.include_router(mcp_sse.router)
    return app


@pytest.fixture
def rpcs(hosted, monkeypatch):
    api = AuthRPCs()
    shared = firestore.Client(project='test', credentials=AnonymousCredentials())
    shared._firestore_api_internal = api
    monkeypatch.setattr(_client, '_firestore_client', shared)
    monkeypatch.setattr(_client, '_data_plane_firestore_client', shared)

    def build(source):
        client = firestore.Client(project=source.project, credentials=source._credentials)
        client._firestore_api_internal = api
        return client

    monkeypatch.setattr(_client, '_build_mcp_auth_firestore_client', build)
    monkeypatch.setattr(rpc_deadline, 'now', lambda: api.now)
    monkeypatch.setattr(mcp_auth_read, 'time', Mock(monotonic=lambda: api.now))
    return api


def test_batch_workers_keep_existing_pool_outside_integration(monkeypatch):
    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    assert executors.batch_serving_executor() is executors.sync_executor
    assert executors.provider_stt_executor() is executors.sync_executor


@pytest.mark.asyncio
async def test_integration_mcp_answers_while_serving_and_provider_queues_are_full(hosted, rpcs, monkeypatch):
    monkeypatch.setenv('K_SERVICE', 'backend-integration')
    serving_pool = executors.batch_serving_executor()
    provider_pool = executors.provider_stt_executor()
    assert len({serving_pool, provider_pool, executors.sync_executor}) == 3
    release = threading.Event()

    def blocked(*args, **kwargs):
        assert release.wait(5)
        return Outcome.DONE

    service = Serving(Mock())
    monkeypatch.setattr(service, 'reconcile', blocked)
    outbox = Mock(claim_key=blocked)
    monkeypatch.setattr(batch_provider_stt, 'outbox_for', lambda kind: outbox)
    hosted.include_router(batch_provider_stt.router)
    hosted.dependency_overrides[batch_provider_stt.verify_provider_stt_task] = lambda: 0

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=hosted), base_url='http://test') as client:
        # Fill both pools and queues, leaving one extra caller per pool waiting asynchronously.
        passes = [
            asyncio.create_task(service.reconcile_async(periodic=True))
            for _ in range(serving_pool._max_workers + serving_pool.max_queue_size + 1)
        ]
        deliveries = [
            asyncio.create_task(
                client.post(
                    batch_provider_stt.ROUTE,
                    json={'kind': 'provider_stt', 'row_id': f'p{i}', 'wake_token': 'wake'},
                )
            )
            for i in range(provider_pool._max_workers + provider_pool.max_queue_size + 1)
        ]
        try:
            async with asyncio.timeout(2):
                for pool in (serving_pool, provider_pool):
                    while pool.active_count < pool._max_workers or pool._work_queue.qsize() < pool.max_queue_size:
                        await asyncio.sleep(0.005)
                response = await client.post(
                    '/v1/mcp/sse',
                    headers={'Authorization': OAUTH},
                    json={
                        'jsonrpc': '2.0',
                        'method': 'initialize',
                        'id': 1,
                        'params': {'protocolVersion': '2025-06-18'},
                    },
                )
                assert response.status_code == 200
                assert 'serverInfo' in response.json()['result']
                assert rpcs.calls[-2:] == ['account_deletions', 'account_cutover']
                for pool in (executors.sync_executor, executors.db_executor):
                    assert await executors.run_blocking(pool, lambda: True)
                assert not any(task.done() for task in passes + deliveries)
        finally:
            release.set()
            await asyncio.gather(*passes, *deliveries)
        assert all(task.result().status_code == 200 for task in deliveries)


@pytest.mark.parametrize(
    'authorization,stall',
    [(LEGACY, name) for name in ('memory_control', 'repair', 'account_deletions')]
    + [
        (OAUTH, name)
        for name in (
            'begin',
            'memory_control',
            'commit',
            'rollback',
            'last_used',
            'account_deletions',
            'account_cutover',
        )
    ],
)
def test_stalled_rpc_uses_only_remaining_auth_budget(hosted, rpcs, authorization, stall):
    rpcs.stall = stall
    shared = _client.get_firestore_client()
    failed = _client.get_mcp_auth_firestore_client()
    path = '/v1/mcp' if authorization == LEGACY else '/v1/mcp/sse'
    with TestClient(hosted) as client:
        response = client.post(path, headers={'Authorization': authorization}, json={})
    assert rpcs.calls[-1] == stall
    assert rpcs.now == 5
    assert response.status_code == 503
    assert response.json() == {'detail': DETAIL}
    assert response.headers['retry-after'] == '30'
    assert transport.mcp_auth_executor.active_count == 0
    assert transport.log_mcp_request.call_args.kwargs['auth_queue_ms'] >= 0
    assert (_client.get_mcp_auth_firestore_client() is failed) == (stall == 'account_cutover')
    assert _client.get_firestore_client() is shared


@pytest.mark.parametrize('queued_seconds', [4, 5])
def test_queued_auth_cannot_restart_the_firestore_budget(hosted, rpcs, monkeypatch, queued_seconds):
    rpcs.stall = 'token'
    submit = transport.mcp_auth_executor.submit

    def delayed_submit(fn, *args, **kwargs):
        # Advance the RPC clock after context capture but before the worker runs.
        rpcs.now += queued_seconds
        return submit(fn, *args, **kwargs)

    monkeypatch.setattr(transport.mcp_auth_executor, 'submit', delayed_submit)
    with TestClient(hosted) as client:
        response = client.post('/v1/mcp', headers={'Authorization': OAUTH}, json={})
    assert rpcs.now == 5
    assert rpcs.calls == (['token'] if queued_seconds < 5 else [])
    assert response.status_code == 503
    assert response.json() == {'detail': DETAIL}
    assert response.headers['retry-after'] == '30'


@pytest.mark.parametrize('authorization', [LEGACY, OAUTH])
def test_healthy_auth_reaches_both_fences_and_resets_budget(rpcs, authorization):
    assert auth.authenticate_mcp_request(authorization).uid == 'u'
    assert rpcs.calls[-2:] == ['account_deletions', 'account_cutover']
    assert mcp_auth_read.mcp_auth_rpc_options() == {}
    assert rpc_deadline.current() is None


def test_expired_budget_does_not_send_another_rpc(rpcs, monkeypatch):
    def claim(_token):
        rpcs.now = 5
        return True

    monkeypatch.setattr(mcp_oauth.mcp_token_cache, 'claim_last_used_write', claim)
    with pytest.raises(HTTPException) as exc:
        auth.authenticate_mcp_request(OAUTH)
    assert rpcs.calls == ['token', 'grant', 'begin', 'memory_control', 'commit']
    assert exc.value.status_code == 503 and exc.value.headers['Retry-After'] == '30'
    assert mcp_auth_read.mcp_auth_rpc_options() == {}


def test_deletion_denial_is_still_forbidden(rpcs):
    rpcs.deletion_status = 'pending_deletion'
    with pytest.raises(HTTPException) as exc:
        auth.authenticate_mcp_request(OAUTH)
    assert exc.value.status_code == 403
    assert exc.value.detail['code'] == 'account_pending_deletion'


def test_busy_marker_reads_release_all_four_workers_and_log_their_stacks(hosted, monkeypatch, caplog):
    # A cache hit still crosses the real deletion fence. Park each read until its
    # supplied RPC timeout, with a queued request ready to use the first free slot.
    entered = threading.Barrier(5, timeout=3)
    finished = threading.Event()
    marker = Mock()
    client = Mock()
    client.collection.return_value.document.return_value = marker
    monkeypatch.setattr(_client, '_data_plane_firestore_client', Mock())
    monkeypatch.setattr(_client, 'get_mcp_auth_firestore_client', lambda **_: client)
    monkeypatch.setattr(fsr_read_cache, 'lever_enabled', lambda *_: False)
    monkeypatch.setattr(mcp_oauth, 'validate_access_token', lambda *_: {'uid': 'u'})
    monkeypatch.setattr(mcp_auth_read, 'MCP_AUTH_DB_TIMEOUT_SECONDS', 0.5)
    monkeypatch.setattr(db_preflight, '_next_sample', 0)

    def stall(*, timeout, retry):
        assert 0 < timeout <= 0.5 and retry is None
        entered.wait()
        finished.wait(timeout)
        raise DeadlineExceeded('marker')

    marker.get.side_effect = stall
    with MonitoredThreadPoolExecutor(
        'test_auth', max_workers=4, max_queue_size=4, thread_name_prefix='mcp_auth'
    ) as pool:
        stalled = [pool.submit(auth.authenticate_mcp_request, OAUTH) for _ in range(4)]
        try:
            entered.wait()
            assert pool.active_count == 4
            queued = pool.submit(mcp_auth_read.mcp_auth_rpc_options)
            db_preflight._sample_workers()
            assert queued.result(timeout=2) == {}
            for future in stalled:
                with pytest.raises(HTTPException) as exc:
                    future.result(timeout=2)
                assert exc.value.status_code == 503 and exc.value.detail == DETAIL
                assert exc.value.headers['Retry-After'] == '30'
        finally:
            finished.set()
    assert pool.active_count == 0
    assert 'event=db_preflight_expired' in caplog.text
    for index in range(4):
        assert f'mcp_auth_{index}' in caplog.text
    assert 'test-token' not in caplog.text


@pytest.mark.parametrize('authorization', [LEGACY, OAUTH])
def test_pinned_auth_preserves_each_project(rpcs, monkeypatch, authorization):
    default = _client.get_firestore_client()
    pinned = firestore.Client(project='customer', credentials=AnonymousCredentials())
    monkeypatch.setattr(_client, '_data_plane_firestore_client', pinned)
    monkeypatch.setenv('ACCOUNT_CUTOVER_ENFORCEMENT', 'off')
    # Only the dedicated clients have the API capable of answering these reads.
    default._firestore_api_internal = pinned._firestore_api_internal = object()
    planes = []

    def build(source):
        client = firestore.Client(project=source.project, credentials=source._credentials)
        api = Mock(wraps=rpcs)
        client._firestore_api_internal = api
        planes.append((source, api.batch_get_documents))
        return client

    monkeypatch.setattr(_client, '_build_mcp_auth_firestore_client', build)
    assert not planes
    assert auth.authenticate_mcp_request(authorization).uid == 'u'
    assert [source for source, _ in planes] == ([default, pinned] if authorization == LEGACY else [pinned])
    reads = [
        [call.kwargs['request']['documents'][0].split('/')[-2] for call in batch_get.call_args_list]
        for _, batch_get in planes
    ]
    if authorization == LEGACY:
        assert reads == [['memory_control'], ['account_deletions']]
    else:
        assert reads == [['mcp_oauth_access_tokens', 'mcp_oauth_grants', 'memory_control', 'account_deletions']]


@pytest.mark.parametrize('stall', [False, True])
def test_recycle_opens_new_tcp_connection_and_keeps_shared_channel(hosted, monkeypatch, stall):
    # Exercise the production channel options against a local Firestore RPC.
    # Keeping the failed client alive exposes gRPC's default subchannel reuse.
    peers = []

    def batch_get(request, context):
        peers.append(context.peer())
        if len(peers) == 2:
            if stall:
                cancelled = threading.Event()
                context.add_callback(cancelled.set)
                cancelled.wait(timeout=8)
            context.abort(grpc.StatusCode.UNAVAILABLE, 'transport unavailable')
        yield types.BatchGetDocumentsResponse(missing=request.documents[0])

    handler = grpc.unary_stream_rpc_method_handler(
        batch_get,
        request_deserializer=types.BatchGetDocumentsRequest.deserialize,
        response_serializer=types.BatchGetDocumentsResponse.serialize,
    )
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    monkeypatch.setenv('ACCOUNT_CUTOVER_ENFORCEMENT', 'off')
    monkeypatch.setattr(mcp_oauth, 'validate_access_token', lambda *_: {'uid': 'u'})
    with MonitoredThreadPoolExecutor('test_grpc', max_workers=2, max_queue_size=2, thread_name_prefix='grpc') as pool:
        server = grpc.server(pool)
        server.add_generic_rpc_handlers(
            (grpc.method_handlers_generic_handler('google.firestore.v1.Firestore', {'BatchGetDocuments': handler}),)
        )
        endpoint = f"127.0.0.1:{server.add_insecure_port('127.0.0.1:0')}"
        server.start()

        def loopback(target, *, credentials, options):
            assert target == endpoint and credentials is shared._credentials
            return grpc.insecure_channel(target, options=options)

        monkeypatch.setattr(FirestoreGrpcTransport, 'create_channel', staticmethod(loopback))
        shared = firestore.Client(
            project='test',
            database='named',
            credentials=AnonymousCredentials(),
            client_options={'api_endpoint': endpoint},
        )
        monkeypatch.setattr(_client, '_firestore_client', shared)
        monkeypatch.setattr(_client, '_data_plane_firestore_client', shared)
        try:
            shared.document('other/doc').get(timeout=2, retry=None)
            old = _client.get_mcp_auth_firestore_client()
            assert old._database_string == shared._database_string
            with TestClient(hosted) as client:

                def ping():
                    return client.post(
                        '/v1/mcp', headers={'Authorization': OAUTH}, json={'jsonrpc': '2.0', 'id': 1, 'method': 'ping'}
                    )

                failure = ping()
                assert failure.status_code == 503 and failure.json() == {'detail': DETAIL}
                assert failure.headers['retry-after'] == '30'
                if stall:
                    # Allow for scheduler overhead when the five-second timer fires.
                    assert 4900 <= transport.log_mcp_request.call_args.kwargs['auth_ms'] < 5500
                recovered = ping()
                assert recovered.status_code == 200 and recovered.json() == {'jsonrpc': '2.0', 'result': {}, 'id': 1}
                _client.recycle_mcp_auth_firestore_client(old)
                assert ping().json() == recovered.json()
            _client.get_firestore_client().document('other/doc').get(timeout=2, retry=None)
            assert len(set(peers[:3])) == 3
            assert peers[3:] == [peers[2], peers[0]]
        finally:
            server.stop(0).wait(timeout=2)


def test_preflight_recycles_before_blocked_worker_exits(hosted, monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    shared = Mock()
    stalled, healthy = Mock(), Mock()
    build = Mock(side_effect=[stalled, healthy])
    monkeypatch.setattr(_client, '_data_plane_firestore_client', shared)
    monkeypatch.setattr(_client, '_build_mcp_auth_firestore_client', build)
    monkeypatch.setattr(mcp_oauth, 'validate_access_token', lambda *_: {'uid': 'u'})
    monkeypatch.setenv('ACCOUNT_CUTOVER_ENFORCEMENT', 'off')
    monkeypatch.setattr(mcp_auth_read, 'MCP_AUTH_DB_TIMEOUT_SECONDS', 1.0)

    def stall(**kwargs):
        entered.set()
        release.wait(timeout=3)
        raise DeadlineExceeded('late worker')

    stalled.collection.return_value.document.return_value.get.side_effect = stall
    healthy.collection.return_value.document.return_value.get.return_value.exists = False
    with MonitoredThreadPoolExecutor(
        'test_auth', max_workers=2, max_queue_size=2, thread_name_prefix='mcp_auth'
    ) as pool:
        monkeypatch.setattr(transport, 'mcp_auth_executor', pool)
        try:
            with TestClient(hosted) as client:
                response = client.post('/v1/mcp/sse', headers={'Authorization': OAUTH}, json={})
                assert entered.is_set() and pool.active_count == 1
                assert response.status_code == 503 and response.json() == {'detail': DETAIL}
                assert response.headers['retry-after'] == '30'
                assert build.call_count == 1
                assert auth.authenticate_mcp_request(OAUTH).uid == 'u'
                assert build.call_count == 2
        finally:
            release.set()
    assert _client.get_mcp_auth_firestore_client() is healthy
    shared.collection.assert_not_called()


def test_cache_hits_and_non_hosted_validation_do_not_open_an_auth_channel(rpcs, monkeypatch):
    monkeypatch.setattr(mcp_oauth.mcp_token_cache, 'read_access_token', lambda *_: {'uid': 'u'})
    monkeypatch.setattr(fsr_read_cache, 'cached_read', lambda *_args, **_kwargs: None)
    monkeypatch.setenv('ACCOUNT_CUTOVER_ENFORCEMENT', 'off')
    assert auth.authenticate_mcp_request(OAUTH).uid == 'u'
    assert not rpcs.calls
    assert mcp_oauth.get_active_grant('g')['id'] == 'g'
    assert not _client._mcp_auth_clients


@pytest.mark.parametrize(
    'error,rotate',
    [
        (RetryError('expired', ServiceUnavailable('down')), True),
        (grpc.RpcError(), True),
        (PermissionDenied('denied'), False),
    ],
)
def test_token_read_failure_only_recycles_transport_errors(rpcs, monkeypatch, error, rotate):
    first = _client.get_mcp_auth_firestore_client()
    monkeypatch.setattr(rpcs, 'batch_get_documents', Mock(side_effect=error))
    with pytest.raises(HTTPException) as exc:
        auth.authenticate_mcp_request(OAUTH)
    assert exc.value.status_code == 503 and exc.value.detail == DETAIL
    assert exc.value.headers['Retry-After'] == '30'
    assert (_client.get_mcp_auth_firestore_client() is not first) == rotate
