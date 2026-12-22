"""Exercise hosted auth through the Firestore SDK, including its implicit transaction RPCs."""

from datetime import datetime, timedelta, timezone
import threading
from unittest.mock import Mock

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from google.api_core.exceptions import DeadlineExceeded, ServiceUnavailable
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.cloud.firestore_v1 import _helpers, types
import pytest

from database import _client, fsr_read_cache, mcp_api_key, mcp_auth_read, mcp_oauth, redis_db, rpc_deadline
from routers import mcp_sse
from utils import db_preflight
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
def rpcs(monkeypatch):
    api = AuthRPCs()
    client = firestore.Client(project='test', credentials=AnonymousCredentials())
    client._firestore_api_internal = api
    monkeypatch.setattr(rpc_deadline, 'now', lambda: api.now)
    monkeypatch.setattr(mcp_auth_read, 'time', Mock(monotonic=lambda: api.now))
    monkeypatch.setattr(mcp_auth_read, 'MCP_AUTH_DB_TIMEOUT_SECONDS', 5)
    monkeypatch.setattr(_client, 'get_data_plane_firestore_client', lambda: client)
    monkeypatch.setattr(mcp_api_key, '_db', lambda: client)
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
    monkeypatch.delenv('MCP_AUTH_EXECUTOR', raising=False)
    return api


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
def test_stalled_rpc_uses_only_remaining_auth_budget(rpcs, authorization, stall):
    rpcs.stall = stall
    app = FastAPI()
    app.include_router(mcp_sse.router)
    path = '/v1/mcp' if authorization == LEGACY else '/v1/mcp/sse'
    with TestClient(app) as client:
        response = client.post(path, headers={'Authorization': authorization}, json={})
    assert rpcs.calls[-1] == stall
    assert rpcs.now == 5
    assert response.status_code == 503
    assert response.json() == {'detail': DETAIL}
    assert response.headers['retry-after'] == '30'
    assert transport.mcp_auth_executor.active_count == 0
    assert transport.log_mcp_request.call_args.kwargs['auth_queue_ms'] >= 0


@pytest.mark.parametrize('queued_seconds', [4, 5])
def test_queued_auth_cannot_restart_the_firestore_budget(rpcs, monkeypatch, queued_seconds):
    rpcs.stall = 'token'
    submit = transport.mcp_auth_executor.submit

    def delayed_submit(fn, *args, **kwargs):
        # Advance the RPC clock after context capture but before the worker runs.
        rpcs.now += queued_seconds
        return submit(fn, *args, **kwargs)

    monkeypatch.setattr(transport.mcp_auth_executor, 'submit', delayed_submit)
    app = FastAPI()
    app.include_router(mcp_sse.router)
    with TestClient(app) as client:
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


def test_busy_marker_reads_release_all_four_workers_and_log_their_stacks(monkeypatch, caplog):
    # A cache hit still crosses the real deletion fence. Park each read until its
    # supplied RPC timeout, with a queued request ready to use the first free slot.
    entered = threading.Barrier(5, timeout=3)
    finished = threading.Event()
    marker = Mock()
    client = Mock()
    client.collection.return_value.document.return_value = marker
    monkeypatch.setattr(_client, 'get_data_plane_firestore_client', lambda: client)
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
